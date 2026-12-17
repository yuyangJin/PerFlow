"""Typed primitives for both real four-node application cases."""
import pathlib
from perflow.dataflow.analysis_nodes import AnalysisNode
from perflow.dataflow.graph import NodeState
import backend

class Collection(AnalysisNode):
    def __init__(self,name,config):super().__init__(name,{},dict(runs='MultiNodeRuns'));self.config=config
    def execute(self,inputs):return dict(runs=backend.load(self.config))

class Sampling(AnalysisNode):
    def __init__(self,name,config):super().__init__(name,dict(runs='MultiNodeRuns'),dict(report='SamplingReport'))
    def execute(self,inputs):return dict(report=backend.sampling(inputs['runs']))

class Profile(AnalysisNode):
    def __init__(self,name,config,app):super().__init__(name,dict(runs='MultiNodeRuns'),dict(profile='SampleProfile'));self.app=app
    def execute(self,inputs):return dict(profile=backend.source_profile(inputs['runs'],self.app))

class TimeModel(AnalysisNode):
    def __init__(self,name,config,app):super().__init__(name,dict(runs='MultiNodeRuns'),dict(report='TimeModelReport'));self.config=config;self.app=app
    def execute(self,inputs):
        model=backend.native(inputs['runs'],self.config,self.app,'model',reuse=True)
        return dict(report=backend.model_metrics(inputs['runs'],self.app,model))

class VolumeModel(AnalysisNode):
    def __init__(self,name,config,app):super().__init__(name,dict(runs='MultiNodeRuns'),dict(report='VolumeModelReport'));self.config=config;self.app=app
    def execute(self,inputs):return dict(report=backend.volume(inputs['runs'],self.config,self.app,reuse=True))

class Scalability(AnalysisNode):
    def __init__(self,name,config,app):super().__init__(name,dict(runs='MultiNodeRuns'),dict(report='ScalabilityReport'));self.config=config;self.app=app
    def execute(self,inputs):return dict(report=backend.native(inputs['runs'],self.config,self.app,'scalability',reuse=True))

class Report(AnalysisNode):
    def __init__(self,name,config):
        ports=dict(sampling='SamplingReport')
        for app in ('lulesh','amss'):
            for key,kind in [('time_model','TimeModelReport'),('volume_model','VolumeModelReport'),('scalability','ScalabilityReport'),('hotspots','HotspotReport'),('balance','BalanceReport')]:ports[app+'_'+key]=kind
        super().__init__(name,ports,dict(report='MultiNodeFourFunctionReport'))
    def execute(self,inputs):return dict(report=dict(sampling=inputs['sampling'],applications={app:{key:inputs[app+'_'+key] for key in ('time_model','volume_model','hotspots','balance','scalability')} for app in ('lulesh','amss')}))

def finish(graph,config):
    results=graph.execute();output=pathlib.Path(config['output'])
    result=next(results[node.node_id]['report'] for node in graph.nodes if node.name=='report')
    direct=backend.read(output/'direct-report.json') if (output/'direct-report.json').exists() else None
    checks=dict(all_nodes_completed=all(node.state==NodeState.COMPLETED for node in graph.nodes),
        direct_backend_equality=result==direct if direct is not None else None)
    backend.save(output/'workflow-report.json',result)
    backend.save(output/'04-workflow-checks.json',dict(passed=checks['all_nodes_completed'] and checks['direct_backend_equality'] is not False,
        checks=checks,nodes=len(graph.nodes),edges=len(graph.edges),
        native_results_reused_with_hash_checks=True,numerical_application_code_embedded=False,
        scope='Recipe emits and executes PerFlow graph; native primitives execute on cache miss, otherwise verify protocol/command/output hashes'))
    if not checks['all_nodes_completed'] or checks['direct_backend_equality'] is False:raise ValueError('Multi-node workflow validation failed')
    print('BOTH_APPLICATIONS_MULTINODE_GENERATED_WORKFLOW_COMPLETE',checks,flush=True)
