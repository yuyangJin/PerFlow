"""Collect a single 100-round training scale or its separate 150-round holdout."""
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from demo_common import ROOT, activate_backend, environment, hosts_file, mpi

app, scale = sys.argv[1:3]
warmups = int(sys.argv[3]) if len(sys.argv)>3 else 0
p = int(scale)
target = 8
steps = 150 if p == target else 100
role = 'holdout' if p == target else 'training'
out = ROOT/'results/modelling/rounds-100-150'/role/app/f'p{p}'/os.environ['SLURM_JOB_ID']
out.mkdir(parents=True)
_, hostfile = hosts_file(out,p,1)
case = app+'-single'
validate = importlib.import_module('02_validate')
rows = []
for index,mode in enumerate(['baseline']+['trace']*(warmups+1)):
    warm=0 < index <= warmups
    target_dir=out/f'warmup-{index}' if warm else out
    if warm:target_dir.mkdir()
    if app != 'mg':
        activate_backend(case)
        config = dict(application=app, target_steps=steps, processes=p, nodes=1, size=30 if app=='lulesh' else 32)
        model = 'model-8489' if app=='lulesh' else 'model-8490'
        inputs = ROOT/'results/modelling'/case/model/'inputs'
        if app=='amss':
            local_inputs=out/'inputs'
            assets=local_inputs/'assets'
            assets.mkdir(parents=True,exist_ok=True)
            if mode=='baseline':
                (assets/'application').symlink_to(inputs/'assets/application')
                subprocess.run(['mpicxx','-O2','-shared','-fPIC','-std=c++11',str(Path(__file__).parent/'backends/amss-single/partition_probe.cpp'),'-o',str(assets/'trace.so')],check=True)
            inputs=local_inputs
        record,_ = validate.run_target(case,config,inputs,target_dir,hostfile,index+1 if warm else 1,mode)
        seconds=record['application_s']
    else:
        path = out/mode
        path.mkdir()
        (path/'mg.input').write_text(f'8\n256 256 256\n{steps}\n0 0 0 0 0 0 0 0\n')
        cmd=mpi(p,hostfile,1)
        for key in ('LD_LIBRARY_PATH','OMP_NUM_THREADS','UCX_MEM_EVENTS','UCX_MEM_MMAP_HOOK_MODE'):
            cmd+=['-x',key]
        if mode=='trace':
            runtime=ROOT/'build/adaptive-demo'
            (path/'timer.flag').touch()
            cmd+=['-x','PERFLOW_TIMER_ADAPTIVE=0','-x','PERFLOW_TIMER_TIMELINE=1','-x','PERFLOW_SAMPLING_FREQ=1000',str(runtime/'bin/perflow-record'),'--library',str(runtime/'lib/libperflow_mpi_adaptive_sampler.so'),'--output',str(path/'samples'),'--']
        cmd.append(os.environ['PILOT_MG_BINARY'])
        (path/'command.json').write_text(json.dumps(cmd))
        with (path/'run.log').open('w') as log:
            subprocess.run(cmd,cwd=path,env=environment(),stdout=log,stderr=subprocess.STDOUT,check=True,timeout=900)
        contents=(path/'run.log').read_text()
        for key,value in [('Iterations',steps),('Total processes',p)]:
            if not re.search(rf'{key}\s*=\s*{value}\b',contents):
                raise ValueError('Unexpected '+key)
        if mode=='trace':
            for rank in range(p):
                if (path/'samples'/f'perflow_mpi_rank_{rank}.pflw').stat().st_size<=0:
                    raise ValueError('Empty trace')
        seconds=float(re.search(r'Time in seconds\s*=\s*([\d.]+)',contents)[1])
    if warm:
        print(f'WARMUP_COMPLETE {index}/{warmups} seconds={seconds}',flush=True)
        continue
    rows.append(dict(app=app,role=role,processes=p,steps=steps,mode=mode,seconds=seconds))
    (out/'summary.json').write_text(json.dumps(rows,indent=2))
    print(rows[-1],flush=True)
