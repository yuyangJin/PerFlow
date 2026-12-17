"""Third-party acceptance: --case -> sealed raw inputs -> fresh analysis -> audited HTML."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
ENTRY = Path(__file__).resolve()
REPO = ENTRY.parents[2]
ANALYSIS_DIR = REPO / 'src' / 'analysis'
sys.path.insert(0, str(ANALYSIS_DIR))

from acceptance_archive import load, save, sha, validate


def analyze_case(case,archive,output,workers=16,expected_sha=None):
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Acceptance analysis requires Slurm')
    archive=Path(archive).resolve();output=Path(output).resolve()
    if output==archive or archive in output.parents:raise ValueError('Output must be outside the read-only archive')
    if output.exists():raise ValueError('Refuse to overwrite previous acceptance output')
    started=time.perf_counter()
    manifest,manifest_sha=validate(archive,case,expected_sha)
    phases=dict(archive_validation_s=time.perf_counter()-started)
    output.mkdir(parents=True)
    cpus=sorted(os.sched_getaffinity(0))[:workers] if hasattr(os,'sched_getaffinity') else []
    if cpus:os.sched_setaffinity(0,cpus)
    parallel=min(2,len(cpus) or workers)
    def run(mode,index):
        if cpus:os.sched_setaffinity(0,cpus[index::parallel])
        from report import analyze
        print(f'REANALYSIS_START {case} {mode}',flush=True)
        result=analyze(archive/manifest['collections'][mode],output=output/mode,
            post=archive/manifest['post'],archived_calibration=True,point_reports=None)
        calls=result['postprocessor_invocations']
        if result['reused_point_analysis'] or len(calls)!=len(result['scales'])+1:
            raise ValueError('Acceptance requires freshly executing every point and complete scalability analysis')
        if any(command[0]!=str(archive/manifest['post']) for command in calls):
            raise ValueError('Unexpected executable during trace analysis')
        print(f'REANALYSIS_DONE {case} {mode} POST_CALLS={len(calls)}',flush=True)
        return result
    stage=time.perf_counter()
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        futures=[pool.submit(run,mode,index%parallel) for index,mode in enumerate(('strong','weak'))]
        reports=[future.result() for future in futures]
    phases['fresh_analysis_s']=time.perf_counter()-stage
    bundle=dict(schema=1,kind='strong_weak_bottleneck_bundle',applications=reports,
        independent_applications=1,five_application_coverage=False,strong_weak_coverage=True,
        job_id=os.environ['SLURM_JOB_ID'],case=case,
        input_archive=dict(path=str(archive),manifest_sha256=manifest_sha),
        acceptance=dict(fresh_analysis=True,cached_results_reused=False,application_executed=False,collector_executed=False))
    save(output/'bottlenecks.json',bundle)
    from verify import verify
    stage=time.perf_counter();audit=verify(output/'bottlenecks.json',output/'audit.json',expected_apps={case},verbose=False)
    phases['raw_evidence_audit_s']=time.perf_counter()-stage
    stage=time.perf_counter();validate(archive,case,manifest_sha)
    phases['archive_recheck_s']=time.perf_counter()-stage
    stage=time.perf_counter()
    from original_viewer import export_report
    export_report(output,bundle)
    sources=[]
    paths=[ENTRY,*ANALYSIS_DIR.glob('*.py'),*ANALYSIS_DIR.glob('*.json'),*ANALYSIS_DIR.glob('*.sbatch'),
           REPO/'python/perflow/analysis/bottlenecks.py',*list((REPO/'web_viewer').glob('*'))]
    for path in paths:
        if path.is_file():
            relative=path.relative_to(REPO);target=output/'source-snapshot'/relative
            target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,target)
            sources.append(dict(path=str(relative),sha256=sha(target)))
    phases['report_and_source_export_s']=time.perf_counter()-stage
    phases['total_s']=time.perf_counter()-started
    save(output/'timing.json',dict(phases=phases,scope='Slurm worker entry to archive validation, fresh strong/weak analysis, audit and export; queue time excluded'))
    record=dict(passed=audit['passed'],case=case,job_id=os.environ['SLURM_JOB_ID'],
        input_archive=str(archive),input_manifest_sha256=manifest_sha,archive_unchanged=True,
        application_executed=False,collector_executed=False,cached_results_reused=False,
        postprocessor_invocations=sum(len(row['postprocessor_invocations']) for row in reports),
        post_sha256=sha(archive/manifest['post']),sources=sources,report=str(output/'report.html'),phases=phases)
    save(output/'analysis-run.json',record)
    save(output/'acceptance-complete.json',record)
    print('TIMING',json.dumps(phases),flush=True)
    print('ANALYSIS_ACCEPTANCE_READY='+str(output/'report.html'),flush=True)
    return record


def watch(job,log,output):
    offset=0;ready_seen=False
    while True:
        if log.exists():
            with log.open('r',encoding='utf-8',errors='replace') as stream:
                stream.seek(offset);chunk=stream.read();offset=stream.tell()
            if chunk:
                print(chunk,end='',flush=True)
                ready_seen=ready_seen or 'ANALYSIS_ACCEPTANCE_READY=' in chunk
        complete=output/'acceptance-complete.json';failed=output/'acceptance-failed.json'
        if complete.exists():
            result=load(complete)
            if result['passed'] and result['job_id']==job:
                if not ready_seen:print('ANALYSIS_ACCEPTANCE_READY='+result['report'],flush=True)
                return
            raise RuntimeError('Acceptance completion marker does not match this job')
        if failed.exists():raise RuntimeError('Acceptance failed; raw error: '+str(log.with_suffix('.err')))
        status=subprocess.run(['squeue','-h','-j',job,'-o','%T'],text=True,capture_output=True)
        if not status.stdout.strip():
            # Completion marker can precede the final log flush by a few milliseconds.
            if complete.exists():continue
            raise RuntimeError('Slurm job ended without acceptance completion; inspect '+str(log.with_suffix('.err')))
        time.sleep(2)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    catalog=load(ANALYSIS_DIR/'cases.json')['cases']
    parser.add_argument('--case',choices=tuple(catalog),required=True)
    parser.add_argument('--archive',type=Path,help='Alternate sealed input archive directory')
    parser.add_argument('--output',type=Path,help='New acceptance output directory')
    parser.add_argument('--workers',type=int,default=16)
    parser.add_argument('--detach',action='store_true',help='Submit and return without following logs')
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.workers<1:parser.error('Positive workers required')
    spec=catalog[args.case]
    archive=(args.archive or REPO/spec['archive']).resolve()
    output=(args.output or REPO/'examples/analysis/outputs'/args.case/('analysis-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])).resolve()
    if not (archive/'manifest.json').is_file():parser.error('Prepared archive unavailable: '+str(archive))
    if output==archive or archive in output.parents:parser.error('Output must be outside the input archive')
    if output.exists():parser.error('Output directory already exists')
    if args.worker:
        try:analyze_case(args.case,archive,output,args.workers,spec.get('manifest_sha256') if not args.archive else None)
        except Exception as error:
            if not output.exists():output.mkdir(parents=True)
            save(output/'acceptance-failed.json',dict(passed=False,case=args.case,error=str(error),job_id=os.environ.get('SLURM_JOB_ID')))
            raise
        return
    module_spec=importlib.util.spec_from_file_location('prepare_cli',ANALYSIS_DIR/'00_prepare.py')
    module=importlib.util.module_from_spec(module_spec);module_spec.loader.exec_module(module)
    values=['--worker','--case',args.case,'--output',output,'--workers',args.workers]
    if args.archive:values+=['--archive',archive]
    job=module.submit('accept-'+args.case,ENTRY,values,cores=args.workers,job_script=ANALYSIS_DIR/'acceptance.sbatch')
    print('OUTPUT='+str(output),flush=True)
    if not args.detach:
        try:watch(job,REPO/'results/analysis/logs'/('accept-'+args.case+'-'+job+'.out'),output)
        except KeyboardInterrupt:print('\nLog following stopped; Slurm job '+job+' continues.',flush=True)


if __name__=='__main__':main()
