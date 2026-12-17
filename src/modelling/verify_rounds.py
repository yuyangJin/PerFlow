"""Verify a frozen 8-process/150-round prediction against native baseline runs."""
import argparse
from pathlib import Path
import json
from predict_rounds import digest, read

parser=argparse.ArgumentParser()
parser.add_argument('model',type=Path)
parser.add_argument('holdout',type=Path)
args=parser.parse_args()
pred=args.model/'prediction.json'
if digest(pred)!=read(args.model/'freeze.json')['prediction_sha256']:
    raise ValueError('Frozen prediction hash mismatch')
forecasts=read(pred)
result={}
for entry in read(args.holdout/'manifest.json'):
    summary=args.holdout/entry['directory']/'summary.json'
    if digest(summary)!=entry['sha256']:
        raise ValueError('Holdout summary hash mismatch')
    baseline,trace=read(summary)
    app=baseline['app']
    forecast=forecasts[app]
    if (baseline['role'],baseline['mode'],baseline['steps'],baseline['processes'])!=('holdout','baseline',150,8):
        raise ValueError('Unexpected verification configuration')
    predicted=forecast['seconds']
    measured=baseline['seconds']
    error=100*abs(predicted/measured-1)
    result[app]=dict(predicted_s=predicted,measured_s=measured,error_pct=error,passed=error<10,holdout_job=entry['job'])
if set(result)!=set(forecasts):
    raise ValueError('Incomplete validation set')
output=args.model/'validation.json'
output.write_text(json.dumps(result,indent=2))
print(output.read_text())
