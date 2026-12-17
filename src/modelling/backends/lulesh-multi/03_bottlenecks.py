"""Locate source hotspots, rank imbalance and strong-scaling bottlenecks."""
import argparse,pathlib
from backend import load,native,source_profile,save
from perflow.analysis.profile import hotspots,balance
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for key in ('root','collection','output'):p.add_argument('--'+key,required=True)
    a=p.parse_args();config=vars(a);data=load(config);out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=True)
    for app in ('lulesh','amss'):
        prof=source_profile(data,app)
        save(out/f'03-{app}-bottlenecks.json',dict(hotspots=hotspots(prof),balance=balance(prof),scalability=native(data,config,app,'scalability')))
