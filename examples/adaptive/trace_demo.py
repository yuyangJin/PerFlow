"""Submit one exclusive warmup -> baseline -> fixed -> adaptive sampling demonstration.

The login-side entry only submits/monitors Slurm. All workloads, staging,
input generation, validation and timing run inside the allocated job.
"""
import argparse
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
PRESETS = {
    'lulesh': {'single': (1, 8, 30, 300), 'multi': (4, 216, 20, 300)},
    'amss': {'single': (1, 8, 32, 36), 'multi': (4, 256, 128, 12)},
}
SETTINGS = dict(PERFLOW_TIMER_ADAPTIVE='1',
    PERFLOW_TIMER_JITTER='.1', PERFLOW_TIMER_WINDOW='16', PERFLOW_TIMER_STABLE_N='2',
    PERFLOW_TIMER_STABLE_DIST='.25', PERFLOW_TIMER_CHANGE_DIST='.45',
    PERFLOW_TIMER_MIN_FREQ='125', PERFLOW_TIMER_NOVEL_N='1', PERFLOW_TIMER_OVERHEAD_BUDGET='0',
    PERFLOW_TIMER_LOG='1', PERFLOW_TIMER_SEED='17', PERFLOW_TIMER_TRANSITION_N='2',
    PERFLOW_TIMER_STABLE_CONTEXT_N='8')


POLICIES = {
    'original': {},
    'fast2': dict(PERFLOW_TIMER_STABLE_CONTEXT_N='2', PERFLOW_TIMER_NOVEL_N='3',
                  PERFLOW_TIMER_TRANSITION_N='3', PERFLOW_TIMER_STABLE_N='1',
                  PERFLOW_TIMER_STABLE_DIST='.55', PERFLOW_TIMER_CHANGE_DIST='.75',
                  PERFLOW_TIMER_MIN_FREQ='625'),
    'fast': dict(PERFLOW_TIMER_STABLE_CONTEXT_N='3', PERFLOW_TIMER_NOVEL_N='2',
                 PERFLOW_TIMER_STABLE_N='1', PERFLOW_TIMER_STABLE_DIST='.45',
                 PERFLOW_TIMER_CHANGE_DIST='.65', PERFLOW_TIMER_MIN_FREQ='62.5'),
}


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', choices=PRESETS, default='lulesh')
    parser.add_argument('--config', choices=['single','multi'], default='single', help='Scale preset (default: single); explicit dimensions override the preset')
    parser.add_argument('--policy', choices=['original','fast2'], default='fast2', help='Adaptive policy (default: fast2)')
    parser.add_argument('--initial-freq', type=int, default=10000, help='Initial timer frequency in Hz (default: 10000)')
    parser.add_argument('--nodes', type=int)
    parser.add_argument('--processes', type=int)
    parser.add_argument('--size', type=int, help='LULESH local edge / AMSS global grid edge')
    parser.add_argument('--steps', type=int)
    parser.add_argument('--verify-unwind', action='store_true', help='Cross-check every reused stack with libunwind; diagnostic timing only')
    parser.add_argument('--timeline', action='store_true', help='Also record diagnostic timestamp CSV; adds overhead')
    parser.add_argument('--partition', default='LONG')
    parser.add_argument('--nodelist')
    parser.add_argument('--output-root', type=Path, default=ROOT / 'results/adaptive/demo')
    parser.add_argument('--detach', action='store_true', help='Submit and return instead of streaming the job log')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    for name, value in zip(('nodes', 'processes', 'size', 'steps'), PRESETS[args.app][args.config]):
        if getattr(args, name) is None:
            setattr(args, name, value)
    if args.policy == 'fast2' and args.initial_freq < 625:
        parser.error('fast2 requires an initial frequency of at least 625 Hz')
    if not 125 <= args.initial_freq <= 1000000000:
        parser.error('Frequency must be at least the 125 Hz floor and yield a positive nanosecond interval')
    if min(args.nodes, args.processes, args.size, args.steps) < 1 or args.processes % args.nodes:
        parser.error('Positive arguments and an equal integer number of ranks per node are required')
    if args.app == 'lulesh' and not any(n ** 3 == args.processes for n in range(1, round(args.processes ** (1/3)) + 2)):
        parser.error('LULESH MPI process count must be a perfect cube')
    args.output_root = args.output_root.resolve()
    return args


def submit(args):
    logs = args.output_root / 'logs'
    logs.mkdir(parents=True, exist_ok=True)
    command = ['sbatch', '--parsable', '--partition=' + args.partition,
        '--nodes=' + str(args.nodes), '--ntasks=' + str(args.processes),
        '--ntasks-per-node=' + str(args.processes // args.nodes),
        '--mem=' + ('120G' if args.initial_freq > 1000 else ('96G' if args.nodes > 1 else '32G')),
        '--output=' + str(logs / 'trace-%j.out'), '--error=' + str(logs / 'trace-%j.err')]
    if args.nodelist:
        command += ['--nodelist=' + args.nodelist]
    forwarded = ['--app', args.app, '--policy', args.policy, '--config', args.config, '--initial-freq', str(args.initial_freq), '--nodes', str(args.nodes), '--processes', str(args.processes),
                 '--size', str(args.size), '--steps', str(args.steps), '--output-root', str(args.output_root)]
    if args.verify_unwind:
        forwarded.append('--verify-unwind')
    if args.timeline:
        forwarded += ['--timeline']
    env = dict(os.environ, PERFLOW_REPO_ROOT=str(ROOT))
    # Inherited preloads must not instrument the submission process or baseline.
    env.pop('LD_PRELOAD', None)
    done = subprocess.run(command + [str(Path(__file__).with_suffix('.sbatch'))] + forwarded,
                          cwd=ROOT, env=env, text=True, capture_output=True)
    if done.returncode:
        raise RuntimeError(done.stderr.strip() or done.stdout.strip())
    job = done.stdout.strip().split(';')[0]
    if not job.isdigit():
        raise RuntimeError('Unexpected sbatch response: ' + done.stdout)
    log = logs / ('trace-' + job + '.out')
    error = logs / ('trace-' + job + '.err')
    print('SLURM_JOB_ID=' + job + '\nLOG=' + str(log) + '\nERROR_LOG=' + str(error), flush=True)
    if args.detach:
        return
    print('Waiting for the exclusive allocation; streaming the job output. Ctrl+C stops monitoring only.', flush=True)
    offset = 0
    while True:
        if log.exists():
            with log.open(errors='replace') as stream:
                stream.seek(offset)
                text = stream.read()
                offset = stream.tell()
            if text:
                print(text, end='', flush=True)
        query = subprocess.run(['scontrol', 'show', 'job', job, '-o'], capture_output=True, text=True)
        match = re.search(r'JobState=(\S+)', query.stdout)
        state = match[1] if match else None
        if state in ('COMPLETED', 'FAILED', 'CANCELLED', 'TIMEOUT', 'NODE_FAIL', 'OUT_OF_MEMORY', 'PREEMPTED', 'BOOT_FAIL') or query.returncode:
            if log.exists():
                with log.open(errors='replace') as stream:
                    stream.seek(offset)
                    print(stream.read(), end='', flush=True)
            if state != 'COMPLETED':
                if error.exists():
                    print(error.read_text(errors='replace'), file=sys.stderr)
                raise RuntimeError('Job ended with state ' + str(state) + '; raw logs preserved')
            return
        time.sleep(2)


def check_rank_files(samples, processes, timeline, mode, frequency, *, retain_partial_stacks=False, min_frequency=125):
    ranks = sorted(int(path.stem.removeprefix('perflow_mpi_rank_')) for path in samples.glob('perflow_mpi_rank_*.pflw'))
    if ranks != list(range(processes)):
        raise ValueError('Missing/duplicate rank traces')
    checks = []
    for rank in ranks:
        prefix = samples / ('perflow_mpi_rank_' + str(rank))
        raw = prefix.with_suffix('.pflw').read_bytes()
        if len(raw) < 64 or struct.unpack_from('<I', raw)[0] != 0x50464C57 or raw[6] != 0:
            raise ValueError('Invalid/unexpected compressed PFLW: ' + str(prefix))
        count = struct.unpack_from('<Q', raw, 8)[0]
        offset, weight = 64, 0
        for _ in range(count):
            depth = struct.unpack_from('<I', raw, offset)[0]
            weight += struct.unpack_from('<Q', raw, offset + 8)[0]
            offset += 16 + depth * 8
        if offset != len(raw) or not count:
            raise ValueError('Incomplete/empty stack trace: ' + str(prefix))
        if len(prefix.with_suffix('.libmap').read_bytes()) <= 64:
            raise ValueError('Missing library map: ' + str(prefix))
        values = dict(line.split('=', 1) for line in prefix.with_suffix('.sampling.txt').read_text().splitlines()
                      if '=' in line and not line.startswith('#'))
        if int(values['base_freq_hz']) != frequency or int(values['adaptive']) != int(mode == 'adaptive'):
            raise ValueError('Unexpected frequency or sampling mode: ' + str(prefix))
        if mode == 'fixed' and (float(values['jitter']) != 0 or weight != int(values['samples'])):
            raise ValueError('Unexpected jitter or weights in fixed sampling: ' + str(prefix))
        if weight != int(values['weighted_samples']) or int(values['samples']) <= 0:
            raise ValueError('Invalid rank counts: ' + str(prefix))
        if values.get('capture_backend') != 'deferred_stack_snapshot' or float(values['overhead_budget_pct']) != 0:
            raise ValueError('Unexpected sampler profile: ' + str(prefix))
        for field in ('capture_failures', 'snapshot_dropped', 'truncated_snapshots', 'unwind_errors'):
            if field in ('truncated_snapshots', 'unwind_errors') and retain_partial_stacks:
                continue
            if int(values[field]) != 0:
                raise ValueError(field + ' on rank ' + str(rank))
        base = float(values['base_freq_hz'])
        if any(int(value) > 0 and base / 2 ** int(key.removeprefix('samples_at_level_')) < min_frequency
               for key, value in values.items() if key.startswith('samples_at_level_')):
            raise ValueError('Rank sampled below configured minimum')
        if timeline:
            rows = prefix.with_suffix('.timeline.csv').read_text().splitlines()
            metadata = dict(re.findall(r'(\w+)=(\d+)', rows[0]))
            times = [int(line.split(',', 1)[0]) for line in rows[2:] if line.strip()]
            if int(metadata['dropped']) or len(times) != int(metadata['recorded']) or not times or any(b <= a for a, b in zip(times, times[1:])):
                raise ValueError('Missing/dropped/non-monotonic timeline samples: ' + str(prefix))
        checks.append(dict(rank=rank,raw_samples=int(values['samples']),weighted_samples=weight,
                           truncated_snapshots=int(values['truncated_snapshots']), unwind_errors=int(values['unwind_errors'])))
    return checks


def worker(args):
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Worker must run inside Slurm')
    import run_case as runner
    case = dict(app=args.app, nodes=args.nodes, processes=args.processes, size=args.size, cells=args.size, steps=args.steps)
    job = os.environ['SLURM_JOB_ID']
    hosts = [host.split('.')[0] for host in subprocess.check_output(
        ['scontrol', 'show', 'hostnames', os.environ['SLURM_JOB_NODELIST']], text=True).split()]
    if len(hosts) != args.nodes or int(os.environ['SLURM_NTASKS']) != args.processes:
        raise ValueError('Slurm allocation differs from CLI arguments')
    node_info = subprocess.check_output(['scontrol', 'show', 'node', '-o', hosts[0]], text=True)
    cpus = re.search(r'CPUTot=(\d+)', node_info)
    threads = re.search(r'ThreadsPerCore=(\d+)', node_info)
    if not cpus or args.processes // args.nodes > int(cpus[1]) // (int(threads[1]) if threads else 1):
        raise ValueError('MPI ranks exceed physical cores per node')
    runtime = ROOT / 'build/adaptive-demo'
    record = runtime / 'bin/perflow-record'
    library = runtime / 'lib/libperflow_mpi_adaptive_sampler.so'
    binary = Path(os.environ.get('PERFLOW_LULESH_BINARY' if args.app == 'lulesh' else 'PERFLOW_AMSS_BINARY',
        str(ROOT.parent / ('LULESH/lulesh2.0' if args.app == 'lulesh' else 'AMSS-NCKU/ABE')))).resolve()
    for path in (record, library, binary):
        if not path.is_file():
            raise ValueError('Missing ' + str(path) + '; build the repository demo runtime first')
    out = args.output_root / (args.app + '-n' + str(args.nodes) + '-p' + str(args.processes)) / job
    out.mkdir(parents=True, exist_ok=False)
    settings = dict(SETTINGS, PERFLOW_SAMPLING_FREQ=str(args.initial_freq), PERFLOW_TIMER_TIMELINE='1' if args.timeline else '0')
    settings['PERFLOW_VERIFY_UNWIND'] = '1' if args.verify_unwind else '0'
    mode_settings = {'adaptive': settings, 'fixed': dict(settings, PERFLOW_TIMER_ADAPTIVE='0', PERFLOW_TIMER_JITTER='0')}
    settings.update(POLICIES[args.policy])
    protocol = dict(policy=args.policy, configuration=case, order=['warmup', 'baseline', 'fixed', 'adaptive'], mode_settings=mode_settings,
        library=str(library), library_sha256=runner.digest(library), binary=str(binary),
        binary_sha256=runner.digest(binary), settings=settings, hosts=hosts,
        diagnostic_timestamps=args.timeline, paired_repetitions=1,
        runner_sha256=runner.digest(__file__), branch='adaptive')
    source_manifest = json.loads((ROOT / 'examples/adaptive/demo_runtime/PROVENANCE.json').read_text())
    for item in source_manifest['files']:
        path = ROOT / 'examples/adaptive/demo_runtime' / item['path']
        if hashlib.sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest() != item['sha256']:
            raise ValueError('Frozen runtime source differs from provenance: ' + str(path))
    protocol.update(runtime_source=source_manifest,
        helper_sha256={name: runner.digest(ROOT / 'examples/adaptive' / name) for name in ('run_case.py','stage_case.py','case_common.sh')})
    runner.save(out / 'protocol.json', protocol)
    with (out / 'slurm-job.txt').open('w') as stream:
        subprocess.run(['scontrol','show','job','-dd',job],stdout=stream,check=True)
    subprocess.run(['scontrol','write','batch_script',job,str(out / 'submitted.sbatch')],check=True)
    shutil.copy2(__file__, out / 'collection-source.py')
    print('TRACE_DEMO_RESULT_DIR=' + str(out), flush=True)
    hostfile = out / 'hostfile'
    hostfile.write_text(''.join(host + ' slots=' + str(args.processes // args.nodes) + '\n' for host in hosts))
    launcher = ['mpirun', '--stdin', 'none', '--mca', 'memory', '^patcher', '--hostfile', str(hostfile),
        '--map-by', 'ppr:' + str(args.processes // args.nodes) + ':node', '--bind-to', 'core',
        '--nooversubscribe', '--report-bindings', '-n', str(args.processes)]
    clean = {key: value for key, value in os.environ.items() if not key.startswith(('PERFLOW_TIMER_', 'PERFLOW_COMM_'))
             and key not in ('LD_PRELOAD', 'PERFLOW_OUTPUT_DIR', 'PERFLOW_SAMPLING_FREQ')}
    clean.update(UCX_MEM_EVENTS='n', UCX_MEM_MMAP_HOOK_MODE='none', OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')
    if args.nodes > 1:
        clean.setdefault('UCX_TLS', 'rc,sm,self')
    reports = {}
    generator = None
    if args.app == 'amss':
        spec = importlib.util.spec_from_file_location('trace_demo_amss', ROOT / 'examples/amss/prepare_case.py')
        generator = importlib.util.module_from_spec(spec); spec.loader.exec_module(generator)
    for index, mode in enumerate(protocol['order']):
        directory = out / mode; directory.mkdir()
        local = Path('/tmp') / ('pf-demo-' + job) / mode / 'samples'
        numeric = Path('/tmp') / ('pd' + job + str(index)) if generator else None
        if numeric and len(str(numeric)) > 20:
            raise ValueError('AMSS numeric output path exceeds upstream filename capacity')
        if generator:
            generator.generate(directory, args.size, args.steps)
            input_path = directory / 'case.input'
            input_path.write_text(input_path.read_text().replace('ABE::output dir = output', 'ABE::output dir = ' + str(numeric)))
        runner.stage(ROOT / 'examples/adaptive', case, 'init', local, numeric, directory / 'rank-archives')
        sampling = mode_settings.get(mode, {})
        env = dict(clean, **sampling)
        command = launcher.copy()
        for key in ('UCX_MEM_EVENTS','UCX_MEM_MMAP_HOOK_MODE','LD_LIBRARY_PATH','OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','UCX_TLS','UCX_NET_DEVICES'):
            if key in env: command += ['-x', key]
        if sampling:
            for key in sampling: command += ['-x', key]
            command += [str(record), '--library', str(library), '--output', str(local), '--']
        command += [str(binary)] + (['case.input'] if generator else ['-s', str(args.size), '-i', str(args.steps)])
        print('[' + str(index + 1) + '/4] ' + mode + ' START', flush=True)
        report = dict(mode=mode, command=command, settings=sampling)
        runner.save(directory / 'run.json', report)
        try:
            with (directory / 'run.log').open('w') as log:
                done = subprocess.run(command, cwd=directory, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=600)
        except subprocess.TimeoutExpired:
            report.update(status='timeout')
            runner.save(directory / 'run.json', report); raise
        report.update(exit_code=done.returncode)
        runner.save(directory / 'run.json', report)
        if done.returncode:
            raise RuntimeError(mode + ' failed: ' + str(directory / 'run.log'))
        report['application_s'] = runner.runtime(case, directory / 'run.log')
        if not math.isfinite(report['application_s']) or report['application_s'] <= 0:
            raise ValueError('Invalid native application runtime')
        runner.save(directory / 'run.json', report)
        reports[mode] = report
        print('[' + str(index + 1) + '/4] ' + mode + ' DONE: application=' + format(report['application_s'], '.6f') + ' s', flush=True)
        if sampling:
            runner.stage(ROOT / 'examples/adaptive', case, 'archive', local, numeric, directory / 'rank-archives')
            runner.unpack(directory / 'rank-archives', directory / 'samples', args.processes, hosts)
            checks = check_rank_files(directory / 'samples', args.processes, args.timeline, mode, args.initial_freq,
                                      min_frequency=float(sampling['PERFLOW_TIMER_MIN_FREQ']))
            runner.save(directory / 'rank-checks.json', checks)
    baseline, fixed, adaptive = (reports[m]['application_s'] for m in ('baseline', 'fixed', 'adaptive'))
    fixed_pct = (fixed / baseline - 1) * 100
    adaptive_pct = (adaptive / baseline - 1) * 100
    delta = fixed_pct - adaptive_pct
    comparison = dict(application_s=dict(fixed_pct=fixed_pct, adaptive_pct=adaptive_pct, fixed_minus_adaptive_pp=delta))
    print('Application region: baseline(s) fixed(s) adaptive(s) fixed(%) adaptive(%) fixed-adaptive(pp)', flush=True)
    print(f'                    {baseline:.6f} {fixed:.6f} {adaptive:.6f} {fixed_pct:.4f} {adaptive_pct:.4f} {delta:.4f}', flush=True)
    summary = dict(protocol, runs=reports, overhead_comparison=comparison, application_overhead_pct=adaptive_pct,
        application_overhead_lt_5pct=adaptive_pct < 5,
        rank_files_complete=True, output_directory=str(out),
        interpretation='One paired run; negative variation is not sampler acceleration; overhead uses the application-reported interval.')
    runner.save(out / 'summary.json', summary)
    print('TRACE_COMPLETE: ' + str(args.processes) + '/' + str(args.processes) + ' rank files validated\nSUMMARY=' + str(out / 'summary.json'), flush=True)
    print('NOTE: one paired run; negative overhead is run variation, not sampler acceleration.', flush=True)


if __name__ == '__main__':
    try:
        parsed = arguments()
        worker(parsed) if parsed.worker else submit(parsed)
    except KeyboardInterrupt:
        print('\nMonitoring stopped; the Slurm job continues. Use scancel JOB_ID to cancel.', file=sys.stderr)
        sys.exit(130)
