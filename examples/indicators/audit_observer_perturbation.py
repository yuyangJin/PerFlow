"""Training-only diagnostic that restores recorded observer delays to the DAG.

This is not an application prediction: it uses timestamps and observer delays
from an already instrumented execution to locate residual measurement effects.
"""
import argparse,collections,gc,json,math,pathlib,statistics,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.analysis.work_model import load_run,sha256_file
from perflow.analysis.work_templates import annotate
from perflow.analysis.platform_costs import transfer_time
from perflow.analysis.dependency_model import build_mpi_graph
from perflow.analysis.mpi_progress import calibrate_progress,progress_required


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--model',required=True);parser.add_argument('--directory',required=True)
    parser.add_argument('--progress-calibration',required=True);parser.add_argument('--output',required=True);args=parser.parse_args()
    model=json.loads(pathlib.Path(args.model).read_text());run=annotate(load_run(args.directory));p=run['ranks']
    training={str(pathlib.Path(r['path']).parent.parent.resolve()) for r in model['training_inputs'] if r['path'].endswith('.work.events.csv')}
    if str(pathlib.Path(args.directory).resolve()) not in training:raise ValueError('Observer audit is training-only')
    policy=calibrate_progress(args.progress_calibration);origin=min(r['clock_origin_s'] for r in run['rows'])
    summary=[]
    for rank,events in enumerate(run['traces']):
        previous=run['rows'][rank]['clock_origin_s'];total=0
        for event in events:
            observer=event['start_s']-previous-event['compute_s']
            if observer < -5e-8:raise ValueError('Event timestamps do not conserve observer time')
            event['observer_before_s']=max(observer,0);total+=observer
            event['observed_gap_s']=event['compute_s']+max(observer,0)
            previous=event['start_s']+event['duration_s']
        events[0]['observed_gap_s']+=run['rows'][rank]['clock_origin_s']-origin
        assert abs(total-run['rows'][rank]['observer_s'])<1e-5
        summary.append(dict(rank=rank,observer_s=total,compute_s=run['rows'][rank]['compute']['wall_s'],
            mpi_s=run['rows'][rank]['communication']['wall_s'],region_s=run['rows'][rank]['region_s']))
    actual=statistics.fmean(r['communication']['wall_s'] for r in run['rows'])
    result=dict(is_prediction=False,training_only=True,model_sha256=sha256_file(args.model),
        input_directory=str(pathlib.Path(args.directory).resolve()),rank_observer=summary,actual_mean_mpi_s=actual,variants={})
    for cooperative in (False,True):
        graph,solution=build_mpi_graph(run['traces'],lambda r,e:e['observed_gap_s'],
            lambda r,e:model['local_api_s'].get(e['function'],0),
            lambda s,r,p:transfer_time(model,p,r['peer'],s['peer'],s['bytes']),
            lambda e,p:model['collective_per_log2_s'].get(e['function'],0)*max(math.log2(p),1),
            eager_bytes=max(policy['eager_send_sizes']) if cooperative else 0,
            receiver_progress=(lambda s,r,p:progress_required(policy,s,r,p)) if cooperative else None)
        name='observed_compute_plus_observer_cooperative' if cooperative else 'observed_compute_plus_observer_async'
        value=dict(mean_mpi_s=statistics.fmean(solution['communication_s']),
            mpi_error_pct=100*(statistics.fmean(solution['communication_s'])/actual-1),critical_path_s=solution['program_s'],
            warning='Compute nodes include observed instrumentation delays; these are not native application compute estimates',
            components=[dict(phase=key,mean_mpi_s=statistics.fmean(row['communication_s'])) for key,row in solution['components'].items()])
        result['variants'][name]=value;print(name,json.dumps({k:v for k,v in value.items() if k!='components'}),flush=True)
        del graph,solution;gc.collect()
    pathlib.Path(args.output).write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':main()
