"""Shared reproducible I/O, provenance and Slurm submission for two stages."""
import datetime
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import time

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
CASES=('amss-single','lulesh-single','lulesh-multi','amss-multi')


def read(path):return json.loads(Path(path).read_text())
def save(path,value):Path(path).write_text(json.dumps(value,indent=2,allow_nan=False)+'\n')
def utc():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
    return digest.hexdigest()


def source_certificate():
    paths=sorted(p for p in HERE.rglob('*') if p.is_file() and p.suffix in ('.py','.cpp','.h') and '__pycache__' not in p.parts and
        (p.relative_to(HERE).parts[0] in ('backends','accelerator') or p.name in ('01_model.py','demo_common.py','prepare_native_training.py','prepare_multi_training.py')))
    return [dict(path=str(p.relative_to(ROOT)),sha256=sha(p)) for p in paths]


def verify_freeze(directory):
    directory=Path(directory).resolve();freeze=read(directory/'freeze.json')
    for item in freeze['artifacts']:
        if sha(directory/item['path'])!=item['sha256']:raise ValueError('Frozen artifact changed: '+item['path'])
    for item in freeze['algorithm_sources']:
        source=directory/item['snapshot'] if 'snapshot' in item else ROOT/item['path']
        if sha(source)!=item['sha256']:raise ValueError('Frozen algorithm changed: '+item['path'])
    if sha(directory/'inputs/manifest.json')!=freeze['input_manifest_sha256']:raise ValueError('Input manifest changed')
    for item in read(directory/'inputs/manifest.json')['files']:
        if sha(directory/'inputs'/item['path'])!=item['sha256']:raise ValueError('Training/runtime input changed: '+item['path'])
    if freeze['target_data_read']:raise ValueError('Model used held-out target data')
    return freeze


def prepare_inputs(archive,destination):
    archive=Path(archive).resolve()
    if archive.is_dir():
        sidecar=archive.with_name(archive.name+'.sha256')
        if not sidecar.is_file() or sha(archive/'manifest.json')!=sidecar.read_text().split()[0]:
            raise ValueError('Prepared input manifest checksum mismatch')
        manifest=read(archive/'manifest.json');prepared=manifest.get('prepared_raw_training',{})
        if (manifest.get('target_measurements_included') is not False or prepared.get('models_included') is not False or
            prepared.get('predictions_included') is not False or not prepared.get('all_events_retained') or not prepared.get('original_raw_files_retained')):
            raise ValueError('Prepared input must contain complete raw training data and no models/targets')
        def check(item):
            relative=Path(item['path'])
            path=archive/relative
            if relative.is_absolute() or '..' in relative.parts or path.is_symlink() or sha(path)!=item['sha256']:
                raise ValueError('Prepared training file changed: '+str(relative))
        with ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(check,manifest['files']))
        if destination.exists():raise ValueError('Input destination exists')
        destination.symlink_to(archive,target_is_directory=True)
        return manifest,prepared['source_archive_sha256']
    sidecar=archive.with_name(archive.name.removesuffix('.tar.gz')+'.sha256')
    if not sidecar.is_file():raise ValueError('Training archive requires a SHA256 sidecar')
    expected=sidecar.read_text().split()[0]
    if sha(archive)!=expected:raise ValueError('Training archive checksum mismatch')
    destination.mkdir(exist_ok=False)
    with tarfile.open(archive) as stream:
        for member in stream:
            name=Path(member.name)
            if name.is_absolute() or '..' in name.parts or member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                raise ValueError('Unsafe training archive entry')
            path=destination/name
            if member.isdir():path.mkdir(parents=True,exist_ok=True);continue
            path.parent.mkdir(parents=True,exist_ok=True)
            if path.exists():raise ValueError('Duplicate training archive entry')
            with path.open('wb') as output:
                import shutil
                shutil.copyfileobj(stream.extractfile(member),output)
            path.chmod(member.mode & 0o777)
    manifest=read(destination/'manifest.json')
    if manifest['target_measurements_included']:raise ValueError('Archive contains held-out measurements')
    for item in manifest['files']:
        if sha(destination/item['path'])!=item['sha256']:raise ValueError('Raw training file changed: '+item['path'])
    return manifest,expected


def activate_backend(case,model_directory=None):
    source=HERE
    if model_directory:
        candidate=Path(model_directory)/'source-snapshot'/HERE.relative_to(ROOT)
        if candidate.is_dir():source=candidate
    sys.path.insert(0,str(source))
    package='native' if case=='lulesh-single' else 'common'
    sys.path.insert(0,str(source/'backends'/package))
    if case!='lulesh-single':sys.path.insert(0,str(source/'backends'/case))


def environment():
    env={key:value for key,value in os.environ.items() if key!='LD_PRELOAD' and not key.startswith(('PERFLOW_TIMER_','PERFLOW_COMM_'))}
    env.update(UCX_MEM_EVENTS='n',UCX_MEM_MMAP_HOOK_MODE='none',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1')
    return env


def hosts_file(output,processes,nodes):
    hosts=[host.split('.')[0] for host in subprocess.check_output(['scontrol','show','hostnames',os.environ['SLURM_JOB_NODELIST']],text=True).split()]
    if len(hosts)!=nodes:raise ValueError('Wrong Slurm node allocation')
    if processes%nodes:raise ValueError('Uneven MPI allocation')
    path=output/'hostfile';path.write_text(''.join(host+' slots='+str(processes//nodes)+'\n' for host in hosts))
    return hosts,path


def mpi(processes,hostfile,nodes):
    return ['mpirun','--stdin','none','--mca','memory','^patcher','--hostfile',str(hostfile),
        '--map-by','node' if nodes>1 else 'core','--bind-to','core','--nooversubscribe','--report-bindings','-n',str(processes)]


def submit(stage,args,case,configuration=None):
    if stage=='rounds':
        nodes,processes,cores=1,1,4
    elif stage=='model':
        nodes,processes=(4,256) if case=='amss-multi' and getattr(args,'amss_predictor','mpi')=='mpi' else (1,1)
        cores=1 if nodes>1 else args.workers
    else:nodes,processes,cores=configuration['nodes'],configuration['processes'],1
    logs=ROOT/'results/modelling/logs';logs.mkdir(parents=True,exist_ok=True)
    command=['sbatch','--parsable','--partition=LONG','--exclusive','--hint=nomultithread',
        '--nodes='+str(nodes),'--ntasks='+str(processes),'--cpus-per-task='+str(cores),
        '--mem='+('160G' if case in ('lulesh-single','lulesh-multi') and stage=='model' else '96G'),
        '--output='+str(logs/(stage+'-%j.out')),'--error='+str(logs/(stage+'-%j.err'))]
    if nodes>1:command+=['--ntasks-per-node='+str(processes//nodes)]
    if args.nodelist:command+=['--nodelist='+args.nodelist]
    forwarded=[item for item in sys.argv[1:] if item!='--detach']
    # Inputs are resolved before changing to the repository for submission.
    for flag in ('--training','--model','--existing-target'):
        if flag in forwarded:
            index=forwarded.index(flag)+1;forwarded[index]=str(Path(forwarded[index]).resolve())
    env=environment();env['PERFLOW_MODELLING_REPO']=str(ROOT)
    done=subprocess.run(command+[str(HERE/'demo.sbatch'),stage]+forwarded,cwd=ROOT,env=env,capture_output=True,text=True)
    if done.returncode:raise RuntimeError(done.stderr)
    job=done.stdout.strip().split(';')[0]
    if not job.isdigit():raise RuntimeError('Invalid Slurm job id: '+done.stdout)
    logfile=logs/(stage+'-'+job+'.out');error=logs/(stage+'-'+job+'.err')
    print('SLURM_JOB_ID='+job+'\nLOG='+str(logfile),flush=True)
    if args.detach:return
    position=0
    while True:
        if logfile.exists():
            with logfile.open(errors='replace') as stream:
                stream.seek(position);print(stream.read(),end='',flush=True);position=stream.tell()
        query=subprocess.run(['scontrol','show','job',job,'-o'],text=True,capture_output=True)
        state=re.search(r'JobState=(\S+)',query.stdout)
        if query.returncode or (state and state[1] not in ('PENDING','RUNNING','CONFIGURING','COMPLETING','SUSPENDED','RESIZING')):
            if logfile.exists():
                with logfile.open(errors='replace') as stream:stream.seek(position);print(stream.read(),end='',flush=True)
            if not state or state[1]!='COMPLETED':
                if error.exists():print(error.read_text(errors='replace'),file=sys.stderr)
                raise RuntimeError('Slurm stage failed; original logs preserved')
            break
        time.sleep(2)


def output_directory(stage,case):
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Worker must execute on Slurm')
    output=ROOT/'results/modelling'/case/(stage+'-'+os.environ['SLURM_JOB_ID'])
    output.mkdir(parents=True,exist_ok=False)
    with (output/'slurm-job.txt').open('w') as stream:subprocess.run(['scontrol','show','job','-dd',os.environ['SLURM_JOB_ID']],stdout=stream,check=True)
    return output
