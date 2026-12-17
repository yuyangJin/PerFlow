"""Compare complete offline C++ scheduling against the original Python path."""
import argparse
import gzip
import os
from pathlib import Path
import pickle
import time
from demo_common import activate_backend,read,save
from accelerator.prediction_acceleration import pause_cyclic_gc,predict_lulesh


def main():
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Run through Slurm')
    parser=argparse.ArgumentParser();parser.add_argument('--model',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    activate_backend('amss-multi',args.model)
    import time_model as backend
    with pause_cyclic_gc():
        with gzip.open(args.model/'model.pkl.gz','rb') as stream:model=pickle.load(stream)
        started=time.monotonic();stats={}
        prediction=predict_lulesh(backend,model,model['case']['target'],draws=3,workers=3,stats=stats)
        expected=read(args.model/'prediction.json')
        expected.pop('method',None)
        save(args.output.with_suffix('.prediction.json'),prediction)
        if prediction!=expected:raise ValueError('Full offline prediction differs from Python reference')
        save(args.output,dict(passed=True,full_three_draw_prediction_exact=True,python_reference_s=time.monotonic()-started,stats=stats))
        print('AMSS_OFFLINE_EQUIVALENCE',__import__('json').dumps(read(args.output)),flush=True)


if __name__=='__main__':main()
