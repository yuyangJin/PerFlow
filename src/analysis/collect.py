"""Paired baseline/counter/timer collection for five real MPI applications."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from prepare_amss import generate
from scaling_cases import NATIVE_MODES, case_for, validate_series, check_actual_input

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
APPS = ('lulesh', 'amss', 'hpcg', 'lammps', 'sweep3d')
SCALES = dict(lulesh=[1, 8, 27], amss=[1, 2, 4, 8], hpcg=[1, 2, 4, 8],
              lammps=[1, 2, 4, 8], sweep3d=[1, 4, 9])
LARGE_SCALES = dict(lulesh=[64,125], amss=[16,32,64,128], hpcg=[16,32,64,128],
                    lammps=[16,32,64,128], sweep3d=[16,25,36,49,64,81,100,121])

def validate_scales(app, scales):
    if len(scales)<2 or scales!=sorted(set(scales)) or any(p<1 or p>128 for p in scales):
        raise ValueError('At least two distinct, increasing counts between 1 and 128 physical cores are required')
    if app=='lulesh' and any(round(p**(1/3))**3!=p for p in scales):
        raise ValueError('LULESH requires cubic process counts (1, 8, 27, ...)')
    if app=='sweep3d':
        for p in scales:sweep_grid(p)

def sweep_grid(processes):
    side=math.isqrt(processes)
    if side*side==processes and 1<=side<=96:return side,side
    # Preserve the previously archived 2x4 and 4x4 configurations.
    if processes==8:return 2,4
    raise ValueError('Sweep3D requires a square grid with at least one global cell per partition')

def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')

def prepare(app, directory, processes, scaling_mode=None):
    directory.mkdir(parents=True)
    case = case_for(app, processes, scaling_mode) if scaling_mode else None
    if case:save(directory/'problem.json',case)
    if app == 'lulesh':
        return ['-s', str(case['local_grid'][0] if case else 30), '-i', '300']
    if app == 'amss':
        generate(directory, case['global_grid'] if case else 32, 36)
        return ['case.input']
    if app == 'hpcg':
        # Official quick-path mode has a fixed one-set measurement workload.
        # It is an analysis integration case, never an official HPCG rating.
        if case:
            return [*['--n'+a+'='+str(n) for a,n in zip('xyz',case['local_grid'])], '--rt=0',
                    *['--np'+a+'='+str(n) for a,n in zip('xyz',case['process_grid'])]]
        return ['--nx=32', '--ny=32', '--nz=32', '--rt=0']
    if app == 'sweep3d':
        i, j = sweep_grid(processes)
        dims = case['global_grid'] if case else [96]*3
        (directory / 'input').write_text(f'{i} {j} 8 2 1\n'+ ' '.join(map(str,dims))+' 6 1\n.1 .1 .1 -8.0\n0 0 0\n0 0 -7\n')
        return []
    if app == 'lammps':
        (directory / 'in.lj').write_text('''units lj
atom_style atomic
boundary p p p
lattice fcc 0.8442
region box block 0 24 0 24 0 24
create_box 1 box
create_atoms 1 box
mass 1 1.0
velocity all create 1.44 87287 loop geom
pair_style lj/cut 2.5
pair_coeff 1 1 1.0 1.0 2.5
neighbor 0.3 bin
neigh_modify delay 0 every 20 check no
fix integrate all nve
thermo 200
thermo_style custom step atoms temp pe ke etotal press
run 800
''')
        if case:
            path=directory/'in.lj';text=path.read_text()
            text=text.replace('region box block 0 24 0 24 0 24','region box block '+' '.join('0 '+str(n) for n in case['lattice_cells']))
            text=text.replace('create_box 1 box','processors '+' '.join(map(str,case['process_grid']))+'\ncreate_box 1 box')
            path.write_text(text)
        return ['-in', 'in.lj']
    raise ValueError(app)

def native_time(app, directory, text):
    if app=='lulesh':
        grind=re.search(r'Grind time \(us/z/c\)\s*=\s*([\deE.+-]+)',text)
        edge=re.search(r'Problem size\s*=\s*(\d+)',text)
        iterations=re.search(r'Iteration count\s*=\s*(\d+)',text)
        if grind and edge and iterations:
            return float(grind[1])*int(edge[1])**3*int(iterations[1])/1e6
    patterns = dict(lulesh=r'Elapsed time\s*=\s*([\deE.+-]+)', amss=r'This run used\s+([\deE.+-]+)\s+seconds',
                    lammps=r'Loop time of\s+([\deE.+-]+)', sweep3d=r'Elapsed time was:\s*([\deEdD.+-]+)')
    match = re.search(patterns.get(app, r'(?!)'), text)
    return float(match[1].replace('D', 'E').replace('d', 'e')) if match else None

def check_output(app, directory, text):
    markers = dict(lulesh='Iteration count', amss='Simulation is successfully done', lammps='Loop time of', sweep3d='Elapsed time was:')
    if app in markers and markers[app] not in text:
        raise ValueError('Application completion marker missing: ' + app)
    if app == 'hpcg':
        outputs = [path for path in directory.iterdir() if path.suffix in ('.txt', '.yaml')]
        content = '\n'.join(path.read_text(errors='replace') for path in outputs)
        if 'HPCG result is VALID' not in content:
            raise ValueError('HPCG internal numerical validation did not report VALID')
    if app == 'lammps' and ('ERROR:' in text or 'Lost atoms' in text):
        raise ValueError('LAMMPS numerical/run error')

def mpi_command(processes):
    return ['mpirun', '--stdin', 'none', '--mca', 'memory', '^patcher', '--map-by', 'core',
            '--bind-to', 'core', '--report-bindings', '-n', str(processes),
            '-x', 'OMP_NUM_THREADS=1', '-x', 'OPENBLAS_NUM_THREADS=1', '-x', 'UCX_MEM_EVENTS=n',
            '-x', 'UCX_MEM_MMAP_HOOK_MODE=none', '-x', 'LD_LIBRARY_PATH']

def execute(manifest, app, p, directory, mode, hz=250, scaling_mode=None):
    binary = manifest['binaries'][app]['path']
    arguments = prepare(app, directory, p, scaling_mode)
    cmd = mpi_command(p)
    env = os.environ.copy()
    env.pop('LD_PRELOAD', None)
    values = dict(OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', UCX_MEM_EVENTS='n', UCX_MEM_MMAP_HOOK_MODE='none')
    env.update(values)
    if mode in ('counter', 'timer'):
        samples = directory / 'samples'
        samples.mkdir()
        values = dict(LD_PRELOAD=manifest['probe' if mode == 'counter' else 'timer'], PERFLOW_OUTPUT_DIR=str(samples),
                      PERFLOW_SAMPLING_FREQ=str(hz), PERFLOW_SAMPLER_BACKEND='pmu')
        for key, value in values.items():
            cmd += ['-x', key + '=' + value]
    cmd += [binary, *arguments]
    save(directory / 'command.json', dict(argv=cmd, preload=values.get('LD_PRELOAD'), job_id=os.environ['SLURM_JOB_ID']))
    print('RUN_START', app, p, mode, directory.name, flush=True)
    start = time.perf_counter()
    with (directory / 'run.log').open('w') as log:
        result = subprocess.run(cmd, cwd=directory, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=480)
    wall = time.perf_counter() - start
    text = (directory / 'run.log').read_text(errors='replace')
    record = dict(app=app, processes=p, mode=mode, launch_wall_s=wall, exit_code=result.returncode,
                  application_s=native_time(app, directory, text), command=cmd)
    save(directory / 'run.json', record)
    if result.returncode:
        raise RuntimeError('Application failed, raw log: ' + str(directory / 'run.log') + '\n' + '\n'.join(text.splitlines()[-25:]))
    check_output(app, directory, text)
    if scaling_mode:check_actual_input(directory,case_for(app,p,scaling_mode))
    if mode == 'counter':
        rows = [json.loads(path.read_text()) for path in (directory / 'samples').glob('rank_*.json')]
        if sorted(row['rank'] for row in rows) != list(range(p)):
            raise ValueError('Incomplete counter rank set')
        if not all(row['valid'] and row['coverage'] >= .99 and row['affinity_count'] == 1 for row in rows):
            raise ValueError('Invalid PMU coverage/core binding; raw rank JSON retained')
        if len({(row['host'], row['cpu']) for row in rows}) != p:
            raise ValueError('Ranks share CPUs')
        for row in rows:
            if abs(row['region_s'] - row['compute']['wall_s'] - row['mpi']['wall_s'] - row['observer_s']) > 1e-6:
                raise ValueError('Probe timing partition does not conserve elapsed time')
    if mode == 'timer':
        for suffix in ('pflw', 'libmap'):
            files = list((directory / 'samples').glob('perflow_mpi_rank_*.' + suffix))
            if len(files) != p or any(path.stat().st_size == 0 for path in files):
                raise ValueError('Incomplete/empty timer rank output: ' + suffix)
    print('RUN_DONE', json.dumps({k:v for k,v in record.items() if k != 'command'}), flush=True)
    return record

def main():
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Collection requires Slurm')
    parser = argparse.ArgumentParser()
    parser.add_argument('--app', choices=APPS, required=True)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--repetitions', type=int, default=2)
    parser.add_argument('--scales', type=int, nargs='+')
    parser.add_argument('--hz', type=int, default=250)
    parser.add_argument('--scaling', choices=('native','strong','weak'), default='native')
    args = parser.parse_args()
    scales = args.scales or SCALES[args.app]
    try:validate_scales(args.app,scales)
    except ValueError as error:parser.error(str(error))
    cases = [] if args.scaling == 'native' else [case_for(args.app,p,args.scaling) for p in scales]
    if cases:validate_series(cases)
    if args.repetitions < 1 or args.hz < 1:
        parser.error('Positive repetitions and sampling frequency required')
    out = (args.output or REPO / 'results/analysis' / args.app / os.environ['SLURM_JOB_ID']).resolve()
    out.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((REPO / 'build/analysis-demo/build-manifest.json').read_text())
    binary = Path(manifest['binaries'][args.app]['path'])
    if hashlib.sha256(binary.read_bytes()).hexdigest() != manifest['binaries'][args.app]['sha256']:
        raise ValueError('Application binary changed since preparation')
    for name, expected in manifest.get('tool_sha256', {}).items():
        if hashlib.sha256(Path(manifest[name]).read_bytes()).hexdigest() != expected:
            raise ValueError('Collector/postprocessor changed since preparation: ' + name)
    save(out / 'build-manifest.json', manifest)
    source_snapshot=out/'sources';source_snapshot.mkdir()
    for name in ('collect.py','prepare_amss.py','scaling_cases.py'):shutil.copyfile(HERE/name,source_snapshot/name)
    calibration=REPO/'build/analysis-demo/hardware-calibration.json'
    if calibration.is_file():shutil.copyfile(calibration,out/'hardware-calibration.json')
    protocol = dict(schema=1, app=args.app, scales=scales, repetitions=args.repetitions, timer_hz=args.hz,
        scaling=NATIVE_MODES[args.app] if args.scaling=='native' else args.scaling,
        workload_policy='legacy-native' if not cases else 'explicit-scaling-v1',problem_series=cases,
        scope='MPI initialization/finalization excluded from rank counters; application native marker and complete mpirun wall both reported',
        order=['warmup', 'baseline-counter', 'counter', 'baseline-timer', 'timer'],
        hpcg_quick_path=args.app == 'hpcg', no_official_hpcg_rating=True,
        mpi_payload_definition='Logical payload per wrapped call; collective traffic is not wire bytes',
        hardware_scope='Main thread, user-space, outside wrapped MPI calls; cycles/instructions/cache-misses in one pinned PMU group',
        runtime_definition='LULESH: grind_us * local_edge^3 * iterations / 1e6 (higher precision than printed elapsed); other native markers unchanged',
        decomposition_note='Sweep3D uses upstream remainder distribution for non-divisible global grid axes; resulting work imbalance is not a hardware diagnosis',
        collection_source_sha256={name:hashlib.sha256((HERE/name).read_bytes()).hexdigest() for name in ('collect.py','prepare_amss.py','scaling_cases.py')})
    save(out / 'protocol.json', protocol)
    subprocess.run(['lscpu'], stdout=(out / 'topology.txt').open('w'), check=True)
    for p in scales:
        scale = out / ('P' + str(p))
        scale.mkdir()
        execute(manifest, args.app, p, scale / 'warmup', 'warmup', args.hz,None if args.scaling=='native' else args.scaling)
        for rep in range(1, args.repetitions + 1):
            directory = scale / ('rep' + str(rep))
            directory.mkdir()
            for mode in ('baseline-counter', 'counter', 'baseline-timer', 'timer'):
                execute(manifest, args.app, p, directory / mode, mode, args.hz,None if args.scaling=='native' else args.scaling)
    save(out / 'collection-complete.json', dict(app=args.app, scales=scales, repetitions=args.repetitions, passed=True))
    print('COLLECTION_READY=' + str(out), flush=True)
    from report import analyze
    analyze(out,archived_calibration=True)

if __name__ == '__main__':
    main()
