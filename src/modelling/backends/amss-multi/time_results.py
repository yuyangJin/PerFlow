"""Independent result checking and typed high-level report primitives.

The costly frozen graph predictions are reused only after SHA checks. Work
quantities and reference timing comparisons are recomputed independently.
"""
import argparse,gzip,json,pathlib,pickle,statistics as st
from collect import read,save
from time_model import digest
from perflow.dataflow.analysis_nodes import AnalysisNode
from perflow.dataflow.graph import DataflowGraph,NodeState

def bundle(root,app,validation_job):
    directory=pathlib.Path(root)/'multinode-time-results'/str(validation_job);validation=read(directory/'validation.json');frozen_path=pathlib.Path(validation['model_directory'])/'freeze.json'
    if digest(frozen_path)!=validation['freeze_sha256']:raise ValueError('Validation freeze changed')
    frozen=read(frozen_path);entry=next(r for r in frozen['models'] if r['application']==app)
    for field in ('model','prediction','algorithm'):
        if digest(entry[field])!=entry[field+'_sha256']:raise ValueError('Changed frozen '+field)
    return dict(application=app,directory=str(directory),entry=entry,prediction=read(entry['prediction']),validation=validation['applications'][app],
        validation_sha256=digest(directory/'validation.json'),prospective=read(directory/'prospective.json'))

def work_quantities(data):
    with gzip.open(data['entry']['model'],'rb') as stream:model=pickle.load(stream)
    steps=data['prediction']['steps'];p=data['prediction']['processes'];instructions=[];calls=[];payload=[]
    for rank in range(p):
        ins=0;count=0;bytes_=0
        for label,multiplier in [('prefix',1),('step',steps-1),('tail',1)]:
            for event in model['templates'][label][rank]:
                ins+=multiplier*event['instructions'];count+=multiplier*(event['function']!='TAIL')
                bytes_+=multiplier*event['bytes']*(event['function'] not in ('TAIL','Wait','Waitall'))
        instructions.append(ins);calls.append(count);payload.append(bytes_)
    if st.fmean(instructions)!=data['prediction']['instructions_mean']:raise ValueError('Independent work estimate differs from frozen prediction')
    return dict(instructions_mean=st.fmean(instructions),mpi_calls_mean=st.fmean(calls),payload_bytes_mean=st.fmean(payload),
        observed_instruction_error_pct=data['validation']['instructions_error_pct'],independent_quantity_equality=True)

def compare(data,prediction):
    p=prediction['processes'];steps=prediction['steps'];directory=pathlib.Path(data['directory']);app=data['application'];checks=[];inputs=[]
    for repetition in (1,2,3):
        run=directory/app/f'I{steps}'/f'rep{repetition}';rows=[]
        for rank in range(p):
            path=run/'reference/measurement'/f'rank_{rank}.json';row=read(path);rows.append(row);inputs.append(dict(path=str(path),sha256=digest(path)))
        baseline=read(run/'baseline/run.json');reference=read(run/'reference/run.json')
        observed=dict(compute=st.fmean(r['compute_s'] for r in rows),mpi=st.fmean(r['mpi_s'] for r in rows),program=max(r['region_s'] for r in rows))
        error={k:100*(prediction['metrics'][k]/v-1) for k,v in observed.items()};overhead=100*(reference['application_s']/baseline['application_s']-1)
        placement={(r['host'],r['cpu']) for r in rows};coverage=all(r['valid'] and r['affinity_count']==1 for r in rows) and len(placement)==p and len({h for h,c in placement})==4
        checks.append(dict(repetition=repetition,observed=observed,predicted=prediction['metrics'],error_pct=error,reference_overhead_pct=overhead,
            quality_passed=coverage and abs(overhead)<=5,time_passed=all(abs(e)<10 for e in error.values())))
    result=dict(application=app,processes=p,steps=steps,transport=prediction.get('transport','default'),repetitions=checks,
        maximum_absolute_error_pct={k:max(abs(c['error_pct'][k]) for c in checks) for k in ('compute','mpi','program')},
        passed=all(c['quality_passed'] and c['time_passed'] for c in checks),inputs=inputs,
        prospective=data['prospective'],validation_job=pathlib.Path(data['directory']).name,
        validation_sha256=data['validation_sha256'],scope=prediction['axis'])
    minimum=min(c['observed']['mpi'] for c in checks);maximum=max(c['observed']['mpi'] for c in checks)
    result['reference_variation']=dict(mpi_min_s=minimum,mpi_max_s=maximum,
        best_possible_single_fixed_forecast_max_relative_error_pct=100*(maximum-minimum)/(maximum+minimum),
        meaning='For these reference observations, any one fixed MPI-time prediction has at least this maximum relative error; a state-dependent predictor would need additional information')
    if result['passed']!=data['validation']['time_passed']:raise ValueError('Independent validation verdict differs')
    return result

class Source(AnalysisNode):
    def __init__(self,name,root,app,job):super().__init__(name,{},dict(bundle='FourNodeTimeBundle'));self.args=(root,app,job)
    def execute(self,inputs):return dict(bundle=bundle(*self.args))
class Work(AnalysisNode):
    def __init__(self,name):super().__init__(name,dict(bundle='FourNodeTimeBundle'),dict(work='InstructionAndCommunicationWork'))
    def execute(self,inputs):return dict(work=work_quantities(inputs['bundle']))
class FrozenPrediction(AnalysisNode):
    def __init__(self,name):super().__init__(name,dict(bundle='FourNodeTimeBundle',work='InstructionAndCommunicationWork'),dict(prediction='FrozenDependencyPrediction'))
    def execute(self,inputs):
        if inputs['work']['instructions_mean']!=inputs['bundle']['prediction']['instructions_mean']:raise ValueError('Work contract changed')
        return dict(prediction=inputs['bundle']['prediction'])
class Validate(AnalysisNode):
    def __init__(self,name):super().__init__(name,dict(bundle='FourNodeTimeBundle',prediction='FrozenDependencyPrediction'),dict(result='FourNodeTimeValidation'))
    def execute(self,inputs):return dict(result=compare(inputs['bundle'],inputs['prediction']))
class Report(AnalysisNode):
    def __init__(self,name):super().__init__(name,dict(lulesh='FourNodeTimeValidation',amss='FourNodeTimeValidation'),dict(report='TwoApplicationTimeReport'))
    def execute(self,inputs):return dict(report=dict(applications=inputs,all_passed=all(r['passed'] for r in inputs.values())))

def generated(root,jobs,out):
    code=['# Generated PerFlow analysis program; numerical application remains separate.',
        'from time_results import *',f'root={root!r}',f'out=pathlib.Path({str(out)!r})','graph=DataflowGraph("FourNodeWorkPrediction")']
    edges=[]
    for app in ('lulesh','amss'):
        code += [f'{app}_source=Source({app+"_source"!r},root,{app!r},{str(jobs[app])!r})',f'{app}_work=Work({app+"_work"!r})',
            f'{app}_prediction=FrozenPrediction({app+"_prediction"!r})',f'{app}_validate=Validate({app+"_validate"!r})']
        code += [f'graph.add_node({app}_{k})' for k in ('source','work','prediction','validate')]
        edges += [(app+'_source',app+'_work','bundle','bundle'),(app+'_source',app+'_prediction','bundle','bundle'),
            (app+'_work',app+'_prediction','work','work'),(app+'_source',app+'_validate','bundle','bundle'),
            (app+'_prediction',app+'_validate','prediction','prediction'),(app+'_validate','report','result',app)]
    code+=['report=Report("report")','graph.add_node(report)']
    for source,target,sp,tp in edges:code.append(f'graph.connect({source},{target},{tp!r},source_port={sp!r},target_port={tp!r})')
    code += ['results=graph.execute()',"value=results[report.node_id]['report']","save(out/'workflow-report.json',value)",
        "save(out/'workflow-checks.json',dict(nodes=len(graph.nodes),edges=len(graph.edges),completed=all(n.state==NodeState.COMPLETED for n in graph.nodes),direct_equality=value==read(out/'direct-report.json'),frozen_graph_results_reused_after_hash_checks=True))",
        "assert value==read(out/'direct-report.json')",'assert all(n.state==NodeState.COMPLETED for n in graph.nodes)']
    path=out/'generated_time_analysis.py';path.write_text('\n'.join(code)+'\n');return path

def main():
    import os,subprocess,sys
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--lulesh-job',required=True);p.add_argument('--amss-job',required=True);p.add_argument('--output',required=True);a=p.parse_args();out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=True)
    jobs=dict(lulesh=a.lulesh_job,amss=a.amss_job);applications={};quantities={}
    for app,job in jobs.items():
        data=bundle(a.root,app,job);quantities[app]=work_quantities(data);applications[app]=compare(data,data['prediction'])
    save(out/'work-quantities.json',quantities);save(out/'direct-report.json',dict(applications=applications,all_passed=all(r['passed'] for r in applications.values())))
    save(out/'results-summary.json',dict(applications={app:{k:v for k,v in result.items() if k!='inputs'} for app,result in applications.items()},
        work_quantities=quantities,all_passed=all(r['passed'] for r in applications.values()),
        acceptance='Each compute/MPI/program error <10% in each of three prospective full runs, reference pair absolute difference <=5%',
        unseen_process_count_extrapolation_validated=False,accepted_single_node_models_replaced=False,
        numerical_application_sources_modified=False,git_committed=False,git_pushed=False))
    path=generated(a.root,jobs,out);env=os.environ.copy();env['PYTHONPATH']=str(pathlib.Path(__file__).parent)+os.pathsep+env.get('PYTHONPATH','')
    with (out/'generated-analysis.log').open('w') as log:subprocess.run([sys.executable,str(path)],env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=1200)
    print('INDEPENDENT_TWO_APPLICATION_REPORT',json.dumps({app:r['maximum_absolute_error_pct'] for app,r in applications.items()}),flush=True)
    print('TWO_APPLICATIONS_PASSED',all(r['passed'] for r in applications.values()),flush=True)
if __name__=='__main__':main()
