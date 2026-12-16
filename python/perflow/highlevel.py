"""Source-isolated Python analysis DSL compiled to the existing typed dataflow engine.

AnalysisValue is a lazy reference, not a reconstructed legacy dependency PAG.
Use read() for existing traces or read_archive() for sealed multi-scale inputs.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
from .dataflow.codegen import OPERATIONS, compile_workflow


class AnalysisValue:
    def __init__(self,owner,node,port,kind,evidence=None):
        self.owner=owner;self.node=node;self.port=port;self.kind=kind;self.evidence=evidence
    @property
    def V(self):
        if self.kind!='AnalysisEvidence':raise TypeError('.V is available on analysis datasets')
        if not hasattr(self,'_vertices'):
            self._vertices=self.owner.vertices(self)
        return self._vertices
    @property
    def vs(self):return self.V


class PerFlow:
    def __init__(self,name='PerFlowAnalysis'):
        self.name=name;self.nodes=[];self.edges=[];self.bindings={};self.input_types={};self.inputs=[]

    def _binding(self,value,kind='path'):
        key='input_'+str(len(self.bindings)+1)
        self.bindings[key]=str(value) if isinstance(value,Path) else value;self.input_types[key]=kind
        if kind=='path':self.inputs.append(Path(value).resolve())
        elif kind=='list':self.inputs.extend(Path(item).resolve() for item in value if isinstance(item,(str,Path)))
        return {'$input':key}

    def operation(self,operation,parameters=None,inputs=None,port=None):
        """Expose every registered backend, including existing model/predict/validate nodes."""
        if operation not in OPERATIONS:raise ValueError('Unknown analysis operation: '+operation)
        params=dict(parameters or {});cls=OPERATIONS[operation]
        node=cls(**params,name='inspect')
        supplied=dict(inputs or {})
        if set(supplied)!=set(node.inputs):raise ValueError('Analysis inputs must exactly match '+str(list(node.inputs)))
        name='step_'+str(len(self.nodes)+1)
        for target,source in supplied.items():
            self._check(source)
            if source.kind!=node.inputs[target]:raise TypeError('Incompatible analysis port: '+target)
        if port is None:
            if len(node.outputs)!=1:raise ValueError('Select an output port explicitly')
            port=next(iter(node.outputs))
        if port not in node.outputs:raise ValueError('Unknown output port: '+port)
        self.nodes.append(dict(id=name,operation=operation,parameters=params))
        for target,source in supplied.items():self.edges.append({'from':source.node+'.'+source.port,'to':name+'.'+target})
        evidence=next((s if s.kind=='AnalysisEvidence' else s.evidence for s in supplied.values() if s.kind=='AnalysisEvidence' or s.evidence is not None),None)
        result=AnalysisValue(self,name,port,node.outputs[port],evidence)
        if result.kind=='AnalysisEvidence':result.evidence=result
        return result

    def _check(self,value):
        if not isinstance(value,AnalysisValue) or value.owner is not self:raise ValueError('Analysis value belongs to another workflow')

    def read(self,trace,post,*,binary=None,nprocs=None,counter_trace=None,calibration=None,application=None):
        # binary is retained as metadata; the existing postprocessor resolves its
        # recorded module mappings, rather than substituting another executable.
        if nprocs is not None and (isinstance(nprocs,bool) or not isinstance(nprocs,int) or nprocs<1):raise ValueError('Application processes must be a positive integer')
        params=dict(directory=self._binding(trace),post=self._binding(post),
            output_path={'$output':'evidence-'+str(len(self.nodes)+1)},processes=nprocs,application=application)
        for key,value in (('counter_trace',counter_trace),('calibration',calibration)):
            if value is not None:params[key]=self._binding(value)
        return self.operation('read_trace_evidence',params)

    load=read

    def run(self,binary,cmd=None,*,nprocs,output,post,sampling='fixed',frequency=1000,
            minimum_frequency=125,arguments=None,nodes=1,application=None,fixed_library=None,
            adaptive_library=None,counter_library=None,record=None,input_files=None,calibration=None,timeout=600,problem=None):
        """Actually run warmup, baseline and sampling, then declare downstream analysis.

        Call inside an exclusive Slurm allocation. ``nprocs`` is the application's
        MPI rank count. Fixed-frequency sampling is the default; adaptive is opt-in.
        """
        from .analysis.application_run import run_application
        summary=run_application(binary,cmd,nprocs=nprocs,output=output,sampling=sampling,frequency=frequency,
            minimum_frequency=minimum_frequency,arguments=arguments,nodes=nodes,application=application,
            fixed_library=fixed_library,adaptive_library=adaptive_library,counter_library=counter_library,
            record=record,input_files=input_files,timeout=timeout,problem=problem)
        value=self.read(summary['samples'],post,binary=binary,nprocs=nprocs,
            counter_trace=summary['counter_samples'],calibration=calibration,application=application)
        value.collection=summary
        self.nodes[-1]['parameters']['collection_summary']=self._binding(Path(output)/'summary.json')
        return value

    def read_archive(self,directory,case,expected_sha=None):
        return self.operation('read_archive_evidence',dict(directory=self._binding(directory),case=case,
            expected_sha=expected_sha,output_path={'$output':'evidence-'+str(len(self.nodes)+1)}))

    def vertices(self,data,processes=None,mode=None):
        return self.operation('function_vertices',dict(processes=processes,mode=mode),dict(evidence=data))

    def filter(self,vertices,name='*',case_sensitive=False):
        return self.operation('filter_vertices',dict(pattern=name,case_sensitive=case_sensitive),dict(vertices=vertices))

    def hotspot_detection(self,vertices,top_n=10,minimum_pct=0.0,inclusive=False):
        return self.operation('hotspot_vertices',dict(top_n=top_n,minimum_pct=minimum_pct,inclusive=inclusive),dict(vertices=vertices))

    def imbalance_analysis(self,vertices,threshold_pct=10.0,minimum_mean_pct=1.0,only_imbalanced=False):
        return self.operation('imbalance_vertices',dict(threshold_pct=threshold_pct,minimum_mean_pct=minimum_mean_pct,only_imbalanced=only_imbalanced),dict(vertices=vertices))

    def breakdown_analysis(self,vertices):
        if vertices.evidence is None:raise ValueError('Breakdown requires original trace evidence')
        return self.operation('breakdown_vertices',inputs=dict(vertices=vertices,evidence=vertices.evidence))

    def hardware_analysis(self,data,processes=None):
        return self.operation('analyze_hardware',dict(processes=processes),dict(evidence=data))

    def scalability_analysis(self,data,mode='both',function=None):
        return self.operation('analyze_evidence_scalability',dict(mode=mode,function=function),dict(evidence=data))

    def compare(self,datasets,mode,post):
        datasets=list(datasets)
        return self.operation('compare_run_evidence',dict(count=len(datasets),mode=mode,post=self._binding(post),
            output_path={'$output':'comparison-'+str(len(self.nodes)+1)}),
            {f'run_{i+1}':value for i,value in enumerate(datasets)})

    def dependency_analysis(self,directory,binary,top_n=20,model=None):
        trace=self.operation('load_dependency_trace',dict(directory=self._binding(directory)))
        inputs=dict(trace=trace)
        if model is not None:inputs['model']=model
        return self.operation('diagnose_waits',dict(executable=str(binary),top_n=top_n,model=model is not None),inputs)

    def load_model(self,path):return self.operation('load_frozen_model',dict(path=self._binding(path)))
    def predict(self,model,processes):return self.operation('predict_components',dict(processes=processes),dict(model=model))
    def validate(self,prediction,directory):return self.operation('validate_predictions',dict(directory=self._binding(directory)),dict(prediction=prediction))

    def model(self,directories,artifact='model/model.json',cores_per_domain=32,variability=True):
        runs=self.operation('load_work_runs',dict(directories=self._binding(list(map(str,directories)),'list'),allow_repetitions=True))
        return self.operation('model_components',dict(freeze_path={'$output':artifact},cores_per_domain=cores_per_domain,variability=variability),dict(runs=runs))

    def components(self,directories,binary):
        runs=self.operation('load_work_runs',dict(directories=self._binding(list(map(str,directories)),'list'),allow_repetitions=True))
        return self.operation('extract_work_components',dict(executable=str(binary)),dict(runs=runs))

    def component_balance(self,components,processes=None,threshold_pct=10.0):
        return self.operation('analyze_component_balance',dict(processes=processes,threshold_pct=threshold_pct),dict(components=components))

    def component_scalability(self,components,efficiency_threshold=0.9):
        return self.operation('analyze_component_scalability',dict(efficiency_threshold=efficiency_threshold),dict(components=components))

    def sampling_analysis(self,directory,executables):
        collection=self.operation('load_sampling_results',dict(directory=self._binding(directory),executables=executables))
        return dict(overhead=self.operation('verify_sampling',inputs=dict(collection=collection)),
                    phase_response=self.operation('verify_phase_response',inputs=dict(collection=collection)))

    def report(self,*values,output,attrs=None,generate_only=False,**named):
        """Emit actual Python source, then execute it in a fresh process under Slurm."""
        if attrs is not None and (not isinstance(attrs,list) or any(not isinstance(a,str) for a in attrs)):raise ValueError('attrs must be a list of attribute names')
        named={**{'result_'+str(i+1):value for i,value in enumerate(values)},**named}
        if not named:raise ValueError('Report needs at least one analysis result')
        for value in named.values():self._check(value)
        root=Path(output).resolve()
        if root.exists():raise ValueError('Report output must be a new directory')
        if any(root==path or path in root.parents for path in self.inputs):raise ValueError('Report output must be outside analysis inputs')
        if not generate_only and not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Execute analysis through Slurm; generate_only=True only emits source')
        # A report is an ordinary node: failed upstream passes cannot create a
        # successful report, and filtering is preserved along each input edge.
        result=self.operation('report_analysis',dict(input_types={key:v.kind for key,v in named.items()}),named)
        spec=dict(schema=1,name=self.name,inputs=self.input_types,nodes=self.nodes,edges=self.edges,outputs=dict(analysis=result.node+'.'+result.port))
        root.mkdir(parents=True)
        compile_workflow(spec,self.bindings,root/'generated')
        (root/'display.json').write_text(json.dumps(dict(attrs=attrs),indent=2),encoding='utf-8')
        if generate_only:return dict(generated=str(root/'generated/generated_analysis.py'))
        command=[sys.executable,str(root/'generated/generated_analysis.py'),'--output',str(root/'execution')]
        subprocess.run(command,check=True)
        return dict(generated=str(root/'generated/generated_analysis.py'),report=str(root/'execution/report.html'),
            results=str(root/'execution/results.json'),execution=str(root/'execution/execution.json'))
