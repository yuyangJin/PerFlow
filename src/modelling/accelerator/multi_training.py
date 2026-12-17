"""Compute unchanged multi-node training quantities independently per rank."""
import collections
from concurrent.futures import ProcessPoolExecutor
import copy
import multiprocessing
import os
from pathlib import Path
import pickle
import statistics as st
from time_model import split,digest
from collect import read
from .multi_acceleration import signature


def prepare_rank(arguments):
    paths,steps,app=arguments
    prefix=[];tail=[];bank=[];records=[];apis=[];sources=[]
    for path,count in zip(paths,steps):
        path=Path(path);prepared=path.with_suffix('.raw.pickle')
        if prepared.exists():
            with prepared.open('rb') as stream:row=pickle.load(stream)
        else:row=read(path)
        if not row['valid'] or not row['counter_valid'] or row['affinity_count']!=1:raise ValueError('Invalid training rank')
        first,blocks,last=split(row,app,count)
        prefix.append(first);bank.extend(blocks);tail.append(last)
        records.append(dict(instructions=sum(e['instructions'] for e in row['events']),compute=row['compute_s'],mpi=row['mpi_s'],region=row['region_s'],layout=(row['host'],row['cpu'])))
        local=collections.defaultdict(list)
        for event in row['events']:
            if event['function'] in ('Isend','Irecv'):local[event['function'],event['bytes']].append(event['wall_s'])
        apis.append(dict(local));sources.append(dict(path=str(path),sha256=digest(path)))
    templates={};rates={}
    for label,profiles in [('prefix',prefix),('step',bank),('tail',tail)]:
        template=copy.deepcopy(profiles[0]);expected=[signature(e) for e in template]
        if any([signature(e) for e in sample]!=expected for sample in profiles):raise ValueError('Event topology changed')
        for index,event in enumerate(template):
            event['instructions']=st.median(sample[index]['instructions'] for sample in profiles)
            for key in ('compute_s','wall_s'):event.pop(key,None)
        templates[label]=template
        rates[label]=[[e['compute_s']/e['instructions'] if e['instructions'] else 0.0 for e in sample] for sample in profiles]
    return dict(templates=templates,rates=rates,records=records,apis=apis,sources=sources)


def train(collection,case,workers,app='lulesh'):
    collection=Path(collection);p=case['processes'];runs=[];steps=[];metadata=[]
    for count in case['train']:
        for repetition in (1,2,3):
            directory=collection/app/f'I{count}'/f'rep{repetition}'/'trace'
            record=read(directory/'run.json')
            if abs(record['overhead_pct'])>5:raise ValueError(f'{app} I{count} rep{repetition}: trace pair exceeds 5%: {record["overhead_pct"]}')
            runs.append(directory);steps.append(count);metadata.append((count,repetition,record))
    arguments=[([directory/'measurement'/f'rank_{rank}.json' for directory in runs],steps,app) for rank in range(p)]
    with ProcessPoolExecutor(max_workers=min(workers,p),mp_context=multiprocessing.get_context('fork')) as pool:
        results=list(pool.map(prepare_rank,arguments,chunksize=2))
    templates={label:[row['templates'][label] for row in results] for label in ('prefix','step','tail')}
    rates={}
    for label in ('prefix','step','tail'):
        count=len(results[0]['rates'][label])
        if any(len(row['rates'][label])!=count for row in results):raise ValueError('Training rank profile count differs')
        rates[label]=[[row['rates'][label][index] for row in results] for index in range(count)]
    apis=collections.defaultdict(list);manifest=[];audit=[];placement=None;bank=0;transport=None
    for index,(count,repetition,record) in enumerate(metadata):
        if app=='amss':
            selected=record.get('transport','default')
            if transport is not None and selected!=transport:raise ValueError('Mixed MPI transports')
            transport=selected
        layout=[row['records'][index]['layout'] for row in results]
        if placement is not None and placement!=layout:raise ValueError('Training placement changed')
        placement=layout
        for row in results:
            manifest.append(row['sources'][index])
            for key,values in row['apis'][index].items():apis[key].extend(values)
        audit.append(dict(steps=count,repetition=repetition,
            instructions_mean=st.fmean(row['records'][index]['instructions'] for row in results),
            compute_mean_s=st.fmean(row['records'][index]['compute'] for row in results),
            mpi_mean_s=st.fmean(row['records'][index]['mpi'] for row in results),
            program_s=max(row['records'][index]['region'] for row in results),overhead_pct=record['overhead_pct']))
        bank+=count-1;print('WORK_TRAIN',app,count,repetition,bank,flush=True)
    calibration=collection/app/'calibration.json';manifest.append(dict(path=str(calibration),sha256=digest(calibration)))
    extra={}
    if app=='amss':
        incast=None
        if os.environ.get('TIME_INCAST_FILE'):
            path=Path(os.environ['TIME_INCAST_FILE']);incast=read(path)
            if incast['transport']!=transport or incast['processes']!=p:raise ValueError('Incast calibration placement/transport mismatch')
            manifest.append(dict(path=str(path),sha256=digest(path)))
        extra=dict(transport=transport,incast=incast)
    return dict(schema=1,application=app,case=case,placement=placement,templates=templates,
        unit_cost_profiles=rates,local_api=[dict(function=f,bytes=n,seconds=sorted(v)[len(v)//10]) for (f,n),v in sorted(apis.items())],
        calibration=read(calibration),inputs=manifest,training_audit=audit,
        scope='Four fixed nodes and target rank geometry; iterations only; source-specific verified MPI phase pattern',
        waiting_times_fitted=False,target_data_used=False,**extra)
