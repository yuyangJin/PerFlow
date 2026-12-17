"""Explicit strong/weak workloads and checks against actual application inputs."""
import json
import math
from pathlib import Path
import re

NATIVE_MODES = dict(lulesh='weak', hpcg='weak', amss='strong', lammps='strong', sweep3d='strong')


def process_grid(processes):
    """Near-cubic power-of-two grid; largest axis first, explicitly passed to HPCG/LAMMPS."""
    if processes < 1 or processes & (processes - 1):
        raise ValueError('This application series requires power-of-two process counts')
    axes = [1, 1, 1]
    for _ in range(processes.bit_length() - 1):
        axes[axes.index(min(axes))] *= 2
    return axes


def case_for(app, processes, mode):
    if mode not in ('strong', 'weak'):
        raise ValueError('Explicit strong or weak scaling mode required')
    if not 1 <= processes <= 128:
        raise ValueError('Single-node series supports 1..128 physical processes')
    case = dict(application=app, processes=processes, scaling=mode, schema=1)
    if app == 'lulesh':
        side = round(processes ** (1 / 3))
        if side ** 3 != processes:
            raise ValueError('LULESH requires cubic process counts')
        if mode == 'strong' and 60 % side:
            raise ValueError('The fixed global LULESH edge 60 must divide the process-grid edge')
        local = 60 // side if mode == 'strong' else 30
        case.update(process_grid=[side] * 3, local_grid=[local] * 3,
                    global_grid=[local * side] * 3, iterations=300, work_unit='elements')
    elif app == 'hpcg':
        grid = process_grid(processes)
        global_grid = [128, 64, 64] if mode == 'strong' else [32 * n for n in grid]
        local = [n // p for n, p in zip(global_grid, grid)]
        if any(n % p for n, p in zip(global_grid, grid)) or min(local) < 16:
            raise ValueError('HPCG dimensions must divide exactly and remain at least 16 locally')
        case.update(process_grid=grid, global_grid=global_grid, local_grid=local,
                    iterations='official quick path, rt=0', work_unit='rows', hpcg_quick_path=True)
    elif app == 'amss':
        grid = process_grid(processes)
        global_grid = [32] * 3 if mode == 'strong' else [16 * n for n in grid]
        case.update(global_grid=global_grid, iterations=36, work_unit='grid cells',
                    decomposition='Application partitioner; weak input axes grow by balanced powers of two')
    elif app == 'lammps':
        grid = process_grid(processes)
        cells = [24] * 3 if mode == 'strong' else [12 * n for n in grid]
        case.update(process_grid=grid, lattice_cells=cells, iterations=800, work_unit='atoms',
                    atoms=4 * math.prod(cells), density=.8442)
    elif app == 'sweep3d':
        side = math.isqrt(processes)
        if side * side != processes:
            raise ValueError('Explicit Sweep3D series requires square process grids')
        global_grid = [96] * 3 if mode == 'strong' else [32 * side, 32 * side, 96]
        case.update(process_grid=[side, side, 1], global_grid=global_grid,
                    iterations=8, angles=6, work_unit='grid cells')
    else:
        raise ValueError('Unknown application: ' + app)
    case['work_units'] = case.get('atoms', math.prod(case.get('global_grid', [1])))
    case['work_units_per_process'] = case['work_units'] / processes
    return case


def validate_series(cases):
    if len(cases) < 2:
        raise ValueError('At least two scales required')
    reference = cases[0]
    key = 'work_units' if reference['scaling'] == 'strong' else 'work_units_per_process'
    for case in cases:
        if (case['application'], case['scaling'], case['iterations']) != (
                reference['application'], reference['scaling'], reference['iterations']):
            raise ValueError('Mixed application, mode or iteration count')
        if case[key] != reference[key]:
            raise ValueError('Scaling workload invariant violated: ' + key)


def observed_case(app, processes, mode, directory):
    """Describe both legacy and explicit inputs using their actual archived files."""
    directory=Path(directory)
    flags=json.loads((directory/'run.json').read_text())['command']
    result=dict(application=app,processes=processes,scaling=mode)
    if app=='lulesh':
        edge=int(flags[flags.index('-s')+1]);result.update(local_grid=[edge]*3,
            iterations=int(flags[flags.index('-i')+1]),work_units=processes*edge**3,work_unit='elements')
    elif app=='hpcg':
        dims=[int(next(a.split('=')[1] for a in flags if a.startswith('--n'+axis+'='))) for axis in 'xyz']
        result.update(local_grid=dims,iterations='official quick path, rt=0',work_units=processes*math.prod(dims),work_unit='rows')
    elif app=='amss':
        text=(directory/'case.input').read_text()
        dims=[int(re.search(r'cgh::shape\[0\]\[0\]\['+str(a)+r'\]\s*=\s*(\d+)',text)[1]) for a in range(3)]
        result.update(global_grid=dims,iterations=int(re.search(r'ABE::Steps\s*=\s*(\d+)',text)[1]),work_units=math.prod(dims),work_unit='grid cells')
    elif app=='lammps':
        text=(directory/'in.lj').read_text()
        dims=list(map(int,re.search(r'region box block 0 (\d+) 0 (\d+) 0 (\d+)',text).groups()))
        result.update(lattice_cells=dims,iterations=int(re.search(r'^run (\d+)',text,re.M)[1]),work_units=4*math.prod(dims),work_unit='atoms')
    elif app=='sweep3d':
        lines=(directory/'input').read_text().splitlines();dims=list(map(int,lines[1].split()[:3]))
        result.update(global_grid=dims,iterations=abs(int(float(lines[2].split()[-1]))),work_units=math.prod(dims),work_unit='grid cells')
    else:raise ValueError('Unknown application')
    result['work_units_per_process']=result['work_units']/processes
    return result


def check_actual_input(directory, case):
    """Reconstruct work from real flags/input, not the claimed problem.json."""
    directory = Path(directory)
    row = json.loads((directory / 'run.json').read_text())
    flags = row['command']
    app = case['application']
    def option(name):
        return int(flags[flags.index(name) + 1])
    if app == 'lulesh':
        edge = option('-s')
        actual = edge ** 3 * case['processes']
        steps = option('-i')
        assert [edge] * 3 == case['local_grid']
    elif app == 'hpcg':
        values = {a.split('=')[0]: int(a.split('=')[1]) for a in flags if a.startswith('--n') and '=' in a}
        local = [values['--n' + a] for a in 'xyz']
        grid = [values['--np' + a] for a in 'xyz']
        assert local == case['local_grid'] and grid == case['process_grid']
        assert '--rt=0' in flags and min(local) >= 16 and math.prod(grid) == case['processes']
        actual = math.prod(local) * case['processes']
        steps = case['iterations']
    elif app == 'amss':
        text = (directory / 'case.input').read_text()
        dims = [int(re.search(r'cgh::shape\[0\]\[0\]\[' + str(a) + r'\]\s*=\s*(\d+)', text)[1]) for a in range(3)]
        assert dims == case['global_grid']
        actual = math.prod(dims)
        steps = int(re.search(r'ABE::Steps\s*=\s*(\d+)', text)[1])
    elif app == 'lammps':
        text = (directory / 'in.lj').read_text()
        dims = list(map(int, re.search(r'region box block 0 (\d+) 0 (\d+) 0 (\d+)', text).groups()))
        grid = list(map(int, re.search(r'^processors (\d+) (\d+) (\d+)', text, re.M).groups()))
        assert dims == case['lattice_cells'] and grid == case['process_grid']
        actual = 4 * math.prod(dims)
        steps = int(re.search(r'^run (\d+)', text, re.M)[1])
        if (directory / 'run.log').exists():
            assert re.search(r'Created\s+' + str(actual) + r'\s+atoms', (directory / 'run.log').read_text())
    else:
        lines = (directory / 'input').read_text().splitlines()
        grid = list(map(int, lines[0].split()[:2]))
        dims = list(map(int, lines[1].split()[:3]))
        assert grid == case['process_grid'][:2] and dims == case['global_grid']
        actual = math.prod(dims)
        steps = abs(int(float(lines[2].split()[-1])))
    if actual != case['work_units'] or steps != case['iterations']:
        raise ValueError('Actual application input does not match scaling workload')
    return dict(work_units=actual, iterations=steps, processes=row['processes'])
