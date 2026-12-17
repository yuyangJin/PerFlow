"""Prospective full runs after frozen predictions; disclose all repetitions."""
import argparse,datetime,json,os,pathlib,statistics as st
from collect import read,save
from time_collect import CASES,run
from time_model import digest

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--output',required=True);parser.add_argument('--model',required=True);parser.add_argument('--apps',default='lulesh,amss');parser.add_argument('--warmup',action='store_true');args=parser.parse_args()
    root=pathlib.Path(args.root);out=pathlib.Path(args.output);model=pathlib.Path(args.model);frozen=read(model/'freeze.json')
    for record in frozen['models']:
        for field in ('model','prediction'):
            if digest(record[field])!=record[field+'_sha256']:raise ValueError('Frozen '+field+' changed')
        for source in record['inputs']:
            if digest(source['path'])!=source['sha256']:raise ValueError('Training input changed')
        if digest(record['algorithm'])!=record['algorithm_sha256']:raise ValueError('Frozen algorithm changed')
    save(out/'prospective.json',dict(model_directory=str(model),freeze_sha256=digest(model/'freeze.json'),
        validation_started_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),target_run_started_after_freeze=True,
        warmup_protocol='One shortest-training-length baseline/reference pair, recorded separately before the three full-length pairs' if args.warmup else 'No application warmup'))
    result={}
    for app in args.apps.split(','):
        case=CASES[app]
        entry=next(r for r in frozen['models'] if r['application']==app)
        prediction=read(entry['prediction']);checks=[];target=case['target'];p=case['processes']
        if app=='amss':
            os.environ['TIME_AMSS_TRANSPORT']=prediction.get('transport','default')
            if prediction.get('endpoint_warmup'):os.environ['TIME_MPI_WARMUP']='1'
        if args.warmup:
            for mode in ('baseline','reference'):run(root,out,out/'hostfile',app,min(case['train']),mode,0)
        for rep in (1,2,3):
            run(root,out,out/'hostfile',app,target,'baseline',rep)
            reference=run(root,out,out/'hostfile',app,target,'reference',rep)
            directory=out/app/f'I{target}'/f'rep{rep}'/'reference/measurement';rows=[read(directory/f'rank_{r}.json') for r in range(p)]
            observed=dict(compute=st.fmean(r['compute_s'] for r in rows),mpi=st.fmean(r['mpi_s'] for r in rows),program=max(r['region_s'] for r in rows))
            error={k:100*(prediction['metrics'][k]/v-1) for k,v in observed.items()}
            checks.append(dict(repetition=rep,observed=observed,predicted=prediction['metrics'],error_pct=error,
                reference_overhead_pct=reference['overhead_pct'],reference_quality_5pct=abs(reference['overhead_pct'])<=5,
                all_time_errors_below_10pct=all(abs(e)<10 for e in error.values())))
            result[app]=dict(repetitions=checks);save(out/'validation-progress.json',result)
            print('WORK_VALIDATION',app,json.dumps(checks[-1]),flush=True)
        trace=run(root,out,out/'hostfile',app,target,'trace',1)
        rows=[read(out/app/f'I{target}'/'rep1/trace/measurement'/f'rank_{r}.json') for r in range(p)]
        work=st.fmean(sum(e['instructions'] for e in row['events']) for row in rows)
        result[app].update(instructions_observed_mean=work,instructions_predicted_mean=prediction['instructions_mean'],instructions_error_pct=100*(prediction['instructions_mean']/work-1),
            trace_overhead_pct=trace['overhead_pct'],time_passed=all(c['all_time_errors_below_10pct'] and c['reference_quality_5pct'] for c in checks),
            maximum_absolute_error_pct={k:max(abs(c['error_pct'][k]) for c in checks) for k in ('compute','mpi','program')})
        save(out/'validation-progress.json',result)
    save(out/'validation.json',dict(applications=result,all_passed=all(r['time_passed'] for r in result.values()),
        axis='Short-run iteration extrapolation at fixed four-node target layouts; not unseen-rank validation',
        model_directory=str(model),freeze_sha256=digest(model/'freeze.json')))
if __name__=='__main__':main()
