"""Generated prediction/validation/dependency analysis on the preserved accepted model."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'python'))
from perflow import PerFlow


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Submit through Slurm')
    jobs=args.root/'goal-results';model_path=jobs/'7344/model.json'
    flow=PerFlow('Preserved model and dependency analysis')
    model=flow.load_model(model_path)
    prediction=flow.predict(model,125)
    validation=flow.validate(prediction,jobs/'7345/P125/rep1')
    dependency=flow.dependency_analysis(jobs/'7342/P8/rep1',jobs/'7344/bin/lulesh2.0',model=model)
    result=flow.report(prediction=prediction,validation=validation,dependency=dependency,output=args.output)
    parts=json.loads(Path(result['results']).read_text())['outputs']['analysis']['parts']
    reference=json.loads((jobs/'7344/prediction-P125.json').read_text())
    if parts['prediction']!=reference:raise ValueError('Generated prediction differs from preserved frozen reference')
    # Existing accepted numerical error remains unchanged; this checks API equivalence.
    print('MODEL_API_EQUIVALENT='+json.dumps(result),flush=True)


if __name__=='__main__':main()
