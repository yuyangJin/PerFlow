"""Single-node pilot: collect P=1,2,4 training data and extrapolate native elapsed time."""
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from demo_common import activate_backend, environment, hosts_file, mpi

root = Path(__file__).resolve().parents[2]
app = sys.argv[1]
job = os.environ['SLURM_JOB_ID']
out = root / 'results/modelling/scale-pilot' / job / app
out.mkdir(parents=True)
env = environment()
assets = Path(os.environ['PILOT_AMSS_ASSETS'])
runtime = root / 'build/adaptive-demo'
if app == 'amss':
    activate_backend('amss-single')
    from prepare_case import generate
    runtime_seconds = importlib.import_module('02_validate').native_runtime
elif app != 'mg':
    raise ValueError(app)

def save(name, data):
    (out / name).write_text(json.dumps(data, indent=2))

rows = []
for ranks in (1, 2, 4):
    _, hostfile = hosts_file(out, ranks, 1)
    for mode in ('baseline', 'trace'):
        work = out / f'p{ranks}' / mode
        work.mkdir(parents=True)
        cmd = mpi(ranks, hostfile, 1)
        for key in ('LD_LIBRARY_PATH', 'OMP_NUM_THREADS', 'UCX_MEM_EVENTS', 'UCX_MEM_MMAP_HOOK_MODE'):
            cmd.extend(['-x', key])
        if mode == 'trace':
            samples = work / 'samples'
            samples.mkdir()
            if app == 'amss':
                cmd.extend(['-x', 'LD_PRELOAD='+str(assets/'trace.so'), '-x', 'PERFLOW_OUTPUT_DIR='+str(samples)])
            else:
                cmd.extend(['-x','PERFLOW_TIMER_ADAPTIVE=0','-x','PERFLOW_SAMPLING_FREQ=1000',
                    str(runtime/'bin/perflow-record'),'--library',str(runtime/'lib/libperflow_mpi_adaptive_sampler.so'),
                    '--output',str(samples),'--'])
        if app == 'amss':
            generate(work, 32, 24)
            cmd.extend([str(assets/'application'), 'case.input'])
        else:
            (work/'mg.input').write_text('8\n256 256 256\n24\n0 0 0 0 0 0 0 0\n')
            cmd.append(os.environ['PILOT_MG_BINARY'])
        (work/'command.json').write_text(json.dumps(cmd))
        with (work/'run.log').open('w') as log:
            subprocess.run(cmd,cwd=work,env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=900)
        contents = (work/'run.log').read_text(errors='replace')
        if app == 'mg':
            if not re.search(r'Iterations\s*=\s*24\b',contents):
                raise ValueError('Unexpected MG iteration count')
            seconds = float(re.search(r'Time in seconds\s*=\s*([\d.]+)',contents)[1])
        else:
            seconds = runtime_seconds(app, contents, 24)
        if mode == 'trace':
            for rank in range(ranks):
                if app == 'amss':
                    row=json.loads((samples/f'rank_{rank}.json').read_text())
                    if row['rank']!=rank or not row['events']:
                        raise ValueError('Incomplete AMSS trace')
                elif (samples/f'perflow_mpi_rank_{rank}.pflw').stat().st_size <= 0:
                    raise ValueError('Empty MG trace')
        rows.append(dict(ranks=ranks,mode=mode,steps=24,seconds=seconds))
        save('training.json',rows)
        print(app,ranks,mode,seconds,flush=True)

# Least squares for T24(P) = serial + parallel / P; constrain costs to be nonnegative.
base = [r for r in rows if r['mode']=='baseline']
x = [1/r['ranks'] for r in base]
y = [r['seconds'] for r in base]
xm, ym = sum(x)/len(x),sum(y)/len(y)
parallel = max(0,sum((a-xm)*(b-ym) for a,b in zip(x,y))/sum((a-xm)**2 for a in x))
serial = ym-parallel*xm
if serial < 0:
    serial=0
    parallel=sum(a*b for a,b in zip(x,y))/sum(a*a for a in x)
prediction=(serial+parallel/8)*36/24
save('prediction.json',dict(app=app,training=base,serial_s=serial,parallel_s=parallel,
    processes=8,steps=36,predicted_seconds=prediction,method='nonnegative Amdahl fit, linear step scaling'))
print('PREDICTED',app,prediction,flush=True)
