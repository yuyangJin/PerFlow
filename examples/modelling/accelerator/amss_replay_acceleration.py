"""Parallel recipe preparation with independent serial MPI executions."""
from concurrent.futures import ProcessPoolExecutor
import datetime
import gzip
import json
import multiprocessing
import os
from pathlib import Path
import pickle
import random
import statistics as st
import subprocess
import time
from demo_common import save,sha

_MODEL=None
_ORDERS=None


def write_recipe(arguments):
    draw,rank,directory=arguments
    model=_MODEL;identity=0;work=0;lines=[]
    for label,selected in _ORDERS[draw]:
        active={}
        for index,event in enumerate(model['templates'][label][rank]):
            work+=event['instructions']
            compute=event['instructions']*model['unit_cost_profiles'][label][selected][rank][index]
            request=event['request']
            if request:
                identity+=1;active[request]=identity;request=identity
            completed=[active.pop(old) for old in event['completed']]
            lines.append(' '.join(map(str,[event['function'],format(compute,'.17g'),event['bytes'],event['peer'],
                event['tag'],event['root'],request,len(completed)]+completed)))
        if active:raise ValueError('Request crosses a phase boundary')
    path=Path(directory)/f'rank_{rank}.txt'
    path.write_text(str(len(lines))+'\n'+'\n'.join(lines)+'\n')
    return draw,rank,str(path),sha(path),work


def prepare_recipes(model,out,workers,draws=3):
    global _MODEL,_ORDERS
    previous_model,previous_orders=_MODEL,_ORDERS
    _MODEL=model;_ORDERS=[];p=model['case']['processes'];steps=model['case']['target']
    for draw in range(draws):
        generator=random.Random(20261215+draw)
        order=[]
        for label in ['prefix']+['step']*(steps-1)+['tail']:
            order.append((label,generator.randrange(len(model['unit_cost_profiles'][label]))))
        _ORDERS.append(order);(out/f'recipe{draw}').mkdir()
    try:
        arguments=[(draw,rank,str(out/f'recipe{draw}')) for draw in range(draws) for rank in range(p)]
        with ProcessPoolExecutor(max_workers=workers,mp_context=multiprocessing.get_context('fork')) as pool:
            records=list(pool.map(write_recipe,arguments,chunksize=4))
    finally:_MODEL,_ORDERS=previous_model,previous_orders
    instructions=[];manifest=[]
    for draw in range(draws):
        selected=records[draw*p:(draw+1)*p]
        if [(d,r) for d,r,*_ in selected]!=[(draw,r) for r in range(p)]:raise ValueError('Recipe rank coverage incomplete')
        quantities=[record[4] for record in selected]
        if instructions and quantities!=instructions:raise ValueError('Instruction work varies between cost draws')
        instructions=quantities
        manifest.extend(dict(path=path,sha256=digest) for _,_,path,digest,_ in selected)
    return instructions,manifest


def predict_online(replay,source,out,workers,stats,draws=3):
    started=time.monotonic();source=Path(source);out=Path(out)
    work_freeze=source.parent/'work-freeze.json'
    if work_freeze.exists():
        record=replay.read(work_freeze);entry=next(v for v in record['models'] if Path(v['model'])==source)
        if sha(source)!=entry['model_sha256'] or sha(Path(entry['algorithm']))!=entry['algorithm_sha256']:
            raise ValueError('Changed frozen work model or algorithm')
    with gzip.open(source,'rb') as stream:model=pickle.load(stream)
    source_transport=model['transport'];model['transport']=os.environ.get('TIME_REPLAY_TRANSPORT',source_transport)
    app=model['application'];p=model['case']['processes'];steps=model['case']['target']
    os.environ['TIME_AMSS_TRANSPORT']=model['transport']
    check_begin=time.monotonic()
    for item in model['inputs']:
        if sha(Path(item['path']))!=item['sha256']:raise ValueError('Changed source training input')
    phases=dict(input_check_s=time.monotonic()-check_begin)
    begin=time.monotonic();instructions,manifest=prepare_recipes(model,out,workers,draws)
    phases['recipe_preparation_s']=time.monotonic()-begin
    solutions=[];measurements=[]
    for draw in range(draws):
        recipe=out/f'recipe{draw}';measure=out/f'measurement{draw}'
        local=Path('/tmp')/f'perflow-emulator-{os.environ["SLURM_JOB_ID"]}-{draw}'
        begin=time.monotonic();replay.stage(out/'scripts','init',local,measure)
        timing=dict(stage_init_s=time.monotonic()-begin)
        env=os.environ.copy();env.update(UCX_MEM_EVENTS='n',UCX_MEM_MMAP_HOOK_MODE='none')
        command=replay.app_launch(p,out/'hostfile',app)+[str(out/'time-replay'),str(recipe),str(local)]
        begin=time.monotonic()
        with (out/f'replay{draw}.log').open('w') as log,(out/f'replay{draw}.err').open('w') as err:
            subprocess.run(command,env=env,stdout=log,stderr=err,check=True,timeout=180)
        timing['mpi_launch_s']=time.monotonic()-begin
        begin=time.monotonic();replay.stage(out/'scripts','archive',local,measure)
        timing['archive_s']=time.monotonic()-begin
        begin=time.monotonic();rows=[replay.read(measure/f'rank_{r}.json') for r in range(p)]
        timing['read_s']=time.monotonic()-begin
        if [(r['host'],r['cpu']) for r in rows]!=[tuple(v) for v in model['placement']]:raise ValueError('MPI emulator placement differs from model')
        if [r['rank'] for r in rows]!=list(range(p)) or any(r['affinity_count']!=1 for r in rows):raise ValueError('MPI rank coverage/binding invalid')
        result=dict(compute=st.fmean(r['compute_s'] for r in rows),mpi=st.fmean(r['mpi_s'] for r in rows),program=max(r['region_s'] for r in rows),
            rank_compute=[r['compute_s'] for r in rows],rank_mpi=[r['mpi_s'] for r in rows],rank_ends=[r['region_s'] for r in rows])
        solutions.append(result);measurements.append(dict(draw=draw,**timing,reported_program_s=result['program']))
        print('MPI_EMULATION',draw,result['compute'],result['mpi'],result['program'],flush=True)
    directory=out/'model';directory.mkdir()
    prediction=dict(application=app,processes=p,steps=steps,
        metrics={k:st.fmean(d[k] for d in solutions) for k in ('compute','mpi','program')},instructions_mean=st.fmean(instructions),draws=solutions,
        transport=model['transport'],source_work_model_transport=source_transport,axis=model['scope'],waiting_times_fitted=False,
        endpoint_warmup=os.environ.get('TIME_MPI_WARMUP')=='1',
        method='Online synthetic MPI execution driven by estimated instructions and short-run unit costs; no target numerical application timings')
    target=directory/(app+'-prediction.json');replay.save(target,prediction)
    additional=[dict(path=str(source),sha256=sha(source))]+manifest
    if work_freeze.exists():additional.append(dict(path=str(work_freeze),sha256=sha(work_freeze)))
    for draw in range(draws):
        for rank in range(p):
            path=out/f'measurement{draw}'/f'rank_{rank}.json';additional.append(dict(path=str(path),sha256=sha(path)))
    entry=dict(application=app,model=str(source),model_sha256=sha(source),prediction=str(target),prediction_sha256=sha(target),
        algorithm=str(Path(__file__).resolve()),algorithm_sha256=sha(Path(__file__)),inputs=model['inputs']+additional)
    replay.save(directory/'freeze.json',dict(frozen_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),models=[entry],target_data_read=False,
        method=prediction['method'],source_model=str(source),emulator_source=dict(path=str(out/'scripts/time_replay.cpp'),sha256=sha(out/'scripts/time_replay.cpp'))))
    stats['amss_online']=dict(phases,draws=measurements,recipe_workers=workers,mpi_invocations=draws,
        independent_mpi_processes=True,total_s=time.monotonic()-started)
    save(out/'timing.json',stats['amss_online'])
    return prediction
