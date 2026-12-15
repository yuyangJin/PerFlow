"""Verify both applications' actual multi-node adaptive and full-record data."""
import argparse,pathlib
from backend import load,sampling,save
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--collection',required=True);p.add_argument('--output',required=True)
    a=p.parse_args();out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=True)
    save(out/'01-sampling.json',sampling(load(vars(a))))
