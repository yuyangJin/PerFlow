"""One application/configuration: baseline, online preload, archive, report.

No modelling, fixed-frequency reference or other process scale is run.
"""
import argparse,hashlib,importlib.util,json,os,pathlib,re,subprocess,sys,tarfile,time

CASES={
 'lulesh-single':dict(app='lulesh',nodes=1,processes=8,size=30,steps=300),
 'lulesh-multi':dict(app='lulesh',nodes=4,processes=216,size=20,steps=300),
 'amss-single':dict(app='amss',nodes=1,processes=8,cells=32,steps=36),
 'amss-multi':dict(app='amss',nodes=4,processes=256,cells=128,steps=12)}
SETTINGS=dict(PERFLOW_SAMPLING_FREQ='1000',PERFLOW_TIMER_ADAPTIVE='1',PERFLOW_TIMER_JITTER='.1',
 PERFLOW_TIMER_WINDOW='64',PERFLOW_TIMER_STABLE_N='1',PERFLOW_TIMER_STABLE_DIST='.35',PERFLOW_TIMER_CHANGE_DIST='.65',
 PERFLOW_TIMER_MIN_FREQ='125',PERFLOW_TIMER_NOVEL_N='4',PERFLOW_TIMER_OVERHEAD_BUDGET='2',PERFLOW_TIMER_LOG='1',PERFLOW_TIMER_SEED='17')

def save(path,value):pathlib.Path(path).write_text(json.dumps(value,indent=2,sort_keys=True)+'\n')
def digest(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def paths(root,case):
    runtime=pathlib.Path(os.environ.get('PERFLOW_RUNTIME_DIR',str(root/'build/adaptive')))
    record=pathlib.Path(os.environ.get('PERFLOW_RECORD',str(runtime/'bin/perflow-record')))
    choices=[runtime/'lib64/libperflow_mpi_adaptive_sampler.so',runtime/'lib/libperflow_mpi_adaptive_sampler.so']
    library=pathlib.Path(os.environ['PERFLOW_ADAPTIVE_LIBRARY']) if os.environ.get('PERFLOW_ADAPTIVE_LIBRARY') else next((v for v in choices if v.is_file()),choices[0])
    binary=pathlib.Path(os.environ.get('PERFLOW_LULESH_BINARY',str(root.parent/'LULESH/lulesh2.0'))) if case['app']=='lulesh' else pathlib.Path(os.environ.get('PERFLOW_AMSS_BINARY',str(root.parent/'AMSS-NCKU/ABE')))
    return record.resolve(),library.resolve(),binary.resolve()

def results_root(root):
    return pathlib.Path(os.environ.get('PERFLOW_RESULTS_DIR',str(root/'results/adaptive'))).resolve()

def preflight(root,name):
    case=CASES[name];record,library,binary=paths(root,case)
    for path in (record,library,binary,root/'scripts/adaptive/stage_case.py'):
        if not path.is_file():raise ValueError('Required file missing: '+str(path))
    if not os.access(record,os.X_OK) or not os.access(binary,os.X_OK):raise ValueError('Launcher and application must be executable')
    if case['app']=='amss' and not (root/'scripts/adaptive/prepare_case.py').is_file():raise ValueError('AMSS input generator missing')
    return dict(case=name,configuration=case,record=str(record),library=str(library),binary=str(binary),
        output_pattern=str(results_root(root)/name/'JOB_ID'),sampling_settings=SETTINGS)

def stage(scripts,case,action,samples,numeric,shared):
    cmd=['srun','--overlap','--nodes='+str(case['nodes']),'--ntasks='+str(case['nodes']),'--ntasks-per-node=1',
        'python3',str(scripts/'stage_case.py'),action,'--samples',str(samples),'--shared',str(shared)]
    if numeric:cmd+=['--numeric',str(numeric)]
    subprocess.run(cmd,check=True,timeout=180)

def unpack(archives,samples,processes,hosts,rank_pattern=r'perflow_mpi_rank_(\d+)\.pflw'):
    distribution={};samples.mkdir()
    for archive in sorted(archives.glob('*.tar.gz')):
        hostname=archive.name.removesuffix('.tar.gz');ranks=[]
        with tarfile.open(archive) as stream:
            for entry in stream.getmembers():
                if not entry.isfile() or pathlib.PurePosixPath(entry.name).name!=entry.name:raise ValueError('Invalid archive member')
                destination=samples/entry.name
                if destination.exists():raise ValueError('Duplicate global rank output: '+entry.name)
                destination.write_bytes(stream.extractfile(entry).read())
                match=re.fullmatch(rank_pattern,entry.name)
                if match:ranks.append(int(match[1]))
        distribution[hostname]=sorted(ranks)
    if set(distribution)!=set(hosts):raise ValueError('Missing node archives')
    if sorted(rank for ranks in distribution.values() for rank in ranks)!=list(range(processes)):raise ValueError('Incomplete MPI rank distribution')
    if any(len(ranks)!=processes//len(hosts) for ranks in distribution.values()):raise ValueError('Unexpected round-robin node distribution')
    return distribution

def runtime(case,log):
    text=pathlib.Path(log).read_text()
    if case['app']=='lulesh':
        match=re.search(r'Grind time[^\n]*\(\s*([\deE.+-]+)\s+overall\)',text)
        iterations=re.search(r'Iteration count\s*=\s*(\d+)',text)
        if not iterations or int(iterations[1])!=case['steps']:raise ValueError('LULESH did not finish the declared iterations')
    else:
        match=re.search(r'This run used\s+([\deE.+-]+)\s+seconds',text)
        iterations=[int(v) for v in re.findall(r'Timestep\s*#\s*(\d+)',text)]
        if not iterations or max(iterations)!=case['steps'] or 'Simulation is successfully done' not in text:raise ValueError('AMSS did not finish the declared iterations')
    if not match:raise ValueError('Native application time missing')
    return float(match[1])

def main():
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--case',required=True,choices=CASES);p.add_argument('--plan',action='store_true');args=p.parse_args()
    root=pathlib.Path(args.root).resolve();case=CASES[args.case];plan=preflight(root,args.case)
    if args.plan:print(json.dumps(plan,indent=2));return
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Slurm required')
    hosts=subprocess.check_output(['scontrol','show','hostnames',os.environ['SLURM_JOB_NODELIST']],text=True).split()
    hosts=[h.split('.')[0] for h in hosts]
    if len(hosts)!=case['nodes'] or len(set(hosts))!=len(hosts):raise ValueError('Wrong Slurm node allocation for this case')
    out=results_root(root)/args.case/os.environ['SLURM_JOB_ID'];out.mkdir(parents=True,exist_ok=False)
    scripts=pathlib.Path(__file__).resolve().parent;hostfile=out/'hostfile';hostfile.write_text(''.join(h+' slots=128 max_slots=128\n' for h in hosts))
    record,library,binary=paths(root,case)
    plan.update(hosts=hosts,library_sha256=digest(library),binary_sha256=digest(binary),runner_sha256=digest(__file__),
        transport_environment={k:os.environ[k] for k in ('UCX_TLS','UCX_NET_DEVICES','OMPI_MCA_pml') if k in os.environ})
    save(out/'protocol.json',plan)
    with (out/'slurm-job.txt').open('w') as file:subprocess.run(['scontrol','show','job','-dd',os.environ['SLURM_JOB_ID']],stdout=file,check=True)
    subprocess.run(['scontrol','write','batch_script',os.environ['SLURM_JOB_ID'],str(out/'submitted.sbatch')],check=True)
    print('SAMPLING_RESULT_DIR='+str(out),flush=True)
    generator=None
    if case['app']=='amss':
        spec=importlib.util.spec_from_file_location('adaptive_amss_case',root/'scripts/adaptive/prepare_case.py');generator=importlib.util.module_from_spec(spec);spec.loader.exec_module(generator)
    launch=['mpirun','--stdin','none','--mca','memory','^patcher','--hostfile',str(hostfile),'--map-by','node' if case['nodes']>1 else 'core',
        '--bind-to','core','--report-bindings','-x','UCX_MEM_EVENTS','-x','UCX_MEM_MMAP_HOOK_MODE','-x','LD_LIBRARY_PATH',
        '-x','OMP_NUM_THREADS','-x','OPENBLAS_NUM_THREADS','-n',str(case['processes'])]
    reports={};distribution=None;pipeline_started=None
    for mode in ('baseline','sampled'):
        directory=out/mode;directory.mkdir();numeric=None
        local=pathlib.Path('/tmp')/('perflow-case-'+os.environ['SLURM_JOB_ID'])/args.case/mode/'samples'
        if generator:
            generator.generate(directory,case['cells'],case['steps'])
            numeric=pathlib.Path('/tmp')/('pa'+os.environ['SLURM_JOB_ID']+mode[0])
            if len(str(numeric))>20:raise ValueError('AMSS path exceeds upstream filename capacity')
            path=directory/'case.input';path.write_text(path.read_text().replace('ABE::output dir = output','ABE::output dir = '+str(numeric)))
            metadata=json.loads((directory/'case.json').read_text());metadata.update(input_sha256=digest(path),numeric_output_directory=str(numeric));save(directory/'case.json',metadata)
        stage(scripts,case,'init',local,numeric,out/'rank-archives')
        env=os.environ.copy();env.pop('LD_PRELOAD',None);env.pop('PERFLOW_OUTPUT_DIR',None)
        for key in list(env):
            if key.startswith('PERFLOW_TIMER_') or key=='PERFLOW_SAMPLING_FREQ':env.pop(key)
        env.update(UCX_MEM_EVENTS='n',UCX_MEM_MMAP_HOOK_MODE='none',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1')
        command=launch.copy()
        if mode=='sampled':
            env.update(SETTINGS)
            for key in SETTINGS:command+=['-x',key]
            command += [str(record),'--library',str(library),'--output',str(local),'--']
        command += [str(binary)]+(['case.input'] if generator else ['-s',str(case['size']),'-i',str(case['steps'])])
        started=time.perf_counter()
        if mode=='sampled':pipeline_started=started
        with (directory/'run.log').open('w') as log:result=subprocess.run(command,cwd=directory,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=600)
        wall=time.perf_counter()-started
        report=dict(mode=mode,command=command,exit_code=result.returncode,launch_wall_s=wall)
        if result.returncode:
            save(directory/'run.json',report);raise RuntimeError(f'{mode} exit={result.returncode}; see {directory}/run.log')
        report['application_s']=runtime(case,directory/'run.log');reports[mode]=report;save(directory/'run.json',report)
        if mode=='sampled':
            stage(scripts,case,'archive',local,numeric,out/'rank-archives')
            distribution=unpack(out/'rank-archives',out/'samples',case['processes'],hosts)
    from perflow.analysis.profile import read_samples,library_map
    rows=[]
    for rank in range(case['processes']):
        prefix=out/'samples'/f'perflow_mpi_rank_{rank}';entries=read_samples(prefix.with_suffix('.pflw'))
        if not library_map(prefix.with_suffix('.libmap')):raise ValueError('Empty library map')
        settings={line.split('=',1)[0]:line.split('=',1)[1] for line in prefix.with_suffix('.sampling.txt').read_text().splitlines() if '=' in line and not line.startswith('#')}
        if sum(w for _,w in entries)!=int(settings['weighted_samples']) or not int(settings['samples']):raise ValueError('Invalid sample weights or empty rank')
        if settings['adaptive']!='1':raise ValueError('Adaptive timer was disabled')
        rows.append(dict(rank=rank,raw_samples=int(settings['samples']),weighted_samples=int(settings['weighted_samples'])))
    base=reports['baseline'];sample=reports['sampled']
    summary=dict(case=args.case,configuration=case,baseline_s=base['application_s'],sampled_s=sample['application_s'],
        application_overhead_pct=100*(sample['application_s']/base['application_s']-1),
        baseline_launch_wall_s=base['launch_wall_s'],sampled_launch_wall_s=sample['launch_wall_s'],
        launch_overhead_pct=100*(sample['launch_wall_s']/base['launch_wall_s']-1),
        sampled_pipeline_wall_s=time.perf_counter()-pipeline_started,
        rank_distribution=distribution,rank_samples=rows,rank_files_complete=True,sampling_settings=SETTINGS,
        output_directory=str(out),numeric_outputs_archived=False,paired_repetitions=1,
        timing_scope='Application native region; launch wall includes local sample export; pipeline wall also includes archive/copy/validation',
        interpretation='A negative overhead is run variation, not sampler acceleration; one pair is not a statistical guarantee')
    summary['application_overhead_le_5pct']=summary['application_overhead_pct']<=5
    save(out/'summary.json',summary);print(json.dumps({k:v for k,v in summary.items() if k not in ('rank_samples','rank_distribution')},indent=2),flush=True)
if __name__=='__main__':main()
