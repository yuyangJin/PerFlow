"""Training-only observed-compute diagnosis; no held-out application reads."""
import argparse,collections,gc,json,math,pathlib,statistics,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.analysis.work_model import load_run,sha256_file,read_templates,predict
from perflow.analysis.work_templates import annotate,phase_keys
from perflow.analysis.platform_costs import transfer_time
from perflow.analysis.dependency_model import build_mpi_graph
from perflow.analysis.mpi_progress import calibrate_progress,progress_required


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--model',required=True);parser.add_argument('--directory',required=True)
    parser.add_argument('--progress-calibration',required=True);parser.add_argument('--output',required=True)
    parser.add_argument('--frozen-prediction');args=parser.parse_args()
    model=json.loads(pathlib.Path(args.model).read_text());out=pathlib.Path(args.output);out.mkdir(parents=True,exist_ok=True)
    policy=calibrate_progress(args.progress_calibration);(out/'progress-policy.json').write_text(json.dumps(policy,indent=2)+'\n')
    if args.frozen_prediction:
        frozen=json.loads(pathlib.Path(args.frozen_prediction).read_text())
        observed=predict(model,read_templates(model,args.model),frozen['processes'])
        observed['model_sha256']=sha256_file(args.model)
        assert observed==frozen,'Default frozen prediction changed'
        (out/'default-prediction-equivalence.json').write_text(json.dumps(dict(passed=True,model_sha256=sha256_file(args.model)),indent=2)+'\n')
        print('DEFAULT_FROZEN_PREDICTION_UNCHANGED',flush=True);gc.collect()
    run=annotate(load_run(args.directory));p=run['ranks'];directory=str(pathlib.Path(args.directory).resolve())
    trained_directories={str(pathlib.Path(row['path']).parent.parent.resolve()) for row in model['training_inputs']
        if row['path'].endswith('.work.events.csv')}
    if directory not in trained_directories or p not in model['training_processes']:
        raise ValueError('Progress diagnosis requires an actual model training run')
    actual=statistics.fmean(row['communication']['wall_s'] for row in run['rows']);measured=collections.defaultdict(float)
    for rank,row in enumerate(run['rows']):
        keys=phase_keys(run['directory'],rank)
        for component in row['components']:measured[keys[component['context']]]+=component['communication']['wall_s']/p
    result=dict(is_prediction=False,training_only=True,model_sha256=sha256_file(args.model),
        input_directory=directory,progress_policy=policy,actual_mean_mpi_s=actual,variants={})
    for mode in ('asynchronous_reference','receiver_handshake','receiver_handshake_eager_send'):
        callback=None if mode=='asynchronous_reference' else lambda s,r,p:progress_required(policy,s,r,p)
        eager=max(policy['eager_send_sizes']) if mode=='receiver_handshake_eager_send' else 0
        graph,solution=build_mpi_graph(run['traces'],lambda r,e:e['compute_s'],
            lambda r,e:model['local_api_s'].get(e['function'],0),
            lambda s,r,p:transfer_time(model,p,r['peer'],s['peer'],s['bytes']),
            lambda e,p:model['collective_per_log2_s'].get(e['function'],0)*max(math.log2(p),1),
            eager_bytes=eager,receiver_progress=callback)
        value=dict(mean_compute_s=statistics.fmean(solution['compute_s']),mean_mpi_s=statistics.fmean(solution['communication_s']),
            mpi_error_pct=100*(statistics.fmean(solution['communication_s'])/actual-1),
            critical_path_s=solution['program_s'],progress_messages=solution.get('receiver_progress_gated_messages',0),
            components=[dict(phase=key,mean_mpi_s=statistics.fmean(component['communication_s']),actual_mean_mpi_s=measured[key])
                for key,component in solution['components'].items()])
        result['variants'][mode]=value
        print(mode,json.dumps({k:v for k,v in value.items() if k!='components'}),flush=True)
        del graph,solution;gc.collect()
    (out/'progress-training-diagnosis.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':main()
