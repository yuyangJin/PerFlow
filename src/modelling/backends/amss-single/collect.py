"""AMSS collection helpers. Execute on an exclusive Slurm allocation only."""
import json
import os
import pathlib
import subprocess
import time
from prepare_case import generate
from pilot import runtime


def mpi(processes):
    return ['mpirun', '--stdin', 'none', '--mca', 'memory', '^patcher',
        '-x', 'UCX_MEM_EVENTS', '-x', 'UCX_MEM_MMAP_HOOK_MODE', '-x', 'LD_LIBRARY_PATH',
        '--map-by', 'core', '--bind-to', 'core', '--report-bindings', '-n', str(processes)]


def run(binary, directory, processes, steps, library=None, extra_env=None):
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('AMSS experiments require Slurm')
    directory = pathlib.Path(directory)
    if (directory / 'run.log').exists():
        raise ValueError('Refuse to overwrite a previous run: ' + str(directory))
    generate(directory, 32, steps)
    env = os.environ.copy()
    env.pop('LD_PRELOAD', None)
    env.update(UCX_MEM_EVENTS='n', UCX_MEM_MMAP_HOOK_MODE='none', OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')
    cmd = mpi(processes)
    if library:
        (directory / 'measurement').mkdir()
        cmd += ['-x', 'LD_PRELOAD=' + str(library), '-x', 'PERFLOW_OUTPUT_DIR=' + str(directory / 'measurement')]
    for name,value in (extra_env or {}).items():
        cmd += ['-x',name+'='+str(value)]
    cmd += [str(binary), 'case.input']
    start = time.perf_counter()
    with (directory / 'run.log').open('w') as log:
        result = subprocess.run(cmd, cwd=directory, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=180)
    wall = time.perf_counter() - start
    text = (directory / 'run.log').read_text()
    if result.returncode or 'Simulation is successfully done' not in text:
        raise RuntimeError(f'AMSS failed exit={result.returncode}:\n' + '\n'.join(text.splitlines()[-30:]))
    report = dict(processes=processes, steps=steps, cells=32, application_s=runtime(text),
                  launch_wall_s=wall, library=str(library) if library else None)
    (directory / 'run.json').write_text(json.dumps(report, indent=2) + '\n')
    print('AMSS_RUN', directory.name, json.dumps(report), flush=True)
    return report


def read_run(directory, counters=False):
    directory = pathlib.Path(directory)
    meta = json.loads((directory / 'run.json').read_text())
    paths = sorted((directory / 'measurement').glob('rank_*.json'))
    rows = sorted([json.loads(p.read_text()) for p in paths], key=lambda r:r['rank'])
    if [r['rank'] for r in rows] != list(range(meta['processes'])):
        raise ValueError('Incomplete AMSS rank set')
    for row in rows:
        if not row['valid'] or (counters and not row['counter_valid']):
            raise ValueError('Invalid AMSS communicator/request/counter coverage')
        if row['affinity_count'] != 1:
            raise ValueError('Each rank must use one physical CPU')
        if abs(row['region_s']-row['compute_s']-row['mpi_s']-row['observer_s']) > 1e-6:
            raise ValueError('AMSS timing partition does not conserve elapsed time')
    if len({r['cpu'] for r in rows}) != len(rows) or len({r['host'] for r in rows}) != 1:
        raise ValueError('Expected distinct physical cores on one node')
    return dict(directory=str(directory), metadata=meta, ranks=rows)


def train(root, build_job, output):
    root, output = pathlib.Path(root), pathlib.Path(output)
    output.mkdir(parents=True, exist_ok=True)
    binary = root / 'amss-results' / str(build_job) / 'bin/ABE'
    checks = []
    for steps in (12, 24):
        baseline = run(binary, output / f'baseline_{steps}', 8, steps)
        trace = run(binary, output / f'trace_{steps}', 8, steps, output / 'bin/trace.so')
        reference = run(binary, output / f'reference_{steps}', 8, steps, output / 'bin/reference.so')
        checks.append(dict(steps=steps, trace_overhead_pct=100*(trace['application_s']/baseline['application_s']-1),
            reference_overhead_pct=100*(reference['application_s']/baseline['application_s']-1)))
        read_run(output / f'trace_{steps}', True)
        read_run(output / f'reference_{steps}')
    (output / 'measurement-overhead.json').write_text(json.dumps(checks, indent=2) + '\n')
    sizes = sorted({e['bytes'] for steps in (12,24) for r in read_run(output/f'trace_{steps}',True)['ranks']
                    for e in r['events'] if e['function'] in ('Isend','Irecv','Send','Recv')})
    env = os.environ.copy()
    env.update(UCX_MEM_EVENTS='n', UCX_MEM_MMAP_HOOK_MODE='none')
    with (output/'mpi-costs.json').open('w') as log, (output/'mpi-costs.err').open('w') as err:
        subprocess.run(mpi(8)+[str(output/'bin/mpi_costs')]+[str(s) for s in sizes], env=env,
                       stdout=log, stderr=err, check=True, timeout=180)


if __name__ == '__main__':
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument('--root',required=True);p.add_argument('--build-job',required=True);p.add_argument('--output',required=True)
    a=p.parse_args();train(a.root,a.build_job,a.output)
