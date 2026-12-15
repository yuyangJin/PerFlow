"""Indicator 2: validate an immutable prospective AMSS prediction."""
import argparse
from reports import frozen, validate
from predict import save
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--target',required=True);p.add_argument('--model',required=True);p.add_argument('--output',required=True)
    a=p.parse_args();_,prediction,_=frozen(a.model);result=validate(prediction,a.target,a.model);save(a.output,result);print(result['metrics'])
