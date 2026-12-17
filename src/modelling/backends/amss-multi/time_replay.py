"""Communication service prediction by independent work-driven MPI emulation.

Reads only the frozen short-run work model. Executes synthetic compute delays
and estimated MPI calls at the target placement; never numerical application
target timings. This is an online MPI emulator, not a pure offline predictor.
"""
import argparse,copy,datetime,gzip,os,pathlib,pickle,random,statistics as st,subprocess
from collect import read,save,stage
from time_collect import app_launch
from time_model import digest

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--source-model',required=True);parser.add_argument('--output',required=True);args=parser.parse_args();root=pathlib.Path(args.root);out=pathlib.Path(args.output)
    source=pathlib.Path(args.source_model)
    work_freeze=source.parent/'work-freeze.json'
    if work_freeze.exists():
        record=read(work_freeze);entry=next(v for v in record['models'] if pathlib.Path(v['model'])==source)
        if digest(source)!=entry['model_sha256'] or digest(entry['algorithm'])!=entry['algorithm_sha256']:raise ValueError('Changed frozen work model or algorithm')
    with gzip.open(source,'rb') as stream:model=pickle.load(stream)
    source_transport=model['transport'];model['transport']=os.environ.get('TIME_REPLAY_TRANSPORT',source_transport)
    app=model['application'];p=model['case']['processes'];steps=model['case']['target'];os.environ['TIME_AMSS_TRANSPORT']=model['transport'];manifest=[]
    for item in model['inputs']:
        if digest(item['path'])!=item['sha256']:raise ValueError('Changed source training input')
    draws=[];instructions=None
    for draw in range(3):
        recipe=out/f'recipe{draw}';recipe.mkdir();measure=out/f'measurement{draw}';local=pathlib.Path('/tmp')/f'perflow-emulator-{os.environ["SLURM_JOB_ID"]}-{draw}'
        stage(out/'scripts','init',local,measure)
        generator=random.Random(20261215+draw);choices={label:[] for label in ('prefix','step','tail')};ordered=[]
        for label in ['prefix']+['step']*(steps-1)+['tail']:
            selected=generator.randrange(len(model['unit_cost_profiles'][label]));ordered.append((label,selected))
        quantities=[]
        for rank in range(p):
            events=[];identity=0;work=0
            for label,selected in ordered:
                active={}
                for index,original in enumerate(model['templates'][label][rank]):
                    e=copy.deepcopy(original);work+=e['instructions'];e['compute']=e['instructions']*model['unit_cost_profiles'][label][selected][rank][index]
                    if e['request']:identity+=1;active[e['request']]=identity;e['request']=identity
                    e['completed']=[active.pop(old) for old in e['completed']];events.append(e)
                if active:raise ValueError('Request crosses a phase boundary')
            lines=[str(len(events))]
            for e in events:lines.append(' '.join(map(str,[e['function'],format(e['compute'],'.17g'),e['bytes'],e['peer'],e['tag'],e['root'],e['request'],len(e['completed'])]+e['completed'])))
            path=recipe/f'rank_{rank}.txt';path.write_text('\n'.join(lines)+'\n');manifest.append(dict(path=str(path),sha256=digest(path)));quantities.append(work)
        if instructions is not None and instructions!=quantities:raise ValueError('Instruction work varies between cost draws')
        instructions=quantities;env=os.environ.copy();env.update(UCX_MEM_EVENTS='n',UCX_MEM_MMAP_HOOK_MODE='none')
        command=app_launch(p,out/'hostfile',app)+[str(out/'time-replay'),str(recipe),str(local)]
        with (out/f'replay{draw}.log').open('w') as log,(out/f'replay{draw}.err').open('w') as err:
            subprocess.run(command,env=env,stdout=log,stderr=err,check=True,timeout=180)
        stage(out/'scripts','archive',local,measure);rows=[read(measure/f'rank_{r}.json') for r in range(p)]
        if [(r['host'],r['cpu']) for r in rows]!=[tuple(v) for v in model['placement']]:raise ValueError('MPI emulator placement differs from model')
        draws.append(dict(compute=st.fmean(r['compute_s'] for r in rows),mpi=st.fmean(r['mpi_s'] for r in rows),program=max(r['region_s'] for r in rows),
            rank_compute=[r['compute_s'] for r in rows],rank_mpi=[r['mpi_s'] for r in rows],rank_ends=[r['region_s'] for r in rows]))
        print('MPI_EMULATION',draw,draws[-1]['compute'],draws[-1]['mpi'],draws[-1]['program'],flush=True)
    directory=out/'model';directory.mkdir()
    prediction=dict(application=app,processes=p,steps=steps,metrics={k:st.fmean(d[k] for d in draws) for k in ('compute','mpi','program')},instructions_mean=st.fmean(instructions),draws=draws,
        transport=model['transport'],source_work_model_transport=source_transport,axis=model['scope'],waiting_times_fitted=False,endpoint_warmup=os.environ.get('TIME_MPI_WARMUP')=='1',
        method='Online synthetic MPI execution driven by estimated instructions and short-run unit costs; no target numerical application timings')
    target=directory/(app+'-prediction.json');save(target,prediction)
    # Model remains the frozen work model; new prediction depends additionally
    # on independent synthetic communication experiments above.
    additional=[dict(path=str(source),sha256=digest(source))]+manifest
    if work_freeze.exists():additional.append(dict(path=str(work_freeze),sha256=digest(work_freeze)))
    for draw in range(3):
        for rank in range(p):
            path=out/f'measurement{draw}'/f'rank_{rank}.json';additional.append(dict(path=str(path),sha256=digest(path)))
    entry=dict(application=app,model=str(source),model_sha256=digest(source),prediction=str(target),prediction_sha256=digest(target),
        algorithm=str(pathlib.Path(__file__).resolve()),algorithm_sha256=digest(__file__),inputs=model['inputs']+additional)
    save(directory/'freeze.json',dict(frozen_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),models=[entry],target_data_read=False,
        method=prediction['method'],source_model=str(source),emulator_source=dict(path=str(out/'scripts/time_replay.cpp'),sha256=digest(out/'scripts/time_replay.cpp'))))
if __name__=='__main__':main()
