"""Run one independent training batch or one warmup plus five holdout baselines."""
import argparse
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import shutil
import statistics as st
import subprocess
import sys
from demo_common import HERE,ROOT,activate_backend,environment,hosts_file,mpi
from predict_rounds import read,digest

ARCHIVE=ROOT/'results/modelling/rounds-100-150'
PLATFORM=ROOT/'results/modelling/amss-single/model-8490/inputs/collection/mpi-costs.json'

def write(path,data):
    path.write_text(json.dumps(data,indent=2))

def train(root,app,batch):
    jobs={}
    for line in (root/'training-jobs.txt').read_text().splitlines():
        b,a,p,j=line.split()
        if int(b)==batch and app==a:
            jobs[int(p)]=j
    scales=[27,64,125] if app=='lulesh' else [1,2,4]
    if set(jobs)!=set(scales):raise ValueError('Incomplete training batch')
    directory=root/f'batch-{batch}'/app
    training=directory/'training'
    training.mkdir(parents=True,exist_ok=True)
    entries=[];mg_inputs=[]
    for p in scales:
        if app=='mg':
            mg_inputs.append(ARCHIVE/'work-training/mg'/f'p{p}'/jobs[p])
        else:
            sub=Path(app)/f'p{p}'/jobs[p]
            src=ARCHIVE/'training'/sub
            # Preserve each input batch as its own tree; reuse shared filesystem inodes.
            dest=training/sub
            if not dest.exists():
                shutil.copytree(src,dest,symlinks=True,copy_function=os.link)
            rows=read(dest/'summary.json')
            if [r['mode'] for r in rows]!=['baseline','trace'] or any(
                (r['role'],r['app'],r['processes'],r['steps'])!=('training',app,p,100) for r in rows):
                raise ValueError('Incompatible training data')
            entries.append(dict(directory=str(sub),job=jobs[p],summary=rows,sha256=digest(dest/'summary.json')))
    write(training/'manifest.json',entries)
    out=directory/'model'
    if app=='lulesh':
        from lulesh_work_rounds import run
        run(directory,out)
    else:
        cmd=[sys.executable,str(HERE/'predict_work_rounds.py'),'--app',app,'--training',str(training),'--platform',str(PLATFORM),'--out',str(out)]
        if mg_inputs:cmd+=['--mg-work',*map(str,mg_inputs)]
        subprocess.run(cmd,check=True)
    print('FROZEN',app,batch,read(out/'prediction.json')[app]['program_s'],flush=True)

def native(root,app):
    out=root/'baselines'/app
    out.mkdir(parents=True)
    _,hostfile=hosts_file(out,8,1)
    times=[]
    for rep in range(6):
        if app=='mg':
            work=out/f'rep{rep}'
            work.mkdir()
            (work/'mg.input').write_text('8\n256 256 256\n150\n0 0 0 0 0 0 0 0\n')
            command=mpi(8,hostfile,1)
            for key in ('LD_LIBRARY_PATH','OMP_NUM_THREADS','UCX_MEM_EVENTS','UCX_MEM_MMAP_HOOK_MODE'):
                command+=['-x',key]
            command.append(str(ROOT/'results/adaptive/npb/build-8457/NPB3.4/NPB3.4-MPI/bin/mg.C.x'))
            with (work/'run.log').open('w') as log:
                subprocess.run(command,cwd=work,env=environment(),stdout=log,stderr=subprocess.STDOUT,check=True,timeout=600)
            text=(work/'run.log').read_text()
            if not re.search(r'Iterations\s*=\s*150\b',text) or not re.search(r'Total processes\s*=\s*8\b',text):
                raise ValueError('Invalid target configuration')
            t=float(re.search(r'Time in seconds\s*=\s*([\d.]+)',text)[1])
        else:
            case=app+'-single'
            activate_backend(case)
            config=dict(application=app,nodes=1,processes=8,target_steps=150,size=30 if app=='lulesh' else 32)
            inputs=ROOT/'results/modelling'/case/('model-8489' if app=='lulesh' else 'model-8490')/'inputs'
            record,_=importlib.import_module('02_validate').run_target(case,config,inputs,out,hostfile,rep,'baseline')
            t=record['application_s']
        if rep:times.append(t)
        else:warmup=t
        print('WARMUP' if rep==0 else 'BASELINE',app,rep,t,flush=True)
    write(out/'summary.json',dict(steps=150,processes=8,warmup=warmup,measured=times))

def report(root):
    summary={}
    for app in ('lulesh','amss','mg'):
        predictions=[]
        for batch in (1,2,3):
            model=root/f'batch-{batch}'/app/'model'
            if digest(model/'prediction.json')!=read(model/'freeze.json')['prediction_sha256']:raise ValueError('Frozen prediction changed')
            predictions.append(read(model/'prediction.json')[app]['program_s'])
        measured=read(root/'baselines'/app/'summary.json')['measured']
        if len(measured)!=5 or min(measured)<=0:raise ValueError('Incomplete baselines')
        worst=max(abs(p/m-1)*100 for p in predictions for m in measured)
        median_error=abs(st.median(predictions)/st.median(measured)-1)*100
        summary[app]=dict(predictions=predictions,measured=measured,median_error_pct=median_error,worst_pct=worst,
            prediction_cv_pct=st.stdev(predictions)/st.mean(predictions)*100,
            measured_cv_pct=st.stdev(measured)/st.mean(measured)*100,
            margin_pp=10-worst,all_below_10=worst<10,internal_goal=median_error<=5 and worst<=8)
    write(root/'variability.json',summary)
    print(json.dumps(summary,indent=2))

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('stage',choices=['train','native','report'])
    parser.add_argument('root',type=Path)
    parser.add_argument('app',choices=['amss','mg','lulesh'],nargs='?')
    parser.add_argument('batch',type=int,nargs='?')
    args=parser.parse_args()
    root=args.root.resolve()
    if args.stage=='report':report(root)
    elif args.stage=='train':train(root,args.app,args.batch)
    else:native(root,args.app)
