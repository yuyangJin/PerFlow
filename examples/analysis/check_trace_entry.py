"""Check trace-only reports on archived inputs, with no new application runs."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Checks require Slurm')
repo=Path(__file__).resolve().parents[2]
subprocess.run([sys.executable,str(repo/'tests/test_trace_input.py')],check=True)
out=repo/'results/analysis/trace-entry-check'/os.environ['SLURM_JOB_ID'];out.mkdir(parents=True)
raw=repo/'results/analysis/lulesh/8130/P8/rep1/timer/samples'
collection=repo/'results/analysis/sweep3d/8137'
def snapshot(root):
    return {str(path.relative_to(root)):hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob('*') if path.is_file() and 'report' not in path.relative_to(root).parts}
before_raw=snapshot(raw);before_collection=snapshot(collection)
script=repo/'examples/analysis/analyze_trace.py'
for label,trace,extras in (
    ('raw-only',raw,['--app','lulesh']),
    ('raw-pmu',raw,['--app','lulesh','--counter-trace',str(repo/'results/analysis/lulesh/8130/P8/rep1/counter/samples'),
                   '--calibration',str(repo/'build/analysis-demo/hardware-calibration.json')]),
    ('archived',collection,['--calibration',str(repo/'build/analysis-demo/hardware-calibration.json')])):
    target=out/label
    subprocess.run([sys.executable,str(script),'--worker','--trace',str(trace),'--output',str(target),*extras],check=True)
    result=json.loads((target/'bottlenecks.json').read_text())
    audit=json.loads((target/'analysis-run.json').read_text())
    assert not audit['application_executed'] and not audit['collector_executed']
    if label=='raw-only':
        assert result['scales'][0]['metrics'] is None
        assert not result['capabilities']['hardware'] and not result['capabilities']['scalability']
    elif label=='raw-pmu':
        assert result['capabilities']['hardware'] and len(result['scales'][0]['metrics']['ranks'])==8
    else:
        assert result['input_kind']=='collection_trace' and len(result['scales'])==2
assert snapshot(raw)==before_raw
assert snapshot(collection)==before_collection
(out/'checks.json').write_text(json.dumps(dict(passed=True,raw_trace_unchanged=True,collection_trace_unchanged=True,
    application_runs=0,collector_runs=0,cases=['raw-only','raw-pmu','archived']),indent=2)+'\n')
print('TRACE_ENTRY_CHECKS_PASS',out,flush=True)
