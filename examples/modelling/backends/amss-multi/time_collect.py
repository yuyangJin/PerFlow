"""Four-node short-run work calibration. Target timings are not read here."""
import argparse,collections,datetime,json,os,pathlib,subprocess,time
from collect import launch,stage,native_runtime,save,read
from prepare_case import generate

CASES={'lulesh':dict(processes=216,size=20,train=[60,120],target=300),
       'amss':dict(processes=256,size=128,train=[10,15],target=20)}

def app_launch(processes,hostfile,app):
    command=launch(processes,hostfile)
    transport=os.environ.get('TIME_AMSS_TRANSPORT')
    if app=='amss' and os.environ.get('TIME_MPI_WARMUP')=='1':command+=['-x','PERFLOW_MPI_ENDPOINT_WARMUP=1']
    if app=='amss' and transport in ('dc','dc_tuned','dc_local'):
        device='ibp4s0:1' if transport=='dc_local' else 'ibp129s0:1'
        command+=['-x','UCX_TLS=dc_x,sm,self','-x','UCX_NET_DEVICES='+device]
        if transport=='dc_tuned':
            command+=['--mca','coll_hcoll_enable','0','--mca','coll_tuned_use_dynamic_rules','1',
                '--mca','coll_tuned_allreduce_algorithm','3','--mca','coll_tuned_bcast_algorithm','1']
    return command

def run(root,out,hostfile,app,steps,mode,rep):
    case=CASES[app];p=case['processes'];directory=out/app/f'I{steps}'/f'rep{rep}'/mode
    if directory.exists():raise ValueError('Refuse to replace existing experiment')
    directory.mkdir(parents=True)
    if app=='amss':
        generate(directory,case['size'],steps);binary=root/'amss-results/7480/bin/ABE';args=['case.input']
        # Upstream uses 50-byte filename buffers; reserve space for suffixes.
        numeric=pathlib.Path('/tmp')/f'p{os.environ["SLURM_JOB_ID"]}{steps}{rep}{mode[0]}'
        if len(str(numeric))>20:raise ValueError('AMSS output path exceeds conservative upstream filename capacity')
        stage(out/'scripts','init',numeric,directory/'numeric-output-metadata')
        casepath=directory/'case.input';casepath.write_text(casepath.read_text().replace('ABE::output dir = output','ABE::output dir = '+str(numeric)))
        casemeta=read(directory/'case.json');casemeta.update(input_sha256=__import__('hashlib').sha256(casepath.read_bytes()).hexdigest(),numeric_output_directory=str(numeric),numeric_output_filesystem='node_local_tmp')
        save(directory/'case.json',casemeta)
    else:binary=root/'build/lulesh/lulesh2.0';args=['-s',str(case['size']),'-i',str(steps)]
    env=os.environ.copy();env.pop('LD_PRELOAD',None)
    env.update(UCX_MEM_EVENTS='n',UCX_MEM_MMAP_HOOK_MODE='none',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1')
    cmd=app_launch(p,hostfile,app)
    if mode=='baseline' and app=='amss' and os.environ.get('TIME_MPI_WARMUP')=='1':
        cmd+=['-x','LD_PRELOAD='+str(out/'bin/endpoint-warmup.so')]
    if mode!='baseline':
        local=pathlib.Path('/tmp')/f'perflow-time-{os.environ["SLURM_JOB_ID"]}'/app/f'I{steps}'/f'rep{rep}'/mode
        stage(out/'scripts','init',local,directory/'measurement')
        library=out/'bin'/f'{app}-{mode}.so'
        if mode=='reference' and os.environ.get('TIME_MINIMAL_REFERENCE')=='1' and (out/'bin'/f'{app}-minimal-reference.so').exists():
            library=out/'bin'/f'{app}-minimal-reference.so'
        cmd+=['-x','LD_PRELOAD='+str(library),'-x','PERFLOW_OUTPUT_DIR='+str(local)]
    cmd += [str(binary)]+args
    started=time.perf_counter()
    with (directory/'run.log').open('w') as log:result=subprocess.run(cmd,cwd=directory,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=600)
    if result.returncode:raise RuntimeError(f'{directory} exit={result.returncode}: '+(directory/'run.log').read_text()[-3000:])
    runtime=native_runtime(app,(directory/'run.log').read_text());record=dict(application=app,steps=steps,processes=p,repetition=rep,mode=mode,application_s=runtime,launch_s=time.perf_counter()-started,command=cmd,transport=os.environ.get('TIME_AMSS_TRANSPORT','default') if app=='amss' else 'default')
    if mode!='baseline':
        record['overhead_pct']=100*(runtime/read(directory.parent/'baseline/run.json')['application_s']-1)
        stage(out/'scripts','archive',local,directory/'measurement')
        paths=list((directory/'measurement').glob('rank_*.json'))
        if len(paths)!=p:raise ValueError('Missing ranks')
        placement=[]
        for path in paths:
            row=read(path)
            if not row['valid'] or row['affinity_count']!=1 or (mode=='trace' and not row['counter_valid']):raise ValueError('Invalid rank observer/counter')
            if abs(row['compute_s']+row['mpi_s']+row['observer_s']-row['region_s'])>1e-6:raise ValueError('Time partition not conserved')
            placement.append((row['host'],row['cpu']))
        if len(set(placement))!=p or len({h for h,c in placement})!=4:raise ValueError('Four-node unique physical core placement missing')
        record['placement']=dict(collections.Counter(h for h,c in placement))
    save(directory/'run.json',record);print('TIME_RUN',json.dumps({k:v for k,v in record.items() if k!='command'}),flush=True)
    return record

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--output',required=True);a=p.parse_args()
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Slurm required')
    root=pathlib.Path(a.root);out=pathlib.Path(a.output);records=[]
    protocol=dict(created_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),cases=CASES,nodes=4,repetitions=3,
        prediction_axis='Iteration extrapolation at fixed target decomposition; not unseen-rank extrapolation',
        target_data_used_for_training=False,numeric_output_filesystem='AMSS node-local /tmp; LULESH unchanged',time_metric='Mean rank MPI-outside computation and inclusive MPI; max rank application region',
        amss_transport=os.environ.get('TIME_AMSS_TRANSPORT','default'),endpoint_warmup=os.environ.get('TIME_MPI_WARMUP')=='1',
        acceptance='All compute/MPI/program absolute errors <=10% in each of three future independent references; report baseline/reference overhead and spread',
        method='Retired instruction work plus calibrated cost and message/collective dependencies; no fitted wait durations')
    save(out/'protocol.json',protocol)
    selected=os.environ.get('TIME_APPS','lulesh,amss').split(',')
    for app in selected:
        case=CASES[app]
        for steps in case['train']:
            for rep in (1,2,3):
                for mode in ('baseline','trace'):
                    records.append(run(root,out,out/'hostfile',app,steps,mode,rep));save(out/'training-progress.json',records)
        env=os.environ.copy();env.update(UCX_MEM_EVENTS='n',UCX_MEM_MMAP_HOOK_MODE='none')
        with (out/app/'calibration.json').open('w') as log, (out/app/'calibration.err').open('w') as err:
            subprocess.run(app_launch(case['processes'],out/'hostfile',app)+[str(out/'bin/time-calibration')],env=env,stdout=log,stderr=err,check=True,timeout=600)
    save(out/'training.json',dict(complete=True,runs=records,protocol=protocol))
if __name__=='__main__':main()
