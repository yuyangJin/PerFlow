"""Indicator 1: actual AMSS adaptive output, rate changes and paired overhead."""
import argparse
from reports import sampling
from predict import save
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--target',required=True);p.add_argument('--pilot');p.add_argument('--output',required=True)
    a=p.parse_args();result=sampling(a.target,a.pilot);save(a.output,result);print(result['checks'])
