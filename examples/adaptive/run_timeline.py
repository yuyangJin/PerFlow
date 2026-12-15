"""One LULESH 8-rank diagnostic: baseline, fixed/adaptive timestamped data."""
import json
import os
import pathlib
import shutil
import subprocess
import time

import run_case as runner


def main():
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Slurm required')
    root = pathlib.Path(os.environ['PERFLOW_REPO_ROOT'])
    case = runner.CASES['lulesh-single']
    out = runner.results_root(root)/'timeline/lulesh-single'/os.environ['SLURM_JOB_ID']
    out.mkdir(parents=True,exist_ok=False)
    record,library,binary = runner.paths(root,case)
    scripts = root/'examples/adaptive'
    subprocess.run(['c++','-O2','-std=c++17','-I'+str(root/'include'),str(scripts/'replay_timer.cpp'),'-o',str(out/'replay-timer')],check=True)
    shutil.copy2(library,out/library.name)
    shutil.copy2(root/'src/sampler/mpi_sampler_adaptive.cpp',out/'sampler-source.cpp')
    shutil.copy2(root/'include/sampling/adaptive_timer.h',out/'adaptive_timer.h')
    shutil.copy2(scripts/'replay_timer.cpp',out/'replay_timer.cpp')
    library = out/library.name
    hosts = subprocess.check_output(['scontrol','show','hostnames',os.environ['SLURM_JOB_NODELIST']],text=True).split()
    if len(hosts)!=1:
        raise ValueError('One node required')
    protocol = dict(case='lulesh-single',configuration=case,repository=str(root),binary=str(binary),
        binary_sha256=runner.digest(binary),library=str(library),library_sha256=runner.digest(library),
        sampler_source_sha256=runner.digest(out/'sampler-source.cpp'),
        controller_sha256=runner.digest(out/'adaptive_timer.h'),replayer_sha256=runner.digest(scripts/'replay_timer.cpp'),
        replay_settings=runner.SETTINGS,seed=17,grid_ns=1000000,reconstruction='Causal previous-sample hold',
        comparison='Replay the production controller on the same fixed-rate execution. Deadlines snap forward to available reference samples.',
        scope='Diagnostic function-state reconstruction; neither unobserved execution truth nor independently aligned wall-clock traces.')
    runner.save(out/'protocol.json',protocol)
    subprocess.run(['scontrol','write','batch_script',os.environ['SLURM_JOB_ID'],str(out/'submitted.sbatch')],check=True)
    with (out/'slurm-job.txt').open('w') as file:
        subprocess.run(['scontrol','show','job','-dd',os.environ['SLURM_JOB_ID']],stdout=file,check=True)
    launch = ['mpirun','--stdin','none','--mca','memory','^patcher','--map-by','core','--bind-to','core','--report-bindings',
        '-x','UCX_MEM_EVENTS','-x','UCX_MEM_MMAP_HOOK_MODE','-x','LD_LIBRARY_PATH',
        '-x','OMP_NUM_THREADS','-x','OPENBLAS_NUM_THREADS','-n','8']
    reports = {}
    for mode in ('warmup','baseline','fixed','adaptive'):
        directory = out/mode
        directory.mkdir()
        command = launch.copy()
        env = {k:v for k,v in os.environ.items() if not k.startswith(('PERFLOW_TIMER_','PERFLOW_COMM_')) and k not in ('LD_PRELOAD','PERFLOW_OUTPUT_DIR','PERFLOW_SAMPLING_FREQ')}
        env.update(UCX_MEM_EVENTS='n',UCX_MEM_MMAP_HOOK_MODE='none',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1')
        settings = {}
        local = pathlib.Path('/tmp')/('perflow-timeline-'+os.environ['SLURM_JOB_ID'])/mode
        if mode in ('fixed','adaptive'):
            settings = dict(runner.SETTINGS,PERFLOW_TIMER_TIMELINE='1')
            if mode=='fixed':
                settings.update(PERFLOW_TIMER_ADAPTIVE='0',PERFLOW_TIMER_JITTER='0',PERFLOW_TIMER_OVERHEAD_BUDGET='0')
            env.update(settings)
            for key in settings:
                command += ['-x',key]
            command += [str(record),'--library',str(library),'--output',str(local),'--']
        command += [str(binary),'-s','30','-i','300']
        started = time.perf_counter()
        try:
            with (directory/'run.log').open('w') as file:
                completed = subprocess.run(command,env=env,cwd=directory,stdout=file,stderr=subprocess.STDOUT,timeout=180)
        except subprocess.TimeoutExpired:
            runner.save(directory/'run.json',dict(mode=mode,status='timeout',command=command,timeout_s=180))
            raise
        report = dict(mode=mode,command=command,settings=settings,exit_code=completed.returncode,launch_wall_s=time.perf_counter()-started)
        runner.save(directory/'run.json',report)
        if completed.returncode:
            raise RuntimeError('Application failed; see '+str(directory/'run.log'))
        report['application_s'] = runner.runtime(case,directory/'run.log')
        if settings:
            report['application_overhead_pct'] = 100*(report['application_s']/reports['baseline']['application_s']-1)
            runner.save(directory/'run.json',report)
            # Inspect timing first; timeline export is outside the native region.
            print(json.dumps(report),flush=True)
            runner.stage(scripts,case,'archive',local,None,directory/'rank-archives')
            runner.unpack(directory/'rank-archives',directory/'samples',8,[hosts[0].split('.')[0]])
        runner.save(directory/'run.json',report)
        reports[mode] = report
    runner.save(out/'runs.json',reports)
    subprocess.run(['python3',str(scripts/'analyze_timeline.py'),str(out)],check=True)
    print('TIMELINE_COMPARISON_COMPLETE '+str(out),flush=True)


if __name__=='__main__':
    main()
