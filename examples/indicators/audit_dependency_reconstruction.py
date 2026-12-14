"""Training diagnosis with observed compute; explicitly NOT a prediction.

This distinguishes computation-cost errors from missing communication
semantics. It must never be used as held-out accuracy evidence.
"""
import argparse,collections,gc,json,math,pathlib,statistics,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.analysis.work_model import load_run,sha256_file
from perflow.analysis.work_templates import annotate,phase_keys
from perflow.analysis.platform_costs import transfer_time
from perflow.analysis.dependency_model import build_mpi_graph


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--model',required=True);parser.add_argument('--directory',required=True)
    parser.add_argument('--output',required=True);parser.add_argument('--evaluated-holdout-checks');args=parser.parse_args()
    model=json.loads(pathlib.Path(args.model).read_text());run=annotate(load_run(args.directory));p=run['ranks']
    training_only=p in model['training_processes']
    if not training_only:
        if not args.evaluated_holdout_checks:raise ValueError('Held-out replay needs an already completed numerical validation certificate')
        certificate=json.loads(pathlib.Path(args.evaluated_holdout_checks).read_text())
        assert certificate['model_sha256']==sha256_file(args.model) and certificate['frozen_prediction_before_collection']
        repetition=int(pathlib.Path(args.directory).name.removeprefix('rep'))
        measured=next(r['actual'] for r in certificate['repetitions'] if r['repetition']==repetition)
        assert abs(measured['mean_compute_s']-statistics.fmean(r['compute']['wall_s'] for r in run['rows']))<1e-6
        assert abs(measured['mean_communication_s']-statistics.fmean(r['communication']['wall_s'] for r in run['rows']))<1e-6
    mean=statistics.fmean
    actual=dict(mean_compute_s=mean(row['compute']['wall_s'] for row in run['rows']),
        mean_mpi_s=mean(row['communication']['wall_s'] for row in run['rows']),
        mean_observer_s=mean(row['observer_s'] for row in run['rows']))
    result=dict(is_prediction=False,training_only=training_only,kind='observed_compute_dependency_reconstruction',
        input_role='application training' if training_only else 'previously evaluated holdout, diagnostic only',
        certificate=args.evaluated_holdout_checks,
        model_sha256=sha256_file(args.model),directory=run['directory'],actual=actual,variants={})
    measured=collections.defaultdict(float)
    for rank,row in enumerate(run['rows']):
        keys=phase_keys(run['directory'],rank)
        for component in row['components']:measured[keys[component['context']]]+=component['communication']['wall_s']/p
    for calibrated in (False,True):
        graph,solution=build_mpi_graph(run['traces'],lambda r,e:e['compute_s'],
            lambda r,e:model['local_api_s'].get(e['function'],0) if calibrated else 0,
            lambda send,recv,p:transfer_time(model,p,recv['peer'],send['peer'],send['bytes']) if calibrated else 0,
            lambda e,p:model['collective_per_log2_s'].get(e['function'],0)*max(math.log2(p),1) if calibrated else 0)
        name='observed_compute_calibrated_services' if calibrated else 'observed_compute_zero_services'
        value=dict(mean_compute_s=mean(solution['compute_s']),mean_mpi_s=mean(solution['communication_s']),
            critical_path_s=solution['program_s'],mpi_error_pct=100*(mean(solution['communication_s'])/actual['mean_mpi_s']-1),
            components=[dict(phase=key,mean_mpi_s=mean(value['communication_s']),actual_mean_mpi_s=measured[key])
                        for key,value in solution['components'].items()])
        result['variants'][name]=value
        print(name,json.dumps({k:v for k,v in value.items() if k!='components'}),flush=True)
        del graph,solution;gc.collect()
    pathlib.Path(args.output).write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':main()
