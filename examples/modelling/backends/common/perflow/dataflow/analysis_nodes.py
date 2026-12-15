"""Reusable analysis nodes backed by the same functions as the modelling CLI."""
import hashlib
import json
import pathlib
from .graph import DataflowNode


class AnalysisNode(DataflowNode):
    # File-backed analyses must see fresh files on each execution. In-memory
    # cache keys for the old tree nodes do not describe these external inputs.
    cacheable=False


class WorkRunsNode(AnalysisNode):
    def __init__(self,directories,name='runs',after_prediction=False,allow_repetitions=False):
        super().__init__(name,dict(prediction='PredictionReport') if after_prediction else {},dict(runs='WorkRunSet'))
        self.directories=list(directories)
        self.allow_repetitions=allow_repetitions

    def execute(self,inputs):
        from ..analysis.scalability import load_runs
        return dict(runs=load_runs(self.directories,self.allow_repetitions))


class SampleProfileNode(AnalysisNode):
    def __init__(self,directory,executable,name='profile'):
        super().__init__(name,{},dict(profile='SampleProfile')); self.directory=directory; self.executable=executable

    def execute(self,inputs):
        from ..analysis.profile import load_profile
        return dict(profile=load_profile(self.directory,self.executable))


class ProfileHotspotsNode(AnalysisNode):
    def __init__(self,top_n=10,name='profile_hotspots'):
        super().__init__(name,dict(profile='SampleProfile'),dict(summary='HotspotReport')); self.top_n=top_n

    def execute(self,inputs):
        from ..analysis.profile import hotspots
        return dict(summary=hotspots(inputs['profile'],self.top_n))


class ProfileBalanceNode(AnalysisNode):
    def __init__(self,threshold_pct=10.0,name='profile_balance'):
        super().__init__(name,dict(profile='SampleProfile'),dict(summary='BalanceReport')); self.threshold_pct=threshold_pct

    def execute(self,inputs):
        from ..analysis.profile import balance
        return dict(summary=balance(inputs['profile'],self.threshold_pct))


class WorkScalabilityNode(AnalysisNode):
    def __init__(self,weak=True,efficiency_threshold=0.9,name='work_scalability'):
        super().__init__(name,dict(runs='WorkRunSet'),dict(summary='ScalabilityReport'))
        self.weak=weak; self.threshold=efficiency_threshold

    def execute(self,inputs):
        from ..analysis.scalability import analyze
        return dict(summary=analyze(inputs['runs'],self.weak,self.threshold))


class TrainComponentsNode(AnalysisNode):
    def __init__(self,freeze_path,cores_per_domain=32,variability=True,name='component_model',platform=None,progress=False):
        ports=dict(runs='WorkRunSet')
        if progress:ports['policy']='MPIProgressPolicy'
        super().__init__(name,ports,dict(model='WorkModelBundle'))
        self.freeze_path=freeze_path; self.cores=cores_per_domain; self.variability=variability
        self.platform=platform

    def execute(self,inputs):
        from ..analysis.work_model import train,calibrate_variability,freeze_model
        model,templates=train([r['directory'] for r in inputs['runs']],self.cores)
        if self.variability: calibrate_variability(model,templates)
        if self.platform:
            from ..analysis.platform_costs import attach_calibration
            model=attach_calibration(model,self.platform['placements'],self.platform['links'])
        if 'policy' in inputs:
            from ..analysis.mpi_progress import attach_progress
            model=attach_progress(model,inputs['policy'])
        bundle=freeze_model(model,templates,self.freeze_path)
        bundle['provenance']=[r['provenance'] for r in inputs['runs']]
        return dict(model=bundle)


class CalibrateMPIProgressNode(AnalysisNode):
    def __init__(self,path,name='progress_calibration'):
        super().__init__(name,{},dict(policy='MPIProgressPolicy'));self.path=path

    def execute(self,inputs):
        from ..analysis.mpi_progress import calibrate_progress
        return dict(policy=calibrate_progress(self.path))


class ApplyMPIProgressNode(AnalysisNode):
    def __init__(self,freeze_path,name='progress_model'):
        super().__init__(name,dict(model='WorkModelBundle',policy='MPIProgressPolicy'),dict(model='WorkModelBundle'))
        self.freeze_path=freeze_path

    def execute(self,inputs):
        from ..analysis.mpi_progress import attach_progress
        from ..analysis.work_model import freeze_model,read_templates
        source=inputs['model'];model=attach_progress(source['parameters'],inputs['policy'])
        templates=source['templates']
        if templates is None:templates=read_templates(source['parameters'],source['path'])
        bundle=freeze_model(model,templates,self.freeze_path)
        bundle['parent_model_sha256']=source['sha256']
        return dict(model=bundle)


class NativeCostObservationsNode(AnalysisNode):
    def __init__(self,native_directory,counter_directory,name='native_cost_observations'):
        super().__init__(name,{},dict(observations='NativeInstructionCostObservations'))
        self.native_directory=native_directory;self.counter_directory=counter_directory

    def execute(self,inputs):
        from ..analysis.native_costs import load_observations
        return dict(observations=load_observations(self.native_directory,self.counter_directory))


class CalibrateNativeCostsNode(AnalysisNode):
    def __init__(self,freeze_path,name='native_cost_model'):
        super().__init__(name,dict(model='WorkModelBundle',observations='NativeInstructionCostObservations'),dict(model='WorkModelBundle'))
        self.freeze_path=freeze_path

    def execute(self,inputs):
        from ..analysis.native_costs import calibrate
        from ..analysis.work_model import freeze_model,read_templates
        source=inputs['model'];parameters=calibrate(source['parameters'],inputs['observations'],source['sha256'])
        templates=source['templates']
        if templates is None:templates=read_templates(source['parameters'],source['path'])
        return dict(model=freeze_model(parameters,templates,self.freeze_path))


class FrozenModelNode(AnalysisNode):
    def __init__(self,path,name='component_model'):
        super().__init__(name,{},dict(model='WorkModelBundle')); self.path=path

    def execute(self,inputs):
        path=pathlib.Path(self.path); model=json.loads(path.read_text()); digest=hashlib.sha256(path.read_bytes()).hexdigest()
        certificate=path.with_name(path.name+'.sha256')
        if certificate.exists() and certificate.read_text().strip()!=digest: raise ValueError('Frozen model checksum mismatch')
        return dict(model=dict(parameters=model,templates=None,path=str(path.resolve()),sha256=digest))


class PredictComponentsNode(AnalysisNode):
    def __init__(self,processes,name='prediction'):
        super().__init__(name,dict(model='WorkModelBundle'),dict(prediction='PredictionReport')); self.processes=processes

    def execute(self,inputs):
        from ..analysis.work_model import predict,read_templates
        bundle=inputs['model']; model=bundle['parameters']; templates=bundle['templates']
        if templates is None:
            templates=read_templates(model,bundle['path'])
        result=predict(model,templates,self.processes)
        result['model_sha256']=bundle['sha256']
        return dict(prediction=result)


class ValidatePredictionNode(AnalysisNode):
    def __init__(self,directory,name='validation'):
        super().__init__(name,dict(prediction='PredictionReport'),dict(summary='ValidationReport')); self.directory=directory

    def execute(self,inputs):
        from ..analysis.work_model import validate
        return dict(summary=validate(inputs['prediction'],self.directory))


class SamplingCollectionNode(AnalysisNode):
    def __init__(self,directory,executables,name='sampling_collection'):
        super().__init__(name,{},dict(collection='SamplingCollection')); self.directory=directory; self.executables=executables

    def execute(self,inputs):
        root=pathlib.Path(self.directory)
        return dict(collection=dict(directory=str(root.resolve()),protocol=json.loads((root/'protocol.json').read_text()),
                                    executables=self.executables))


class AdaptiveAcceptanceNode(AnalysisNode):
    def __init__(self,name='adaptive_acceptance'):
        super().__init__(name,dict(collection='SamplingCollection'),dict(summary='SamplingReport'))

    def execute(self,inputs):
        from ..analysis.acceptance import verify_sampling
        source=inputs['collection']
        return dict(summary=verify_sampling(source['directory'],source['protocol'],source['executables']))


class PhaseResponseNode(AnalysisNode):
    def __init__(self,name='phase_response'):
        super().__init__(name,dict(collection='SamplingCollection'),dict(summary='SamplingReport'))

    def execute(self,inputs):
        from ..analysis.phase_response import verify
        source=inputs['collection']
        return dict(summary=verify(source['directory'],source['protocol'],source['executables']))


class AnalysisReportNode(AnalysisNode):
    def __init__(self,input_types,output_path=None,name='report'):
        super().__init__(name,input_types,dict(report='AnalysisReport')); self.output_path=output_path

    def execute(self,inputs):
        result=dict(kind='perflow_analysis_workflow_report',parts=inputs)
        if self.output_path:
            path=pathlib.Path(self.output_path); path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
        return dict(report=result)


class ControlRunsNode(AnalysisNode):
    def __init__(self,root,case,repetitions=3,name='control_runs'):
        super().__init__(name,{},dict(runs='ControlRunSet'));self.root=root;self.case=case;self.repetitions=repetitions

    def execute(self,inputs):
        from ..analysis.controls import load_control_runs
        return dict(runs=load_control_runs(self.root,self.case,self.repetitions))


class ControlBalanceNode(AnalysisNode):
    def __init__(self,threshold_pct=10,name='control_balance'):
        super().__init__(name,dict(runs='ControlRunSet'),dict(summary='BalanceReport'));self.threshold=threshold_pct

    def execute(self,inputs):
        from ..analysis.controls import analyze_balance
        return dict(summary=analyze_balance(inputs['runs'],self.threshold))


class ControlScalabilityNode(AnalysisNode):
    def __init__(self,efficiency_threshold=0.9,name='control_scalability'):
        super().__init__(name,dict(runs='ControlRunSet'),dict(summary='ScalabilityReport'));self.threshold=efficiency_threshold

    def execute(self,inputs):
        from ..analysis.controls import analyze_scalability
        return dict(summary=analyze_scalability(inputs['runs'],self.threshold))


class DependencyTraceNode(AnalysisNode):
    def __init__(self,directory,name='dependency_trace'):
        super().__init__(name,{},dict(trace='MPITrace'));self.directory=directory

    def execute(self,inputs):
        from ..analysis.work_model import load_run
        return dict(trace=load_run(self.directory))


class WaitCauseNode(AnalysisNode):
    def __init__(self,executable,top_n=20,name='wait_causes',model=False):
        ports=dict(trace='MPITrace')
        if model:ports['model']='WorkModelBundle'
        super().__init__(name,ports,dict(summary='DependencyReport'));self.executable=executable;self.top_n=top_n

    def execute(self,inputs):
        from ..analysis.dependency_diagnosis import analyze
        model=inputs.get('model')
        result=analyze(inputs['trace'],self.executable,self.top_n,model=model['parameters'] if model else None)
        if model:result['model_sha256']=model['sha256']
        return dict(summary=result)


class FrozenPredictionNode(AnalysisNode):
    def __init__(self,path,name='prediction'):
        super().__init__(name,{},dict(prediction='PredictionReport'));self.path=path

    def execute(self,inputs):
        from ..analysis.work_model import sha256_file
        path=pathlib.Path(self.path);expected=path.with_name(path.name+'.sha256').read_text().strip()
        if sha256_file(path)!=expected:raise ValueError('Frozen prediction checksum mismatch')
        return dict(prediction=json.loads(path.read_text()))


class ExtractComponentsNode(AnalysisNode):
    def __init__(self,executable,name='components'):
        super().__init__(name,dict(runs='WorkRunSet'),dict(components='ComponentRunSet'));self.executable=executable

    def execute(self,inputs):
        from ..analysis.components import extract_runs
        return dict(components=extract_runs(inputs['runs'],self.executable))


class ComponentBalanceNode(AnalysisNode):
    def __init__(self,processes=None,threshold_pct=10,name='component_balance'):
        super().__init__(name,dict(components='ComponentRunSet'),dict(summary='BalanceReport'))
        self.processes=processes;self.threshold=threshold_pct

    def execute(self,inputs):
        from ..analysis.components import analyze_balance
        return dict(summary=analyze_balance(inputs['components'],self.processes,self.threshold))


class ComponentScalabilityNode(AnalysisNode):
    def __init__(self,efficiency_threshold=0.9,name='component_scalability'):
        super().__init__(name,dict(components='ComponentRunSet'),dict(summary='ScalabilityReport'));self.threshold=efficiency_threshold

    def execute(self,inputs):
        from ..analysis.components import analyze_scalability
        return dict(summary=analyze_scalability(inputs['components'],self.threshold))


class ComponentValidationNode(AnalysisNode):
    def __init__(self,name='component_validation'):
        super().__init__(name,dict(components='ComponentRunSet',prediction='PredictionReport'),dict(summary='ComponentValidationReport'))

    def execute(self,inputs):
        from ..analysis.components import validate_details
        return dict(summary=validate_details(inputs['prediction'],inputs['components']))
