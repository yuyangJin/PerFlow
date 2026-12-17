"""Four-node strong-scaling functional collection for unchanged MPI apps."""
import argparse,collections,datetime,json,os,pathlib,re,subprocess,tarfile,time
from prepare_case import generate

def save(path,value):pathlib.Path(path).write_text(json.dumps(value,indent=2,sort_keys=True)+'\n')
def read(path):return json.loads(pathlib.Path(path).read_text())
def launch(processes,hostfile):
    return ['mpirun','--stdin','none','--mca','memory','^patcher','--hostfile',str(hostfile),
        '--map-by','node','--bind-to','core','--report-bindings','-x','UCX_MEM_EVENTS','-x','UCX_MEM_MMAP_HOOK_MODE','-x','LD_LIBRARY_PATH','-n',str(processes)]

def native_runtime(app,text):
    if app=='lulesh':
        precise=re.search(r'Grind time[^\n]*\(\s*([\deE.+-]+)\s+overall\)',text)
        if precise:return float(precise[1])
    pattern=r'This run used\s+([\deE.+-]+)\s+seconds' if app=='amss' else r'Elapsed time\s*=\s*([\deE.+-]+)'
    match=re.search(pattern,text)
    if not match:raise ValueError('Native runtime marker missing for '+app)
    return float(match[1])

def stage(scripts,action,local,shared):
    subprocess.run(['srun','--overlap','--nodes=4','--ntasks=4','--ntasks-per-node=1','python3',str(scripts/'node_stage.py'),action,
        '--local',str(local),'--shared',str(shared)],check=True,timeout=180)
    if action=='archive':
        for archive in sorted(shared.glob('*.tar.gz')):
            with tarfile.open(archive) as stream:
                for member in stream.getmembers():
                    if not member.isfile() or pathlib.PurePosixPath(member.name).name!=member.name:raise ValueError('Invalid rank archive entry')
                    path=shared/member.name
                    if path.exists():raise ValueError('Duplicate global rank export '+member.name)
                    path.write_bytes(stream.extractfile(member).read())

def verify_exports(app,mode,directory,processes):
    measurement=directory/'measurement'
    if mode=='reference':
        rows=sorted([read(p) for p in measurement.glob('rank_*.json')],key=lambda r:r['rank'])
        if [r['rank'] for r in rows]!=list(range(processes)):raise ValueError('Incomplete native reference ranks')
        if len({r['host'] for r in rows})!=4:raise ValueError('Ranks did not span four nodes')
        if len({(r['host'],r['cpu']) for r in rows})!=processes or any(r['affinity_count']!=1 or not r['valid'] for r in rows):
            raise ValueError('Invalid rank binding/coverage')
        return dict(host_ranks=dict(collections.Counter(r['host'] for r in rows)),complete=True,
            compute_mean_s=sum(r['compute_s'] for r in rows)/processes,mpi_mean_s=sum(r['mpi_s'] for r in rows)/processes,
            region_max_s=max(r['region_s'] for r in rows))
    suffixes=('pflw','libmap','sampling.txt') if mode=='adaptive' else ('ctx.txt','samples.csv','libmap')
    prefix='perflow_mpi_rank_' if mode=='adaptive' else 'perflow_comm_rank_'
    for suffix in suffixes:
        if {p.name for p in measurement.glob(prefix+'*.'+suffix)}!={f'{prefix}{rank}.{suffix}' for rank in range(processes)}:
            raise ValueError(f'Incomplete {mode} rank files: {suffix}')
    return dict(complete=True,processes=processes)

def run(root,out,scripts,hostfile,app,processes,size,mode):
    directory=out/app/f'P{processes}'/mode;directory.mkdir(parents=True)
    if app=='amss':
        generate(directory,128,12);binary=root/'amss-results/7480/bin/ABE';arguments=['case.input']
    else:
        binary=root/'build/lulesh/lulesh2.0';arguments=['-s',str(size),'-i','300']
    env=os.environ.copy();env.pop('LD_PRELOAD',None)
    env.update(UCX_MEM_EVENTS='n',UCX_MEM_MMAP_HOOK_MODE='none',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1')
    command=launch(processes,hostfile);values={}
    if mode!='baseline':
        local=pathlib.Path('/tmp')/f'perflow-multi-{os.environ["SLURM_JOB_ID"]}'/app/f'P{processes}'/mode
        measurement=directory/'measurement';stage(scripts,'init',local,measurement)
        library=out/'bin/reference.so' if mode=='reference' else root/f'build/final-delivery-v1/lib/libperflow_mpi_{"adaptive" if mode=="adaptive" else "comm"}_sampler.so'
        values.update(LD_PRELOAD=str(library),PERFLOW_OUTPUT_DIR=str(local))
        if mode=='adaptive':values.update(PERFLOW_SAMPLING_FREQ='1000',PERFLOW_TIMER_ADAPTIVE='1',PERFLOW_TIMER_JITTER='.1',
            PERFLOW_TIMER_WINDOW='64',PERFLOW_TIMER_STABLE_N='1',PERFLOW_TIMER_MIN_FREQ='125',
            PERFLOW_TIMER_OVERHEAD_BUDGET='2',PERFLOW_TIMER_SEED='17',PERFLOW_TIMER_LOG='1')
        else:
            if mode=='comm':values.update(PERFLOW_COMM_ADAPTIVE='0',PERFLOW_COMM_INIT_PROB='1',PERFLOW_COMM_CONTEXT='full',PERFLOW_COMM_MAX_SAMPLES='200000')
    for key,value in values.items():command+=['-x',key+'='+value]
    command += [str(binary)]+arguments
    start=time.perf_counter()
    with (directory/'run.log').open('w') as log:
        result=subprocess.run(command,cwd=directory,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=900)
    wall=time.perf_counter()-start;text=(directory/'run.log').read_text()
    if result.returncode:
        raise RuntimeError(f'{app} P{processes} {mode} exit {result.returncode}:\n'+'\n'.join(text.splitlines()[-25:]))
    runtime=native_runtime(app,text)
    report=dict(application=app,processes=processes,nodes=4,mode=mode,application_s=runtime,launch_wall_s=wall,
        size=size,steps=12 if app=='amss' else 300,binary=str(binary),strong_scaling=True,command=command)
    save(directory/'run.json',report)
    if mode!='baseline':
        stage(scripts,'archive',local,measurement);report['exports']=verify_exports(app,mode,directory,processes)
        baseline=read(directory.parent/'baseline/run.json')['application_s']
        report['overhead_pct']=100*(runtime/baseline-1);save(directory/'run.json',report)
    print('MULTINODE_RUN',json.dumps({k:v for k,v in report.items() if k not in ('command','exports')}),flush=True)
    return report

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--output',required=True);p.add_argument('--hostfile',required=True)
    a=p.parse_args();root=pathlib.Path(a.root);out=pathlib.Path(a.output);scripts=pathlib.Path(__file__).parent
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Slurm required')
    protocol=dict(frozen_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),nodes=4,placement='round_robin_nodes_single_physical_core',
        prediction_limit_pct=10,sampling_overhead_limit_pct=5,
        lulesh=[dict(processes=p,size=s,steps=300) for p,s in [(27,40),(64,30),(125,24),(216,20)]],
        amss=[dict(processes=p,cells=128,steps=12) for p in (32,64,128,256)],
        largest_scale_holdout=1,purpose='Four-function multi-node integration; empirical existing model interface, no precision tuning',
        quantitative_timing_source='Uninstrumented native runtime and separate low-work reference; full comm trace time is not a low-perturbation reference')
    save(out/'protocol.json',protocol);reports=[]
    for app,points in [('lulesh',[(27,40),(64,30),(125,24),(216,20)]),('amss',[(32,128),(64,128),(128,128),(256,128)])]:
        for processes,size in points:
            for mode in ('baseline','adaptive','reference','comm'):
                reports.append(run(root,out,scripts,pathlib.Path(a.hostfile),app,processes,size,mode))
            save(out/'collection-progress.json',reports)
    save(out/'collection.json',dict(complete=True,runs=reports,protocol=protocol))
    print('BOTH_APPLICATIONS_FOUR_NODE_COLLECTION_COMPLETE',flush=True)
if __name__=='__main__':main()
