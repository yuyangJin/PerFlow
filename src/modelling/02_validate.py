"""Stage 2: verify the freeze -> fresh target -> independent report/visuals."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics as st
import subprocess
import sys
import time
from demo_common import HERE,ROOT,read,save,sha,utc,verify_freeze,activate_backend,environment,hosts_file,mpi,submit,output_directory


def native_runtime(app,text,steps):
    if app=='lulesh':
        match=re.search(r'Grind time[^\n]*\(\s*([\deE.+-]+)\s+overall\)',text)
        iterations=re.search(r'Iteration count\s*=\s*(\d+)',text)
        if not iterations or int(iterations[1])!=steps:raise ValueError('Wrong LULESH iteration count')
    else:
        match=re.search(r'This run used\s+([\deE.+-]+)\s+seconds',text)
        iterations=re.findall(r'Timestep\s*#\s*(\d+)',text)
        if not iterations or max(map(int,iterations))!=steps or 'Simulation is successfully done' not in text:raise ValueError('AMSS did not finish')
    if not match or not math.isfinite(float(match[1])) or float(match[1])<=0:raise ValueError('Native runtime missing')
    return float(match[1])


def node_directories(configuration,local,shared,action):
    subprocess.run(['srun','--overlap','--nodes='+str(configuration['nodes']),'--ntasks='+str(configuration['nodes']),
        '--ntasks-per-node=1','python3',str(HERE/'node_stage.py'),action,'--local',str(local),'--shared',str(shared)],check=True,timeout=180)
    if action=='archive':
        import tarfile
        for archive in shared.glob('*.tar.gz'):
            with tarfile.open(archive) as stream:
                for member in stream:
                    if not member.isfile() or Path(member.name).name!=member.name:raise ValueError('Unsafe node export')
                    target=shared/member.name
                    if target.exists():raise ValueError('Duplicate rank export')
                    with target.open('wb') as file:shutil.copyfileobj(stream.extractfile(member),file)


def run_target(case,configuration,inputs,output,hostfile,rep,mode):
    directory=output/f'rep{rep}'/mode;directory.mkdir(parents=True,exist_ok=False)
    app=configuration['application'];steps=configuration['target_steps'];processes=configuration['processes']
    env=environment();command=mpi(processes,hostfile,configuration['nodes'])
    for key in ('UCX_MEM_EVENTS','UCX_MEM_MMAP_HOOK_MODE','OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','LD_LIBRARY_PATH'):
        if key in env:command+=['-x',key]
    if case=='amss-multi':
        command+=['-x','UCX_TLS=dc_x,sm,self','-x','UCX_NET_DEVICES=ibp129s0:1']
        if configuration.get('endpoint_warmup'):raise ValueError('This archive does not provide symmetric baseline endpoint warmup')
    if app=='amss':
        from prepare_case import generate
        generate(directory,configuration['size'],steps)
        numeric=Path('/tmp')/('md'+os.environ['SLURM_JOB_ID']+str(rep)+mode[0])
        if len(str(numeric))>20:raise ValueError('AMSS short output path too long')
        node_directories(configuration,numeric,directory/'numeric', 'init')
        path=directory/'case.input';path.write_text(path.read_text().replace('ABE::output dir = output','ABE::output dir = '+str(numeric)))
        arguments=['case.input']
    else:arguments=['-s',str(configuration['size']),'-i',str(steps)]
    measurement=directory/'measurement'
    if mode!='baseline':
        local=Path('/tmp')/('perflow-model-demo-'+os.environ['SLURM_JOB_ID'])/f'rep{rep}'/mode
        node_directories(configuration,local,measurement,'init')
        command+=['-x','LD_PRELOAD='+str(inputs/'assets'/f'{mode}.so'),'-x','PERFLOW_OUTPUT_DIR='+str(local)]
        if case=='lulesh-single' and mode=='trace':
            for key,value in dict(PERFLOW_COMM_WORK='1',PERFLOW_COMM_WORK_TRACE='1',PERFLOW_COMM_WORK_REGION='wtime_pair',
                PERFLOW_COMM_ADAPTIVE='0',PERFLOW_COMM_INIT_PROB='1',PERFLOW_COMM_CONTEXT='full',PERFLOW_COMM_FP_CACHE='1',PERFLOW_COMM_FP_VERIFY='0').items():
                command+=['-x',key+'='+value]
    command+=[str(inputs/'assets/application')]+arguments
    record=dict(mode=mode,repetition=rep,steps=steps,processes=processes,command=command,started_utc=utc())
    save(directory/'run.json',record);print('VALIDATION_RUN_START',rep,mode,flush=True)
    started=time.monotonic()
    try:
        with (directory/'run.log').open('w') as log:
            done=subprocess.run(command,cwd=directory,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=900)
    except subprocess.TimeoutExpired:
        record.update(status='timeout',launch_wall_s=time.monotonic()-started);save(directory/'run.json',record);raise
    record.update(exit_code=done.returncode,launch_wall_s=time.monotonic()-started)
    save(directory/'run.json',record)
    if done.returncode:raise RuntimeError('Target failed; see '+str(directory/'run.log'))
    record['application_s']=native_runtime(app,(directory/'run.log').read_text(),steps)
    save(directory/'run.json',record)
    rows=[]
    if mode!='baseline':
        node_directories(configuration,local,measurement,'archive')
        pattern='native_rank_*.partition.json' if case=='lulesh-single' and mode=='reference' else 'rank_*.json'
        rows=sorted((read(path) for path in measurement.glob(pattern)),key=lambda row:row['rank'])
        if case=='lulesh-single' and mode=='trace':
            # Native work traces use a separate JSON/CSV representation.
            from perflow.analysis.work_model import load_run
            from accelerator.prediction_acceleration import pause_cyclic_gc
            wrapper=directory/'native-work';wrapper.mkdir();(wrapper/'samples').symlink_to(measurement,target_is_directory=True)
            with pause_cyclic_gc():
                raw=load_run(wrapper)['rows']
            rows=[dict(rank=row['rank'],host=row['placement']['host'],cpu=row['placement']['cpu'],affinity_count=row['placement']['affinity_count'],
                valid=row['valid'],compute_s=row['compute']['wall_s'],mpi_s=row['communication']['wall_s'],observer_s=row['observer_s'],region_s=row['region_s']) for row in raw]
        if [row['rank'] for row in rows]!=list(range(processes)):raise ValueError('Incomplete rank coverage')
        if len({(row['host'],row['cpu']) for row in rows})!=processes or len({row['host'] for row in rows})!=configuration['nodes']:raise ValueError('Invalid placement')
        for row in rows:
            if not row['valid'] or row['affinity_count']!=1:raise ValueError('Invalid observer/rank binding')
            if abs(row['region_s']-row['compute_s']-row['mpi_s']-row.get('observer_s',0))>1e-5:raise ValueError('Partition conservation failed')
            if mode=='trace' and 'counter_valid' in row and not row['counter_valid']:raise ValueError('Invalid work counter')
    print('VALIDATION_RUN_DONE',rep,mode,record['application_s'],flush=True)
    return record,rows


def main():
    started=time.monotonic()
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--model',type=Path,required=True)
    parser.add_argument('--repetitions',type=int,default=3);parser.add_argument('--nodelist');parser.add_argument('--detach',action='store_true')
    parser.add_argument('--no-timeline',action='store_true',help='Produce numeric visual report without optional Timeline capture')
    parser.add_argument('--existing-target',type=Path,help='Diagnostic replay only; never counts as fresh prospective acceptance')
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS);args=parser.parse_args()
    if args.repetitions<1:parser.error('Positive repetition count required')
    args.model=args.model.resolve();frozen=read(args.model/'freeze.json');case=frozen['case'];configuration=frozen['configuration']
    if not args.worker:return submit('validate',args,case,configuration)
    frozen=verify_freeze(args.model);activate_backend(case,args.model)
    output=output_directory('validate',case);summary=read(args.model/'prediction-summary.json');inputs=args.model/'inputs'
    hosts,hostfile=hosts_file(output,configuration['processes'],configuration['nodes'])
    save(output/'prospective.json',dict(validation_started_utc=utc(),freeze_sha256=sha(args.model/'freeze.json'),
        target_started_after_freeze=args.existing_target is None,model=str(args.model),hosts=hosts))
    checks=[];timeline_measurements=[]
    for rep in range(1,args.repetitions+1):
        if args.existing_target:
            directory=args.existing_target/f'rep{rep}'
            legacy_native=case=='lulesh-single' and (directory/'baseline.log').exists()
            if legacy_native:
                baseline=dict(application_s=native_runtime('lulesh',(directory/'baseline.log').read_text(),configuration['target_steps']),
                    steps=configuration['target_steps'],source_log=str(directory/'baseline.log'),source_sha256=sha(directory/'baseline.log'))
                reference=dict(application_s=native_runtime('lulesh',(directory/'native.log').read_text(),configuration['target_steps']),
                    steps=configuration['target_steps'],source_log=str(directory/'native.log'),source_sha256=sha(directory/'native.log'))
                measurement=directory/'native'
            else:
                baseline=read(directory/'baseline/run.json');reference=read(directory/'reference/run.json')
                measurement=directory/'reference/measurement'
            pattern='native_rank_*.partition.json' if case=='lulesh-single' else 'rank_*.json'
            rows=sorted((read(path) for path in measurement.glob(pattern)),key=lambda row:row['rank'])
            if [row['rank'] for row in rows]!=list(range(configuration['processes'])):raise ValueError('Existing target rank coverage invalid')
            if reference.get('steps',configuration['target_steps'])!=configuration['target_steps']:raise ValueError('Existing target step count mismatch')
            for row in rows:
                if not row['valid'] or row['affinity_count']!=1 or abs(row['region_s']-row['compute_s']-row['mpi_s']-row.get('observer_s',0))>1e-5:
                    raise ValueError('Existing reference quality/partition invalid')
            trace=read(directory/'trace/run.json') if (directory/'trace/run.json').exists() else None
            trace_rows=sorted((read(path) for path in (directory/'trace/measurement').glob('rank_*.json')),key=lambda row:row['rank']) if trace else []
            for record in (baseline,reference,trace):
                if record is not None and 'launch_wall_s' not in record and 'launch_s' in record:
                    record['launch_wall_s']=record['launch_s']
        else:
            baseline,_=run_target(case,configuration,inputs,output,hostfile,rep,'baseline')
            reference,rows=run_target(case,configuration,inputs,output,hostfile,rep,'reference')
            trace,trace_rows=run_target(case,configuration,inputs,output,hostfile,rep,'trace') if rep==1 else (None,[])
        observed=dict(compute=st.fmean(row['compute_s'] for row in rows),mpi=st.fmean(row['mpi_s'] for row in rows),program=baseline['application_s'])
        errors={metric:100*(summary['metrics'][metric]/actual-1) if actual else None for metric,actual in observed.items()}
        reference_overhead=100*(reference['application_s']/baseline['application_s']-1)
        rank_details=[]
        for rank,row in enumerate(rows):
            rank_details.append(dict(rank=rank,observed=dict(compute=row['compute_s'],mpi=row['mpi_s'],total=row['compute_s']+row['mpi_s']),
                predicted=dict(compute=summary['ranks']['compute'][rank],mpi=summary['ranks']['mpi'][rank],
                    total=summary['ranks']['compute'][rank]+summary['ranks']['mpi'][rank])))
        result=dict(repetition=rep,baseline=baseline,reference=reference,trace=trace,observed=observed,predicted=summary['metrics'],
            error_pct=errors,reference_overhead_pct=reference_overhead,reference_quality_passed=abs(reference_overhead)<=5,
            time_accuracy_passed=all(value is not None and abs(value)<=configuration['error_limit_pct'] for value in errors.values()),ranks=rank_details)
        checks.append(result);save(output/'validation-progress.json',checks)
        if trace_rows:timeline_measurements.append(dict(repetition=rep,baseline=baseline,reference=reference,trace=trace,rows=trace_rows))
        print('VALIDATION_RESULT',rep,json.dumps(dict(error_pct=errors,reference_overhead_pct=reference_overhead)),flush=True)
    verify_freeze(args.model)
    report=dict(case=case,configuration=configuration,model=str(args.model),freeze_sha256=sha(args.model/'freeze.json'),
        fresh_prospective_validation=args.existing_target is None,repetitions=checks,model_timing=read(args.model/'timing.json'),
        validation_and_export_s=time.monotonic()-started,
        passed=args.existing_target is None and all(row['reference_quality_passed'] and row['time_accuracy_passed'] for row in checks),
        limits=['Program prediction is compared with the unprofiled native application region; compute/MPI use independent reference partitions.',
            'Full trace is diagnostic and is recorded for repetition 1 only. All reference repetitions are reported.'])
    if case=='amss-multi':report['limits'].append('Prediction method: '+configuration.get('prediction_method','mpi')+'; rounds: '+str(configuration.get('draws',3)))
    if not args.no_timeline and case in ('amss-single','lulesh-multi'):
        from export_comparison import export_comparison
        export_comparison(args.model,output,frozen,summary,timeline_measurements)
        report['timeline']='viewer/model-timeline.html'
    else:report['timeline_unavailable_reason']='No per-event Timeline export for this backend, or disabled by --no-timeline; numeric report covers all ranks.'
    report['validation_and_export_s']=time.monotonic()-started
    save(output/'report.json',report)
    from render_report import render_report
    render_report(report,output/'report.html')
    print('VALIDATION_PASS='+str(report['passed'])+'\nREPORT='+str(output/'report.html'),flush=True)
    print('All repetitions retained; metric failure remains in report even when the script executes successfully.',flush=True)


if __name__=='__main__':main()
