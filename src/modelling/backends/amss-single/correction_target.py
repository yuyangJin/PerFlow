"""Three predeclared new paired targets, only after a new prospective freeze."""
import argparse,datetime,pathlib
from collect import run,read_run
from reports import frozen,validate
from predict import save,digest
def main():
    p=argparse.ArgumentParser()
    for key in ('root','model-job','output'):p.add_argument('--'+key,required=True)
    a=p.parse_args();root=pathlib.Path(a.root);out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=True)
    directory=root/f'amss-results/{a.model_job}';parameters,prediction,freeze=frozen(directory)
    protocol=dict(started_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),freeze=freeze,
        model_job=a.model_job,repetitions=3,steps=48,processes=8,
        order=['baseline','reference','trace'],acceptance='all repetitions and all three time metrics <=5%; disclose mean/range too')
    save(out/'protocol.json',protocol)
    results=[]
    for rep in (1,2,3):
        target=out/f'rep{rep}';target.mkdir()
        save(target/'prospective-record.json',dict(started_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),freeze=freeze,model_job=a.model_job))
        binary=root/'amss-results/7480/bin/ABE';probe=root/'amss-results/7482/bin'
        baseline=run(binary,target/'baseline',8,48)
        reference=run(binary,target/'reference',8,48,probe/'reference.so')
        trace=run(binary,target/'trace',8,48,probe/'trace.so')
        save(target/'measurement-overhead.json',{k:100*(v['application_s']/baseline['application_s']-1) for k,v in dict(reference=reference,trace=trace).items()})
        result=validate(prediction,target,directory);results.append(result);save(target/'validation.json',result)
        print('NEW_PROSPECTIVE_VALIDATION',rep,result['metrics'],flush=True)
    import statistics as st
    metrics={k:dict(errors_pct=[r['metrics'][k]['error_pct'] for r in results],
        mean_error_pct=st.fmean(r['metrics'][k]['error_pct'] for r in results),
        max_absolute_error_pct=max(abs(r['metrics'][k]['error_pct']) for r in results)) for k in results[0]['metrics']}
    save(out/'correction-validation.json',dict(passed=all(r['passed'] for r in results),metrics=metrics,
        repetitions=3,model_job=a.model_job,model_sha256=freeze['model_sha256'],prediction_sha256=freeze['prediction_sha256']))
    frozen(directory)
    print('AMSS_NEW_TARGET_VALIDATION_COMPLETE',metrics,flush=True)
if __name__=='__main__':main()
