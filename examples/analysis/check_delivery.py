"""Syntax and exported report identity checks on a Slurm compute node."""
import argparse
import json
import os
from pathlib import Path
import py_compile
import subprocess

if not os.environ.get('SLURM_JOB_ID'):
    raise RuntimeError('Delivery checks require Slurm')
here=Path(__file__).resolve().parent
repo=here.parents[1]
for path in sorted(here.glob('*.py')):
    py_compile.compile(str(path),doraise=True)
py_compile.compile(str(repo/'python/perflow/analysis/bottlenecks.py'),doraise=True)
subprocess.run(['bash','-n',str(here/'job.sbatch')],check=True)
parser=argparse.ArgumentParser();parser.add_argument('--report',type=Path,required=True)
parser.add_argument('--expected-app',required=True);parser.add_argument('--expected-job')
args=parser.parse_args()
report=json.loads((args.report/'bottlenecks.json').read_text())
script=(args.report/'viewer/bottlenecks-data.js').read_text()
embedded=json.loads(script.removeprefix('window.PERFLOW_BOTTLENECKS_DATA = ').strip().removesuffix(';'))
assert embedded==report
assert embedded['application']==args.expected_app
if args.expected_job:assert embedded['collection_job']==args.expected_job
assert any(e['path'].endswith('.maps') for e in embedded['evidence'])
if args.expected_app=='sweep3d':assert any(e['path'].endswith('/input') for e in embedded['evidence'])
print('DELIVERY_CHECKS_PASS',len(embedded['evidence']),flush=True)
