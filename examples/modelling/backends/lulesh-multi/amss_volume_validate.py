"""Validate frozen geometry predictions; never calibrate on validation data."""
import argparse,importlib.util,pathlib
from amss_volume_model import read,save,digest

def frozen(directory):
    directory=pathlib.Path(directory);record=read(directory/'freeze.json')
    if digest(directory/'model.json')!=record['model_sha256']:raise ValueError('Frozen volume model changed')
    source=record['algorithm']['path']
    if digest(source)!=record['algorithm']['sha256']:raise ValueError('Frozen algorithm changed')
    spec=importlib.util.spec_from_file_location('frozen_amss_volume_algorithm',source)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    model=read(directory/'model.json')
    for item in model['inputs']:
        if digest(item['path'])!=item['sha256']:raise ValueError('Training evidence changed')
    for item in record['predictions']:
        if digest(item['path'])!=item['sha256'] or digest(item['geometry_path'])!=item['geometry_sha256']:raise ValueError('Frozen prediction/geometry changed')
    return model,record,module

def check(directory,processes,measurement):
    model,record,module=frozen(directory)
    item=next(p for p in record['predictions'] if p['processes']==processes)
    prediction=read(item['path']);recomputed=module.predict(model,read(item['geometry_path']))
    if recomputed!=prediction:raise ValueError('Geometry prediction recomputation differs')
    result=module.validate(prediction,measurement)
    result.update(model_sha256=record['model_sha256'],prediction_sha256=item['sha256'],
                  prospective=processes==record['new_prospective_processes'])
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for key in ('model','measurement','output'):p.add_argument('--'+key,required=True)
    p.add_argument('--processes',type=int,required=True);a=p.parse_args()
    result=check(a.model,a.processes,a.measurement);save(a.output,result)
    print('AMSS_VOLUME_VALIDATION',a.processes,result['largest_absolute_error_pct'],result['all_ranks_exact'],result['all_contexts_exact'],flush=True)
