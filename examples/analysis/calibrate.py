"""Positive/negative controls for hardware pressure and rank imbalance."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from collect import mpi_command,save

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[1]
sys.path.insert(0,str(REPO/'python'))
from perflow.analysis.bottlenecks import counters,diagnose

def main():
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Hardware calibration requires Slurm')
    manifest=json.loads((REPO/'build/analysis-demo/build-manifest.json').read_text())
    binary=REPO/'build/analysis-demo/bin/controls'
    root=REPO/'results/analysis/calibration'/os.environ['SLURM_JOB_ID']
    root.mkdir(parents=True)
    measurements={};runs={}
    for mode in ('compute','memory','imbalance'):
        for kind in ('baseline','counter'):
            out=root/mode/kind;out.mkdir(parents=True)
            command=mpi_command(8)
            if kind=='counter':
                command+=['-x','LD_PRELOAD='+manifest['probe'],'-x','PERFLOW_OUTPUT_DIR='+str(out)]
            command+=[str(binary),mode]
            start=time.perf_counter()
            with (out/'run.log').open('w') as log:
                subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=240)
            runs[mode+'_'+kind]=dict(launch_s=time.perf_counter()-start,argv=command)
            if kind=='counter':
                rows=[json.loads(p.read_text()) for p in out.glob('rank_*.json')]
                measurements[mode]=counters(rows)
    calibration=dict(schema=1,job_id=os.environ['SLURM_JOB_ID'],directory=str(root),
                     compute={k:measurements['compute'][k] for k in ('ipc','cache_mpki')},
                     memory={k:measurements['memory'][k] for k in ('ipc','cache_mpki')},runs=runs)
    checks=dict(memory_positive=next(d for d in diagnose(measurements['memory'],calibration) if d['kind']=='memory')['status']=='candidate',
                compute_negative=next(d for d in diagnose(measurements['compute'],calibration) if d['kind']=='memory')['status']=='not_detected',
                imbalance_positive=measurements['imbalance']['compute_cv']>.1,
                balanced_negative=measurements['compute']['compute_cv']<.1)
    save(root/'measurements.json',measurements)
    save(root/'calibration.json',dict(calibration,checks=checks,passed=all(checks.values())))
    if not all(checks.values()):
        raise ValueError('Calibration controls failed: '+json.dumps(checks))
    save(REPO/'build/analysis-demo/hardware-calibration.json',dict(calibration,checks=checks,passed=True))
    print('HARDWARE_CONTROLS_PASS',json.dumps(checks),flush=True)

if __name__=='__main__':main()
