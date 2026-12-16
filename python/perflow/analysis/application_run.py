"""Run an MPI application and collect data inside an exclusive Slurm allocation."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tarfile
import time
import uuid
from .profile import read_samples,library_map

ROOT=Path(__file__).resolve().parents[3]


def save(path,value):Path(path).write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sampling_settings(mode,frequency,minimum_frequency):
    if mode not in ('fixed','adaptive'):raise ValueError('Sampling must be fixed or adaptive')
    if isinstance(frequency,bool) or not isinstance(frequency,int) or frequency<1:raise ValueError('Frequency must be a positive integer in Hz')
    if mode=='adaptive' and (isinstance(minimum_frequency,bool) or not isinstance(minimum_frequency,int) or not 1<=minimum_frequency<=frequency):
        raise ValueError('Minimum frequency must be between 1 and the sampling frequency')
    values=dict(PERFLOW_SAMPLING_FREQ=str(frequency),PERFLOW_TIMER_ADAPTIVE='1' if mode=='adaptive' else '0')
    if mode=='adaptive':
        values.update(PERFLOW_TIMER_MIN_FREQ=str(minimum_frequency),PERFLOW_TIMER_OVERHEAD_BUDGET='0',
            PERFLOW_TIMER_JITTER='.1',PERFLOW_TIMER_WINDOW='16',PERFLOW_TIMER_STABLE_N='2',
            PERFLOW_TIMER_STABLE_DIST='.25',PERFLOW_TIMER_CHANGE_DIST='.45',PERFLOW_TIMER_NOVEL_N='1',
            PERFLOW_TIMER_LOG='1',PERFLOW_TIMER_SEED='17',PERFLOW_TIMER_TRANSITION_N='2',PERFLOW_TIMER_STABLE_CONTEXT_N='8')
    return values


def application_command(binary,cmd,nprocs,arguments=None):
    binary=Path(binary).resolve()
    if isinstance(nprocs,bool) or not isinstance(nprocs,int) or nprocs<1:raise ValueError('Application process count must be positive')
    if cmd is None:return binary,list(arguments or [])
    if arguments:raise ValueError('Use either cmd or arguments')
    words=shlex.split(cmd) if isinstance(cmd,str) else list(cmd)
    if not words or Path(words[0]).name not in ('mpirun','mpiexec'):raise ValueError('cmd must start with mpirun or mpiexec')
    matches=[index for index,word in enumerate(words) if word in ('-np','-n','--np','--n')]
    if len(matches)!=1 or matches[0]+1>=len(words) or int(words[matches[0]+1])!=nprocs:
        raise ValueError('cmd MPI process count and nprocs must match explicitly')
    positions=[i for i,word in enumerate(words[1:],1) if Path(word).resolve()==binary]
    if len(positions)!=1:raise ValueError('cmd must name the specified application binary exactly once')
    index=positions[0]
    # Build a controlled launcher; unsupported launcher options must not be silently ignored.
    if words[1:index]!=[words[matches[0]],str(nprocs)]:
        raise ValueError('cmd accepts mpirun -np N BINARY ARGS; node placement and core binding are configured by PerFlow')
    return binary,words[index+1:]


def native_time(application,text):
    patterns=dict(lulesh=r'Grind time[^\n]*\(\s*([\deE.+-]+)\s+overall\)',
        amss=r'This run used\s+([\deE.+-]+)\s+seconds',lammps=r'Loop time of\s+([\deE.+-]+)',
        sweep3d=r'Elapsed time was:\s*([\deEdD.+-]+)')
    match=re.search(patterns.get(application,r'(?!)'),text)
    value=float(match[1].replace('D','E').replace('d','e')) if match else None
    if value is not None and (not math.isfinite(value) or value<=0):raise ValueError('Invalid native application runtime')
    return value


def exclusive_allocation(job,node_cpus):
    if re.search(r'Shared=(?:0|EXCLUSIVE)(?:\s|$)',job):return True
    allocated=re.search(r'NumCPUs=(\d+)',job)
    return bool(re.search(r'OverSubscribe=NO(?:\s|$)',job) and allocated and int(allocated[1])>=node_cpus)


def validate_application_output(application,directory,text):
    markers=dict(lulesh='Iteration count',amss='Simulation is successfully done',
                 lammps='Loop time of',sweep3d='Elapsed time was:')
    if application in markers and markers[application] not in text:
        raise ValueError('Application completion marker missing: '+application)
    if application=='lammps' and ('ERROR:' in text or 'Lost atoms' in text):
        raise ValueError('LAMMPS numerical/run error')
    if application=='hpcg':
        content='\n'.join(p.read_text(errors='replace') for p in Path(directory).iterdir() if p.suffix in ('.txt','.yaml'))
        if 'HPCG result is VALID' not in content:raise ValueError('HPCG numerical validation did not report VALID')


def run_application(binary,cmd=None,*,nprocs,output,sampling='fixed',frequency=1000,minimum_frequency=125,
                    arguments=None,nodes=1,application=None,fixed_library=None,adaptive_library=None,
                    counter_library=None,record=None,input_files=None,timeout=600,problem=None):
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Application execution requires an exclusive Slurm job')
    binary,args=application_command(binary,cmd,nprocs,arguments)
    settings=sampling_settings(sampling,frequency,minimum_frequency)
    if isinstance(nodes,bool) or not isinstance(nodes,int) or nodes<1 or nprocs%nodes:raise ValueError('Application ranks must divide evenly across positive allocated nodes')
    if application=='lulesh' and round(nprocs**(1/3))**3!=nprocs:raise ValueError('LULESH requires cubic MPI process counts')
    if application=='lulesh' and '-s' in args and '-i' in args:
        edge=int(args[args.index('-s')+1]);steps=int(args[args.index('-i')+1])
        derived=dict(global_work=edge**3*nprocs,per_process_work=edge**3,iterations=steps)
        if problem is not None and problem!=derived:raise ValueError('Problem metadata differs from LULESH arguments')
        problem=derived
    if int(os.environ.get('SLURM_NTASKS','0'))<nprocs:raise ValueError('Application nprocs exceeds the Slurm task reservation')
    hosts=subprocess.check_output(['scontrol','show','hostnames',os.environ['SLURM_JOB_NODELIST']],text=True).split()
    hosts=[host.split('.')[0] for host in hosts]
    if len(hosts)!=nodes:raise ValueError('Slurm node allocation differs from nodes')
    job=subprocess.check_output(['scontrol','show','job','-o',os.environ['SLURM_JOB_ID']],text=True)
    node_cpus=0
    for host in hosts:
        info=subprocess.check_output(['scontrol','show','node','-o',host],text=True)
        total=int(re.search(r'CPUTot=(\d+)',info)[1]);threads=re.search(r'ThreadsPerCore=(\d+)',info)
        node_cpus+=total
        if nprocs//nodes>total//(int(threads[1]) if threads else 1):raise ValueError('Application ranks exceed physical cores')
    if not exclusive_allocation(job,node_cpus):raise ValueError('Timing requires an exclusive Slurm allocation')
    default=ROOT/'build/pattern-tools'
    record=Path(record or default/'sampling/bin/perflow-record').resolve()
    library=Path((fixed_library or default/'native/lib/libperflow_mpi_sampler_timer.so') if sampling=='fixed'
                 else (adaptive_library or default/'sampling/lib/libperflow_mpi_adaptive_sampler.so')).resolve()
    for path in (binary,record,library):
        if not path.is_file():raise ValueError('Missing runtime file: '+str(path))
    if counter_library and not Path(counter_library).is_file():raise ValueError('Counter library missing')
    output=Path(output).resolve()
    if output.exists():raise ValueError('Collection output must be a new directory')
    source_files={name:Path(path).resolve() for name,path in (input_files or {}).items()}
    if any(Path(name).name!=name for name in source_files):raise ValueError('Input copies require plain filenames')
    watched={str(path):sha(path) for path in [binary,*source_files.values()]}
    output.mkdir(parents=True)
    hostfile=output/'hostfile';hostfile.write_text(''.join(h+' slots='+str(nprocs//nodes)+'\n' for h in hosts))
    launcher=['mpirun','--stdin','none','--mca','memory','^patcher','--hostfile',str(hostfile),
        '--map-by','ppr:'+str(nprocs//nodes)+':node','--bind-to','core','--nooversubscribe','--report-bindings','-n',str(nprocs)]
    clean={key:value for key,value in os.environ.items() if not key.startswith('PERFLOW_') and key!='LD_PRELOAD'}
    clean.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',UCX_MEM_EVENTS='n',UCX_MEM_MMAP_HOOK_MODE='none')
    order=['warmup','baseline',sampling]+(['counter'] if counter_library else [])
    protocol=dict(application=application,binary=str(binary),binary_sha256=sha(binary),processes=nprocs,nodes=nodes,
        hosts=hosts,sampling=sampling,settings=settings,order=order,library=str(library),library_sha256=sha(library),
        record=str(record),input_sha256=watched,job_id=os.environ['SLURM_JOB_ID'],problem=problem)
    save(output/'protocol.json',protocol);runs={};samples=None;counter_samples=None
    stage=ROOT/'examples/pattern/stage_case.py'
    for mode in order:
        directory=output/mode;directory.mkdir()
        for name,path in source_files.items():shutil.copyfile(path,directory/name)
        env=dict(clean);command=list(launcher)
        for key in ('LD_LIBRARY_PATH','OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','UCX_MEM_EVENTS','UCX_MEM_MMAP_HOOK_MODE','UCX_TLS','UCX_NET_DEVICES'):
            if key in env:command+=['-x',key]
        collected=mode in (sampling,'counter')
        if collected:
            local=Path('/tmp')/('pf-pattern-'+os.environ['SLURM_JOB_ID']+'-'+uuid.uuid4().hex[:8])/'samples'
            staging=['srun','--overlap','--nodes='+str(nodes),'--ntasks='+str(nodes),'--ntasks-per-node=1','python3',str(stage)]
            archive=directory/'rank-archives'
            subprocess.run(staging+['init','--samples',str(local),'--shared',str(archive)],check=True,env=clean)
            values=settings if mode==sampling else {}
            env.update(values)
            for key in values:command+=['-x',key]
            command+=[str(record),'--library',str(library if mode==sampling else Path(counter_library).resolve()),'--output',str(local),'--']
        command+=[str(binary),*map(str,args)]
        print('APPLICATION_RUN '+mode+' START',flush=True)
        result=dict(mode=mode,argv=command,settings=settings if mode==sampling else {})
        save(directory/'run.json',result);start=time.perf_counter()
        try:
            with (directory/'run.log').open('w') as stream:
                done=subprocess.run(command,cwd=directory,env=env,stdout=stream,stderr=subprocess.STDOUT,timeout=timeout)
        except subprocess.TimeoutExpired:
            result.update(status='timeout',launch_wall_s=time.perf_counter()-start);save(directory/'run.json',result);raise
        result.update(exit_code=done.returncode,launch_wall_s=time.perf_counter()-start)
        save(directory/'run.json',result)
        if done.returncode:raise RuntimeError('Application failed; original log: '+str(directory/'run.log'))
        text=(directory/'run.log').read_text(errors='replace');result['application_s']=native_time(application,text)
        validate_application_output(application,directory,text)
        if application=='lulesh' and '-i' in args:
            found=re.search(r'Iteration count\s*=\s*(\d+)',text)
            if not found or int(found[1])!=int(args[args.index('-i')+1]):raise ValueError('LULESH iteration count mismatch')
        save(directory/'run.json',result);runs[mode]=result
        print('APPLICATION_RUN '+mode+' DONE '+json.dumps(result),flush=True)
        if collected:
            subprocess.run(staging+['archive','--samples',str(local),'--shared',str(archive)],check=True,env=clean)
            target=directory/'samples';target.mkdir();seen=set()
            for path in archive.glob('*.tar.gz'):
                with tarfile.open(path) as stream:
                    for member in stream.getmembers():
                        if not member.isfile() or Path(member.name).name!=member.name or member.name in seen:raise ValueError('Invalid or duplicate rank archive member')
                        seen.add(member.name);(target/member.name).write_bytes(stream.extractfile(member).read())
            if {p.name.removesuffix('.tar.gz') for p in archive.glob('*.tar.gz')}!=set(hosts):raise ValueError('Missing node archive')
            if mode==sampling:
                ranks={int(re.fullmatch(r'perflow_mpi_rank_(\d+)\.pflw',p.name)[1]):p for p in target.glob('perflow_mpi_rank_*.pflw')}
                if set(ranks)!=set(range(nprocs)):raise ValueError('Incomplete sampled application rank set')
                for rank,path in ranks.items():
                    read_samples(path);library_map(path.with_suffix('.libmap'))
                    if sampling=='adaptive':
                        meta=dict(line.split('=',1) for line in path.with_suffix('.sampling.txt').read_text().splitlines() if '=' in line and not line.startswith('#'))
                        level=0
                        while level<10 and frequency/(2**(level+1))>=minimum_frequency:level+=1
                        if meta.get('adaptive')!='1' or float(meta['base_freq_hz'])!=frequency or int(meta['max_adaptive_level'])!=level or float(meta['overhead_budget_pct'])!=0:
                            raise ValueError('Adaptive sampler settings differ from requested values')
                        for field in ('capture_failures','snapshot_dropped','truncated_snapshots','unwind_errors'):
                            if int(meta[field]):raise ValueError('Adaptive sampler '+field+' on rank '+str(rank))
                samples=target
            else:
                from .bottlenecks import counters
                counters([json.loads(path.read_text()) for path in target.glob('rank_*.json')]);counter_samples=target
    after={path:sha(path) for path in watched}
    if watched!=after:raise ValueError('Application binary/input changed during collection')
    overhead={key:100*(runs[sampling][key]/runs['baseline'][key]-1) if runs[sampling][key] is not None and runs['baseline'][key] is not None else None for key in ('application_s','launch_wall_s')}
    counter_overhead={key:100*(runs['counter'][key]/runs['baseline'][key]-1) if runs['counter'][key] is not None and runs['baseline'][key] is not None else None for key in ('application_s','launch_wall_s')} if counter_library else None
    summary=dict(protocol,runs=runs,samples=str(samples),counter_samples=str(counter_samples) if counter_samples else None,
        overhead_pct=overhead,counter_overhead_pct=counter_overhead,application_code_unchanged=True,
        interpretation='One paired measurement; warmup/archive/analysis excluded. Negative variation is not sampler acceleration.')
    save(output/'summary.json',summary)
    print('SAMPLING_OVERHEAD '+json.dumps(overhead),flush=True)
    return summary
