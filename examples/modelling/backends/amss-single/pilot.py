"""Paired AMSS-NCKU baseline/adaptive integration run on a Slurm allocation."""
import argparse
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
import time

from prepare_case import generate


def runtime(text):
    match = re.search(r'This run used\s+([\deE.+-]+)\s+seconds', text)
    if not match:
        raise ValueError('AMSS native runtime marker missing')
    return float(match[1])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', required=True)
    parser.add_argument('--build-job', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    root = pathlib.Path(args.root)
    out = pathlib.Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    binary = root / 'amss-results' / args.build_job / 'bin/ABE'
    library = root / 'build/final-delivery-v1/lib/libperflow_mpi_adaptive_sampler.so'
    protocol = dict(frozen_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        purpose='First AMSS integration pair; not a repeated statistical acceptance',
        processes=8, cells=32, steps=12, order=['baseline', 'adaptive'],
        runtime_definition='Application This run used marker; sampler export excluded',
        launch_wall_also_reported=True, adaptive_hz=1000, minimum_hz=125, overhead_budget_pct=2)
    (out / 'protocol.json').write_text(json.dumps(protocol, indent=2) + '\n')
    env = os.environ.copy()
    env.update(UCX_MEM_EVENTS='n', UCX_MEM_MMAP_HOOK_MODE='none', OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')
    env.pop('LD_PRELOAD', None)
    mpi = ['mpirun', '--stdin', 'none', '--mca', 'memory', '^patcher', '-x', 'UCX_MEM_EVENTS', '-x', 'UCX_MEM_MMAP_HOOK_MODE',
        '-x', 'LD_LIBRARY_PATH', '--map-by', 'core', '--bind-to', 'core', '--report-bindings', '-n', '8']
    results = {}
    for mode in ('baseline', 'adaptive'):
        directory = out / mode
        generate(directory, 32, 12)
        command = list(mpi)
        if mode == 'adaptive':
            samples = directory / 'samples'
            samples.mkdir()
            values = dict(LD_PRELOAD=str(library), PERFLOW_OUTPUT_DIR=str(samples), PERFLOW_SAMPLING_FREQ='1000',
                PERFLOW_TIMER_ADAPTIVE='1', PERFLOW_TIMER_JITTER='.1', PERFLOW_TIMER_WINDOW='64',
                PERFLOW_TIMER_STABLE_N='1', PERFLOW_TIMER_STABLE_DIST='.35', PERFLOW_TIMER_CHANGE_DIST='.65',
                PERFLOW_TIMER_MIN_FREQ='125', PERFLOW_TIMER_NOVEL_N='4', PERFLOW_TIMER_OVERHEAD_BUDGET='2',
                PERFLOW_TIMER_SEED='17', PERFLOW_TIMER_LOG='1')
            for name, value in values.items():
                command += ['-x', name + '=' + value]
        command += [str(binary), 'case.input']
        start = time.perf_counter()
        with (directory / 'run.log').open('w') as log:
            result = subprocess.run(command, cwd=directory, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=300)
        wall = time.perf_counter() - start
        text = (directory / 'run.log').read_text()
        if result.returncode or 'Simulation is successfully done' not in text:
            print('\n'.join(text.splitlines()[-35:]), flush=True)
            raise RuntimeError('AMSS ' + mode + ' failed: exit=' + str(result.returncode))
        results[mode] = dict(application_runtime_s=runtime(text), launch_wall_s=wall, exit_code=result.returncode)
        print('AMSS_RUN', mode, json.dumps(results[mode]), flush=True)
    from perflow.analysis.profile import read_samples, library_map
    samples = out / 'adaptive/samples'
    for suffix in ('pflw', 'libmap', 'sampling.txt'):
        assert {p.name for p in samples.glob('*.' + suffix)} == {f'perflow_mpi_rank_{rank}.{suffix}' for rank in range(8)}
    rank_samples = []
    for rank in range(8):
        values = read_samples(samples / f'perflow_mpi_rank_{rank}.pflw')
        assert values and library_map(samples / f'perflow_mpi_rank_{rank}.libmap')
        rank_samples.append(dict(rank=rank, records=len(values), weighted_samples=sum(weight for _, weight in values)))
    result = dict(passed=True, is_statistical_acceptance=False, runs=results, rank_samples=rank_samples,
        application_overhead_pct=100 * (results['adaptive']['application_runtime_s'] / results['baseline']['application_runtime_s'] - 1),
        launch_wall_overhead_pct=100 * (results['adaptive']['launch_wall_s'] / results['baseline']['launch_wall_s'] - 1))
    (out / 'pilot-checks.json').write_text(json.dumps(result, indent=2) + '\n')
    print('AMSS_PILOT_FINISHED', json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
