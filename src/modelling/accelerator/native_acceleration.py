"""Preserve the native model arithmetic while removing redundant work."""
from collections import defaultdict
from contextlib import contextmanager, ExitStack
from functools import partial
import itertools
import json
from pathlib import Path
import pickle
import time
from types import SimpleNamespace
from unittest.mock import patch

def load_prepared(directory):
    path = Path(directory)/'prepared-native.pickle'
    with path.open('rb') as stream:
        run = pickle.load(stream)
    run['directory'] = str(directory)
    return run


def aggregate(events):
    phases = {}
    for event in events:
        phase = event['phase']
        row = phases.get(phase)
        if row is None:
            row = phases[phase] = dict(instructions=0, cache_misses=0, seconds=0.0, cpu_seconds=0.0)
        row['instructions'] += event['compute_instructions']
        row['cache_misses'] += event['compute_cache_misses']
        row['seconds'] += event['compute_s']
        row['cpu_seconds'] += event['compute_cpu_s']
    return phases


def generate(prototypes, source_processes, processes, work_models, cores_per_domain, rank_loads=None):
    from perflow.analysis.work_templates import boundary_class, coordinates, descriptors, material_work, phase_work, locality_load
    side, old_side = round(processes**(1/3)), round(source_processes**(1/3))
    if side**3 != processes:
        raise ValueError('Cubic process count required')
    by_class = defaultdict(list)
    for rank, events in enumerate(prototypes):
        by_class[boundary_class(rank, old_side)].append((rank, events))
    traces, predicted, template_totals = [], [], {}
    for rank in range(processes):
        candidates = by_class[boundary_class(rank, side)]
        if not candidates:
            raise ValueError('No template for boundary class')
        source, template = next(((r, e) for r, e in candidates if r == rank), candidates[0])
        if source not in template_totals:
            template_totals[source] = aggregate(template)
        totals = template_totals[source]
        features = descriptors(rank, processes, material_work(rank))
        target = {phase: dict(instructions=phase_work(work_models[phase]['instructions'], features),
            cache_misses=phase_work(work_models[phase]['cache_misses'], features,
                rank_loads[rank] if rank_loads is not None else locality_load(processes, cores_per_domain, rank))) for phase in totals}
        xyz, source_xyz = coordinates(rank, side), coordinates(source, old_side)
        events = []
        for original in template:
            event = original.copy()
            for name in ('start_s', 'duration_s', 'compute_s', 'compute_cpu_s', 'compute_cycles'):
                event.pop(name, None)
            if event['peer'] >= 0 and event['function'] in ('MPI_Isend', 'MPI_Irecv'):
                peer_xyz = coordinates(event['peer'], old_side)
                new = tuple(x+p-s for x, p, s in zip(xyz, peer_xyz, source_xyz))
                if any(x < 0 or x >= side for x in new):
                    raise ValueError('Invalid translated neighbor')
                event['peer'] = new[0]+side*new[1]+side*side*new[2]
            for key, field in (('instructions', 'compute_instructions'), ('cache_misses', 'compute_cache_misses')):
                denom = totals[event['phase']][key]
                event[field] = original[field]*target[event['phase']][key]/denom if denom else 0.0
            events.append(event)
        traces.append(events)
        predicted.append(target)
    return traces, predicted


def nnls(features, values, weights=None):
    """Original active-set order and arithmetic, with shared normal equations."""
    from perflow.analysis.work_quantity_model import solve
    if not features or len(features) != len(values):
        raise ValueError('Empty/mismatched calibration')
    width = len(features[0])
    weights = weights or [1.0] * len(values)
    # Keep both off-diagonal expressions: changing their multiplication order
    # through a symmetry shortcut could change floating-point tie decisions.
    gram = [[sum(w*x[i]*x[j] for x, w in zip(features, weights))
             for j in range(width)] for i in range(width)]
    rhs = [sum(w*x[i]*y for x, y, w in zip(features, values, weights)) for i in range(width)]
    best = ([0.0]*width, sum(w*y*y for y, w in zip(values, weights)))
    for count in range(1, min(width, len(features))+1):
        for columns in itertools.combinations(range(width), count):
            coefficients = solve([[gram[i][j] for j in columns] for i in columns],
                                 [rhs[i] for i in columns])
            if coefficients is None or min(coefficients) < -1e-9:
                continue
            full = [0.0]*width
            for column, value in zip(columns, coefficients):
                full[column] = max(0.0, value)
            error = sum(w*(sum(a*b for a, b in zip(x, full))-y)**2
                        for x, y, w in zip(features, values, weights))
            if error < best[1]:
                best = (full, error)
    return best[0]


def freeze_model(model, templates, path):
    from perflow.analysis.work_model import sha256_file
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    template_path = path.with_name(path.name+'.templates.pickle')
    with template_path.open('wb') as stream:
        pickle.dump(templates, stream, protocol=4)
    frozen = dict(model, template_file=template_path.name,
                  template_format='pickle-v4', template_sha256=sha256_file(template_path))
    path.write_text(json.dumps(frozen, indent=2, allow_nan=False)+'\n')
    digest = sha256_file(path)
    path.with_name(path.name+'.sha256').write_text(digest+'\n')
    return dict(parameters=frozen, templates=templates, path=str(path.resolve()), sha256=digest)


@contextmanager
def accelerate_native(stats, directories=(), workers=1):
    """All replacements are scoped; the versioned original stays untouched."""
    from perflow.analysis import work_model, work_templates, work_quantity_model, work_mix
    times = defaultdict(float)
    prepared = bool(directories) and all((Path(directory)/'prepared-native.pickle').is_file() for directory in directories)

    def timed(label, function):
        def invoke(*args, **kwargs):
            begin = time.monotonic()
            try:
                return function(*args, **kwargs)
            finally:
                times[label] += time.monotonic()-begin
        return invoke

    with ExitStack() as stack:
        for module in (work_model, work_templates, work_quantity_model, work_mix):
            stack.enter_context(patch.object(module, 'nnls', nnls))
        from .native_training import train
        stack.enter_context(patch.object(work_model, 'train', partial(train, workers=workers)))
        stack.enter_context(patch.object(work_model, 'aggregate', aggregate))
        stack.enter_context(patch.object(work_templates, 'aggregate', aggregate))
        stack.enter_context(patch.object(work_model, 'generate', generate))
        from .native_schedule import executable, builder
        stack.enter_context(patch.object(work_model, 'build_mpi_graph', builder(executable(stats), stats)))
        original_cost = work_model.predict_cost
        interpolation = {}

        def cached_cost(model, instructions, misses, load):
            anchors = model.get('unit_cost_anchors')
            if not anchors:
                return original_cost(model, instructions, misses, load)
            key = (id(model), load)
            if key not in interpolation:
                lower = max((a for a in anchors if a['load'] <= load), key=lambda a: a['load'], default=anchors[0])
                upper = min((a for a in anchors if a['load'] >= load), key=lambda a: a['load'], default=anchors[-1])
                fraction = (load-lower['load'])/(upper['load']-lower['load']) if upper['load'] != lower['load'] else 0.0
                interpolation[key] = (model, [a+(b-a)*fraction for a, b in zip(lower['coefficients'], upper['coefficients'])])
            coefficients = interpolation[key][1]
            return max(0.0, coefficients[0]*instructions/1e9+coefficients[1]*misses/1e8)

        stack.enter_context(patch.object(work_model, 'predict_cost', cached_cost))
        # These objects are acyclic. Reference counting still frees released
        # runs immediately; scanning all surviving event dictionaries adds no work.
        stack.enter_context(patch.object(work_model, 'gc', SimpleNamespace(collect=lambda: 0)))
        for name in ('load_run', 'annotate', 'train', 'generate', 'build_mpi_graph'):
            stack.enter_context(patch.object(work_model, name, timed(name, getattr(work_model, name))))
        stack.enter_context(patch.object(work_model, 'freeze_model', timed('freeze_model', freeze_model)))
        try:
            yield
        finally:
            stats['native_phases_s'] = dict(times)
            stats['native_acceleration'] = dict(shared_normal_equations=True,
                explicit_cycle_scans=False, template_format='pickle-v4',
                prepared_raw_inputs=prepared, parse_workers=min(workers, len(directories)))
