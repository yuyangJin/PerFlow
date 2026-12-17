"""Freeze independently produced application predictions as one manifest.

No target data is read. This also preserves a completed application model
when an unrelated application calibration was rejected in a combined job.
"""
import argparse,datetime,gzip,pathlib,pickle
from collect import save
from time_model import digest
p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--lulesh-job');p.add_argument('--amss-job');p.add_argument('--output',required=True);p.add_argument('--apps',default='lulesh,amss');a=p.parse_args()
root=pathlib.Path(a.root);records=[]
for app,job in [('lulesh',a.lulesh_job),('amss',a.amss_job)]:
    if app not in a.apps.split(','):continue
    if not job:raise ValueError('Missing source model job for '+app)
    directory=root/'multinode-time-results'/job;model=directory/'model'/(app+'-model.pkl.gz');prediction=directory/'model'/(app+'-prediction.json');algorithm=directory/'scripts/time_model.py'
    with gzip.open(model,'rb') as stream:parameters=pickle.load(stream)
    if parameters['target_data_used'] or parameters['waiting_times_fitted']:raise ValueError('Invalid model provenance')
    for record in parameters['inputs']:
        if digest(record['path'])!=record['sha256']:raise ValueError('Changed training input')
    records.append(dict(application=app,model=str(model),model_sha256=digest(model),prediction=str(prediction),prediction_sha256=digest(prediction),
        algorithm=str(algorithm),algorithm_sha256=digest(algorithm),inputs=parameters['inputs']))
out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=False)
save(out/'freeze.json',dict(frozen_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),models=records,target_data_read=False,
    axis='Short-run iteration extrapolation at fixed four-node layouts; not unseen-process-count extrapolation'))
