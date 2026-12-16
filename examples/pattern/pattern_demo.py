"""Generate and execute a source-isolated high-level analysis on archived application data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[1]
sys.path.insert(0,str(REPO/'python'))


def load(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def save(path,value):Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
    return digest.hexdigest()


def verify_archived_file(archive,path,expected):
    path=Path(path);item=expected[str(path.relative_to(archive))]
    if path.stat().st_size!=item['bytes'] or sha(path)!=item['sha256']:
        raise ValueError('Archived input checksum mismatch: '+str(path))


def verify_profile_directory(archive,samples,expected):
    suffixes={'.pflw','.libmap','.meta'}
    files=sorted(path for path in samples.iterdir() if path.suffix in suffixes)
    prefix=str(samples.relative_to(archive))+'/'
    declared={name for name in expected if name.startswith(prefix) and Path(name).suffix in suffixes}
    actual={str(path.relative_to(archive)) for path in files}
    if not files or declared!=actual:raise ValueError('Archived profile file set is incomplete or changed')
    for path in files:verify_archived_file(archive,path,expected)
    return files


def application_sources(executable,explicit=None):
    root=Path(explicit).resolve() if explicit else None
    cache=executable.parent/'CMakeCache.txt'
    if root is None and cache.exists():
        for line in cache.read_text().splitlines():
            if line.startswith('CMAKE_HOME_DIRECTORY:INTERNAL='):root=Path(line.split('=',1)[1]);break
    if not root or not root.is_dir():return []
    suffixes={'.cc','.cpp','.c','.cxx','.h','.hpp','.f','.f90','.F90'}
    return sorted(path for path in root.rglob('*') if path.is_file() and path.suffix in suffixes
                  and not any(part in ('build','.git','results') for part in path.relative_to(root).parts))


def worker(args,cases):
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Code generation, execution and verification require Slurm')
    started=time.perf_counter();phases={}
    spec=cases[args.case];archive=(REPO/spec['archive']).resolve()
    if sha(archive/'manifest.json')!=spec['manifest_sha256']:raise ValueError('Archived case manifest changed')
    manifest=load(archive/'manifest.json');collection=archive/manifest['collections']['weak']
    samples=collection/('P'+str(spec['processes']))/'rep1/timer/samples'
    expected={row['path']:row for row in manifest['files']}
    verify_archived_file(archive,collection/'build-manifest.json',expected)
    binary=load(collection/'build-manifest.json')['binaries'][args.case]
    executable=Path(binary['path'])
    if sha(executable)!=binary['sha256']:raise ValueError('Application executable differs from collected version')
    data=verify_profile_directory(archive,samples,expected)
    original_sources=application_sources(executable,args.application_source)
    watched=[executable,*data,*original_sources]
    before={str(path):sha(path) for path in watched}
    output=args.output.resolve()
    if output.exists():raise ValueError('Refuse to overwrite a previous generated-code demonstration')
    if archive==output or archive in output.parents:raise ValueError('Output must be separate from the archived application')
    output.mkdir(parents=True)
    phases['input_validation_s']=time.perf_counter()-started
    bindings=dict(samples=str(samples),executable=str(executable))
    save(output/'application-inputs.json',dict(case=args.case,processes=spec['processes'],bindings=bindings,
        application_sources=[str(path) for path in original_sources],input_manifest_sha256=spec['manifest_sha256']))
    save(output/'bindings.json',bindings)
    workflow=load(HERE/'profile.workflow.json')
    from perflow.dataflow import compile_workflow
    stage=time.perf_counter();compiled=compile_workflow(workflow,bindings,output/'generated')
    phases['generation_s']=time.perf_counter()-stage
    source=output/'generated/generated_analysis.py'
    print('GENERATED_CODE='+str(source),flush=True)
    command=[sys.executable,str(source),'--output',str(output/'execution')]
    env=os.environ.copy();env['PYTHONPATH']=str(REPO/'python')+os.pathsep+env.get('PYTHONPATH','')
    save(output/'execution-command.json',dict(argv=command,application_executed=False))
    stage=time.perf_counter();subprocess.run(command,env=env,check=True)
    phases['generated_execution_s']=time.perf_counter()-stage
    result=load(output/'execution/results.json')['outputs']['analysis']
    execution=load(output/'execution/execution.json')
    if execution['generated_sha256']!=compiled['generated_sha256'] or not all(node['state']=='completed' for node in execution['nodes']):
        raise ValueError('Generated program did not complete the declared graph')
    # Independent invocation of the direct backend checks the abstraction,
    # rather than comparing a report to itself or reading a previous result.
    from perflow.analysis import profile
    stage=time.perf_counter();direct_profile=profile.load_profile(samples,str(executable))
    direct=dict(hotspots=profile.hotspots(direct_profile,10),balance=profile.balance(direct_profile,10.0))
    direct=json.loads(json.dumps(direct,allow_nan=False))
    save(output/'direct-backend.json',direct)
    if result['parts']!=direct:raise ValueError('Generated analysis differs from direct backend')
    phases['direct_backend_verification_s']=time.perf_counter()-stage
    after={str(path):sha(path) for path in watched}
    if before!=after:raise ValueError('Application code or profile input changed during analysis')
    phases['total_s']=time.perf_counter()-started
    checks=dict(generated_code_executed=True,all_nodes_completed=True,direct_backend_equal=True,
        application_executed=False,application_binary_unchanged=True,application_sources_unchanged=True if original_sources else None,
        profile_input_unchanged=True,cached_analysis_results_reused=False)
    record=dict(passed=True,case=args.case,job_id=os.environ['SLURM_JOB_ID'],checks=checks,
        generated_sha256=compiled['generated_sha256'],workflow_sha256=compiled['workflow_sha256'],
        nodes=execution['nodes'],edges=execution['edges'],phases=phases,
        application_sources_checked=len(original_sources),files_checked=len(before),input_sha256=before,
        scope='Source-level sampled occupancy analysis; not new sampling, application execution or absolute prediction-accuracy validation')
    save(output/'verification.json',record)
    from report_page import export
    export(output,record,result,workflow,source.read_text(encoding='utf-8'))
    save(output/'complete.json',record)
    print('PATTERN_VERIFIED='+str(output/'verification.json'),flush=True)
    print('PATTERN_REPORT='+str(output/'report.html'),flush=True)


def main():
    cases=load(HERE/'profile-cases.json')['cases']
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case',choices=tuple(cases),default='lulesh')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--application-source',type=Path)
    parser.add_argument('--detach',action='store_true')
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args()
    args.output=(args.output or REPO/'results/pattern/generated'/args.case/('run-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])).resolve()
    if args.worker:
        try:worker(args,cases)
        except Exception as error:
            if args.output.is_dir():save(args.output/'failed.json',dict(passed=False,error=str(error)))
            raise
        return
    if args.output.exists():parser.error('Output must be a new directory')
    logs=REPO/'results/pattern/logs';logs.mkdir(parents=True,exist_ok=True)
    command=['sbatch','--parsable','--job-name=pattern-'+args.case,'--output='+str(logs/'pattern-%j.out'),
        '--error='+str(logs/'pattern-%j.err'),str(HERE/'codegen.sbatch'),str(Path(__file__).resolve()),
        '--worker','--case',args.case,'--output',str(args.output)]
    if args.application_source:command+=['--application-source',str(args.application_source.resolve())]
    job=subprocess.check_output(command,cwd=REPO,text=True).strip().split(';')[0]
    log=logs/('pattern-'+job+'.out');print('SLURM_JOB_ID='+job+'\nLOG='+str(log)+'\nOUTPUT='+str(args.output),flush=True)
    if args.detach:return
    offset=0
    while True:
        if log.exists():
            with log.open(encoding='utf-8',errors='replace') as stream:
                stream.seek(offset);chunk=stream.read();offset=stream.tell()
            if chunk:print(chunk,end='',flush=True)
        if (args.output/'complete.json').exists():print('PATTERN_REPORT='+str(args.output/'report.html'),flush=True);return
        if (args.output/'failed.json').exists():raise RuntimeError('Generated analysis failed; raw stderr: '+str(log.with_suffix('.err')))
        state=subprocess.run(['squeue','-h','-j',job,'-o','%T'],text=True,capture_output=True)
        if not state.stdout.strip() and not (args.output/'complete.json').exists():raise RuntimeError('Slurm ended without completion; inspect '+str(log.with_suffix('.err')))
        time.sleep(2)


if __name__=='__main__':main()
