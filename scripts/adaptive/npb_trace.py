"""Collect one verified NPB-MPI case and generate its offline sampling report."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from run_case import digest, save
from trace_demo import POLICIES, ROOT, SETTINGS, check_rank_files
from trace_pies import report

CLASSES = {'cg': 'B', 'bt': 'A', 'ft': 'C', 'mg': 'C', 'lu': 'A'}





def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('benchmark', choices=CLASSES)
    parser.add_argument('bin_dir', type=Path)
    parser.add_argument('--policy', choices=POLICIES, help='NPB sampling policy (new collections default to fast2)')
    parser.add_argument('--analyze-job', type=int, help='Analyze the four saved runs of this collection')
    args = parser.parse_args()
    job = os.environ['SLURM_JOB_ID']
    if not args.analyze_job and (int(os.environ['SLURM_NNODES']) != 1 or int(os.environ['SLURM_NTASKS']) != 16):
        raise ValueError('Expected one node with 16 MPI ranks')
    name = args.benchmark
    size = CLASSES[name]
    binary = (args.bin_dir / f'{name}.{size}.x').resolve(strict=True)
    directory = ROOT / 'results/adaptive/npb' / name / str(args.analyze_job or job)
    policy = args.policy or 'fast2'
    if args.analyze_job:
        saved = directory / 'summary.json'
        if saved.exists():
            policy = json.loads(saved.read_text()).get('policy', 'original')
            if args.policy and args.policy != policy:
                parser.error('Requested policy differs from the original collection')
        elif not args.policy:
            parser.error('Pass the original --policy for a collection without summary.json')
    if not args.analyze_job:
        directory.mkdir(parents=True, exist_ok=False)
    runtime = ROOT / 'build/adaptive-demo'
    library = runtime / 'lib/libperflow_mpi_adaptive_sampler.so'
    settings = dict(SETTINGS, PERFLOW_SAMPLING_FREQ='10000', PERFLOW_TIMER_TIMELINE='0',
                    PERFLOW_VERIFY_UNWIND='0')
    fixed = dict(settings, PERFLOW_TIMER_ADAPTIVE='0', PERFLOW_TIMER_JITTER='0')
    settings.update(POLICIES[policy])
    modes = {'adaptive': settings, 'fixed': fixed}
    env = {k:v for k,v in os.environ.items() if not k.startswith('PERFLOW_TIMER_') and k != 'LD_PRELOAD'}
    env.update(OMP_NUM_THREADS='1', UCX_MEM_EVENTS='n', UCX_MEM_MMAP_HOOK_MODE='none')
    summary = dict(configuration=dict(app='NPB ' + name.upper() + ' Class ' + size, nodes=1, processes=16),
                   policy=policy, settings=settings, library_sha256=digest(library), binary=str(binary), binary_sha256=digest(binary),
                   runs={})
    for mode in ('warmup','baseline','fixed','adaptive'):
        work = directory / mode
        if not args.analyze_job:
            work.mkdir()
        launch = ['mpirun','--stdin','none','--mca','memory','^patcher','--map-by','core','--bind-to','core',
                  '--nooversubscribe','--report-bindings','-np','16']
        opts = modes.get(mode,{})
        for key in ['LD_LIBRARY_PATH','OMP_NUM_THREADS','UCX_MEM_EVENTS','UCX_MEM_MMAP_HOOK_MODE',*opts]:
            launch.extend(['-x',key])
        if opts:
            launch.extend([str(runtime/'bin/perflow-record'),'--library',str(library),'--output',str(work/'samples'),'--'])
        launch.append(str(binary))
        if not args.analyze_job:
            with (work/'run.log').open('w') as f:
                subprocess.run(launch,cwd=work,env=dict(env,**opts),stdout=f,stderr=subprocess.STDOUT,check=True,timeout=600)
        log = (work/'run.log').read_text()
        bindings = re.findall(r'^\[([^:\]]+):\d+\] MCW rank (\d+) bound to ',log,re.M)
        nodes = {host for host, _ in bindings}
        if len(nodes) != 1 or {int(rank) for _,rank in bindings} != set(range(16)):
            raise ValueError(f'{mode}: incomplete single-node binding record')
        node = next(iter(nodes))
        if summary.setdefault('node', node) != node:
            raise ValueError('Collection used different nodes')
        for field, expected in [('Verification','SUCCESSFUL'),('Class',size),('Total processes','16'),('Active procs','16')]:
            if not re.search(r'^\s*'+field+r'\s*=\s*'+expected+r'\s*$',log,re.M):
                raise ValueError(f'{mode}: unexpected {field}, see {work}/run.log')
        seconds = float(re.search(r'Time in seconds\s*=\s*([\d.]+)',log)[1])
        if seconds <= 0:
            raise ValueError('Invalid NPB benchmark time')
        summary['runs'][mode] = dict(application_s=seconds,command=launch,settings=opts)
        if opts:
            checks = check_rank_files(work/'samples',16,False,mode,10000,retain_partial_stacks=True,
                                      min_frequency=float(opts['PERFLOW_TIMER_MIN_FREQ']))
            summary['runs'][mode]['truncated_snapshots'] = sum(row['truncated_snapshots'] for row in checks)
            summary['runs'][mode]['unwind_errors'] = sum(row['unwind_errors'] for row in checks)
            save(work/'rank-checks.json',checks)
        print(mode, seconds, flush=True)
    save(directory/'summary.json',summary)
    (directory/'sampling-pies.html').write_text(report(directory),encoding='utf8')
    print('REPORT='+str(directory/'sampling-pies.html'))


if __name__ == '__main__':
    main()
