"""Run component-time and communication-volume models with largest scale held out."""
import argparse,pathlib
from backend import load,native,model_metrics,volume,save
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for key in ('root','collection','output'):p.add_argument('--'+key,required=True)
    p.add_argument('--amss-volume-model')
    a=p.parse_args();config=vars(a);data=load(config);out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=True)
    for app in ('lulesh','amss'):
        result=dict(time_model=model_metrics(data,app,native(data,config,app,'model')),
                    volume_model=volume(data,config,app))
        save(out/f'02-{app}-models.json',result)
