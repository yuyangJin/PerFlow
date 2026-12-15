"""AMSS analysis primitives; numerical application code remains separate."""
import pathlib
from perflow.dataflow.analysis_nodes import AnalysisNode
from perflow.dataflow.graph import DataflowGraph, NodeState
from collect import read_run
from predict import instantiate, prediction_from_events, save
from reports import frozen, validate, sampling, scaling, diagnosis


class FrozenModel(AnalysisNode):
    def __init__(self,name,config):
        super().__init__(name,{},dict(model='AMSSFrozenModel'));self.config=config
    def execute(self,inputs):
        parameters,prediction,record=frozen(self.config['model'])
        return dict(model=dict(parameters=parameters,prediction=prediction,record=record))


class EstimateWork(AnalysisNode):
    def __init__(self,name,config):super().__init__(name,dict(model='AMSSFrozenModel'),dict(events='AMSSWorkEvents'));self.config=config
    def execute(self,inputs):
        return dict(events=instantiate(inputs['model']['parameters'],inputs['model']['record']['target_steps']))


class PredictComponents(AnalysisNode):
    def __init__(self,name,config):super().__init__(name,dict(model='AMSSFrozenModel',events='AMSSWorkEvents'),dict(prediction='AMSSPrediction'))
    def execute(self,inputs):
        model=inputs['model'];prediction=prediction_from_events(model['parameters'],model['record']['target_steps'],inputs['events'])
        if prediction!=model['prediction']:raise ValueError('High-level predictor differs from frozen direct prediction')
        return dict(prediction=prediction)


class LoadTarget(AnalysisNode):
    def __init__(self,name,config):super().__init__(name,dict(prediction='AMSSPrediction'),dict(runs='AMSSHoldout'));self.config=config
    def execute(self,inputs):
        target=pathlib.Path(self.config['target'])
        return dict(runs=dict(target=str(target),reference=read_run(target/'reference'),trace=read_run(target/'trace',True)))


class ValidateComponents(AnalysisNode):
    def __init__(self,name,config):
        super().__init__(name,dict(prediction='AMSSPrediction',runs='AMSSHoldout'),dict(validation='AMSSValidation'));self.config=config
    def execute(self,inputs):return dict(validation=validate(inputs['prediction'],inputs['runs']['target'],self.config['model']))


class CheckSampling(AnalysisNode):
    def __init__(self,name,config):super().__init__(name,{},dict(sampling='AMSSSampling'));self.config=config
    def execute(self,inputs):return dict(sampling=sampling(self.config['target'],self.config.get('pilot')))


class StrongScaling(AnalysisNode):
    def __init__(self,name,config):super().__init__(name,{},dict(scaling='AMSSScaling'));self.config=config
    def execute(self,inputs):return dict(scaling=scaling(self.config['training'],self.config['target']))


class DependencyDiagnosis(AnalysisNode):
    def __init__(self,name,config):
        super().__init__(name,dict(model='AMSSFrozenModel',runs='AMSSHoldout'),dict(diagnosis='AMSSDiagnosis'));self.config=config
    def execute(self,inputs):return dict(diagnosis=diagnosis(inputs['model']['parameters'],inputs['runs']['trace'],self.config['executable']))


class FinalReport(AnalysisNode):
    def __init__(self,name,config):
        super().__init__(name,dict(sampling='AMSSSampling',validation='AMSSValidation',scaling='AMSSScaling',
            diagnosis='AMSSDiagnosis',hotspots='HotspotReport',balance='BalanceReport'),dict(report='AMSSFourIndicatorReport'))
    def execute(self,inputs):
        return dict(report=dict(sampling=inputs['sampling'],prediction=inputs['validation'],
            bottlenecks=dict(hotspots=inputs['hotspots'],sample_balance=inputs['balance'],
                component_diagnosis=inputs['diagnosis'],strong_scalability=inputs['scaling'])))


def finish(graph,output):
    results=graph.execute()
    if any(node.state!=NodeState.COMPLETED for node in graph.nodes):raise ValueError('Incomplete generated workflow')
    report=next(results[n.node_id]['report'] for n in graph.nodes if n.name=='report')
    save(pathlib.Path(output)/'workflow-report.json',report)
    save(pathlib.Path(output)/'workflow-graph.json',dict(nodes=[dict(name=n.name,state=n.state.value,inputs=n.inputs,outputs=n.outputs) for n in graph.nodes],
        edges=len(graph.edges),all_completed=True,application_source_in_analysis=False))
