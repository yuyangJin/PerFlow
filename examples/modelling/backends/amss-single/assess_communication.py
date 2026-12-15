"""Training-only assessment before committing to a new prospective prediction."""
import argparse,pathlib,statistics as st
from communication_model import build,predict_v2
from predict import save
from collect import read_run
from reports import error
def main():
    p=argparse.ArgumentParser()
    for key in ('root','calibration-job','output'):p.add_argument('--'+key,required=True)
    a=p.parse_args();root=pathlib.Path(a.root);out=pathlib.Path(a.output)
    training=root/'amss-results/7482';model=build(training,root/f'amss-results/{a.calibration_job}/communication-calibration.json')
    checks=[]
    for steps in (12,24):
        prediction=predict_v2(model,steps);rows=read_run(training/f'reference_{steps}')['ranks']
        metrics={k:dict(predicted=x,observed=y,error_pct=error(x,y)) for k,x,y in (
            ('compute',st.fmean(prediction['compute_s']),st.fmean(r['compute_s'] for r in rows)),
            ('communication',st.fmean(prediction['communication_s']),st.fmean(r['mpi_s'] for r in rows)),
            ('region',prediction['region_s'],max(r['region_s'] for r in rows)))}
        checks.append(dict(steps=steps,metrics=metrics,prediction=prediction))
        print('TRAINING_ASSESSMENT',steps,metrics,flush=True)
    save(out/'training-assessment.json',dict(training_only=True,target_data_used=False,results=checks))
    save(out/'candidate-model.json',model)
if __name__=='__main__':main()
