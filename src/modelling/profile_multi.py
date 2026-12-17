"""Measure original multi-node model construction using existing raw data."""
import argparse
from collections import defaultdict
from contextlib import ExitStack
import gzip
import json
import os
from pathlib import Path
import pickle
import time
from unittest.mock import patch
from demo_common import activate_backend,read,save
from accelerator.prediction_acceleration import pause_cyclic_gc


def main():
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Profile through Slurm')
    parser=argparse.ArgumentParser();parser.add_argument('--model',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    frozen=read(args.model/'freeze.json');case=frozen['case'];configuration=frozen['configuration']
    activate_backend(case)
    import time_model as backend
    backend.CASES[configuration['application']].update(train=configuration['training_steps'],target=configuration['target_steps'])
    inputs=args.model/'inputs'
    if (inputs/'platform/incast-calibration.json').exists():os.environ['TIME_INCAST_FILE']=str(inputs/'platform/incast-calibration.json')
    totals=defaultdict(float);counts=defaultdict(int)
    def timed(label,function):
        def invoke(*a,**kw):
            begin=time.monotonic()
            try:return function(*a,**kw)
            finally:totals[label]+=time.monotonic()-begin;counts[label]+=1
        return invoke
    started=time.monotonic()
    with pause_cyclic_gc(),ExitStack() as stack:
        for name in ('read','digest','split'):
            stack.enter_context(patch.object(backend,name,timed(name,getattr(backend,name))))
        stack.enter_context(patch.object(backend.st,'median',timed('median',backend.st.median)))
        model=backend.train(inputs/'collection',configuration['application'])
        totals['train_total']=time.monotonic()-started
        begin=time.monotonic()
        with gzip.open(args.output/'model.pkl.gz','wb') as stream:pickle.dump(model,stream,protocol=4)
        totals['save_gzip9']=time.monotonic()-begin
    save(args.output/'profile.json',dict(case=case,totals=dict(totals),counts=dict(counts),total_s=time.monotonic()-started))
    print('MULTI_PROFILE',json.dumps(read(args.output/'profile.json')),flush=True)


if __name__=='__main__':main()
