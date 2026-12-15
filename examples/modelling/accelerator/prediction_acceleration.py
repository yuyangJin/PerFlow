"""Exact acceleration adapters for the existing application predictors.

The original public predictors still select profiles and aggregate the results.
No draws are removed and no already-computed application prediction is loaded.
"""
from contextlib import contextmanager
import copy
from functools import wraps
import gc
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor
import random

from .compiled_schedule import CompiledSchedule


@contextmanager
def pause_cyclic_gc():
    """Pause cycle scans while processing these acyclic model/graph objects.

    Reference counting remains active. Restore the caller's collector state,
    including when prediction raises. This does not cache any prediction.
    """
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


def _without_cycle_scans(function):
    @wraps(function)
    def invoke(*args, **kwargs):
        with pause_cyclic_gc():
            return function(*args, **kwargs)
    return invoke


class _Compiled(Exception):
    def __init__(self, graph, calls, gates):
        self.graph, self.calls, self.gates = graph, calls, gates


class CompiledBlockEvaluator:
    """Build each phase topology once, updating costs and arrivals thereafter."""
    def __init__(self, backend, capture_callback=None):
        self.backend = backend
        self.original = backend.evaluate_block
        self.phases = {}
        self.cost_profiles = {}
        self.evaluations = 0
        self.model = None
        self.capture_callback = capture_callback

    def _compile(self, model, label):
        original_class = self.backend.DependencyGraph
        class CaptureGraph(original_class):
            def evaluate_mpi_progress(graph, calls, gates):
                raise _Compiled(graph, calls, gates)
        self.backend.DependencyGraph = CaptureGraph
        try:
            self.original(model, label, 0, [0.] * len(model['templates'][label]))
        except _Compiled as captured:
            nodes, calls = captured.graph.nodes, captured.calls
            schedule = CompiledSchedule(nodes, calls, captured.gates)
        else:
            raise ValueError('Backend did not expose its dependency schedule')
        finally:
            self.backend.DependencyGraph = original_class
        ranks = len(model['templates'][label])
        work = [[] for _ in range(ranks)]
        previous = []
        ends = [-1] * ranks
        apis = {api for _, _, api, _ in calls}
        for node, record in enumerate(nodes):
            if record['kind'] == 'compute':
                work[record['rank']].append(node)
            if record['kind'] == 'previous_step':
                previous.append((record['rank'], node))
            if record['kind'] == 'compute' or node in apis:
                ends[record['rank']] = node
        if any(len(work[r]) != len(model['templates'][label][r]) for r in range(ranks)):
            raise ValueError('Work nodes differ from template structure')
        prepared = dict(schedule=schedule, work=work, previous=previous, ends=ends,
            calls=[(rank, w, api) for rank, w, api, _ in calls],
            messages=sum(n['kind'] == 'message_transfer' for n in nodes))
        if self.capture_callback is not None:
            prepared.update(node_metadata=nodes, graph_class=original_class)
        self.phases[label] = prepared
        return prepared

    def __call__(self, model, label, profile, starts):
        if self.model is None:
            self.model = model
        elif self.model is not model:
            raise ValueError('A compiled evaluator belongs to one immutable model')
        prepared = self.phases.get(label) or self._compile(model, label)
        key = (label, profile)
        cached = self.cost_profiles.get(key)
        if cached is None:
            costs = list(prepared['schedule'].default_costs)
            compute = []
            for rank, row in enumerate(model['templates'][label]):
                for index, event in enumerate(row):
                    costs[prepared['work'][rank][index]] = event['instructions'] * model['unit_cost_profiles'][label][profile][rank][index]
                compute.append(sum(costs[n] for n in prepared['work'][rank]))
            cached = (tuple(costs), tuple(compute))
            self.cost_profiles[key] = cached
        costs = list(cached[0])
        for rank, node in prepared['previous']:
            costs[node] = starts[rank]
        solution = prepared['schedule'].solve(costs, trace=self.capture_callback is not None)
        finish = solution['finish']
        if self.capture_callback is not None:
            graph = prepared['graph_class']()
            graph.nodes = [dict(n, cost=costs[i], deps=set(prepared['schedule'].dependencies[i]))
                           for i, n in enumerate(prepared['node_metadata'])]
            for node, opportunity in solution.get('progress_edges', ()):
                graph.nodes[node]['deps'].add(opportunity)
            self.capture_callback(graph, solution, model['templates'][label])
        mpi = [0.] * len(starts)
        for rank, work, api in prepared['calls']:
            mpi[rank] += finish[api] - finish[work]
        self.evaluations += 1
        return dict(compute=list(cached[1]), mpi=mpi, ends=[finish[n] for n in prepared['ends']],
                    messages=prepared['messages'], nodes=prepared['schedule'].size)


@contextmanager
def compiled_blocks(backend, capture_callback=None):
    evaluator = CompiledBlockEvaluator(backend, capture_callback)
    original = backend.evaluate_block
    backend.evaluate_block = evaluator
    with pause_cyclic_gc():
        try:
            yield evaluator
        finally:
            backend.evaluate_block = original


_worker_context = None


def _init_amss_worker():
    global _worker_context
    backend, model, base = _worker_context
    _worker_context = (backend, model, copy.deepcopy(base))


def _amss_draw(choices):
    backend, model, events = _worker_context
    for rank, row in enumerate(events):
        prefix = len(model['templates'][rank]['prefix'])
        width = len(model['templates'][rank]['step'])
        for step, profile in enumerate(choices):
            for i, rate in enumerate(model['joint_step_unit_cost_profiles'][profile][rank]):
                row[prefix + step * width + i]['unit_instruction_cost_s'] = rate
    return backend.evaluate(model, events, diagnostics=True), os.getpid()


@_without_cycle_scans
def predict_amss(backend, model, steps, workers=1, base_events=None, stats=None):
    """Parallelize independent draws and reuse event storage, preserving order."""
    global _worker_context
    if workers < 1:
        raise ValueError('workers must be positive')
    base = backend.instantiate(model, steps) if base_events is None else base_events
    generator = random.Random(model['ensemble']['seed'])
    choices = [[generator.randrange(len(model['joint_step_unit_cost_profiles'])) for _ in range(steps-1)]
               for _ in range(model['ensemble']['draws'])]
    saved_context = _worker_context
    _worker_context = (backend, model, base)
    try:
        if workers == 1:
            _init_amss_worker()
            results = [_amss_draw(selection) for selection in choices]
        else:
            context = multiprocessing.get_context('fork')
            with ProcessPoolExecutor(max_workers=workers, mp_context=context, initializer=_init_amss_worker) as pool:
                results = list(pool.map(_amss_draw, choices))
    finally:
        _worker_context = saved_context
    worker_pids = {pid for _, pid in results}
    results = [result for result, _ in results]
    original_copy, original_evaluate = backend.copy, backend.evaluate
    reuse = copy.deepcopy(base)
    result_iterator = iter(results)
    class ReuseCopy:
        def deepcopy(self, value, *args, **kwargs):
            return reuse if value is base else original_copy.deepcopy(value, *args, **kwargs)
        def __getattr__(self, name):
            return getattr(original_copy, name)
    def completed_draw(*args, **kwargs):
        return next(result_iterator)
    backend.copy = ReuseCopy()
    backend.evaluate = completed_draw
    try:
        # Keep the original profile-selection and aggregation implementation.
        result = backend.predict_v2(model, steps, base_events=base)
        if next(result_iterator, None) is not None:
            raise ValueError('Backend draw count changed')
        if stats is not None:
            stats.update(draws=len(choices), workers=len(worker_pids), event_storage='reused per worker',
                         original_aggregation=True, frozen_prediction_read=False)
        return result
    finally:
        backend.copy, backend.evaluate = original_copy, original_evaluate


def _init_lulesh_worker():
    global _worker_context
    backend, model, steps = _worker_context
    _worker_context = (backend, model, steps, CompiledBlockEvaluator(backend))


def _lulesh_draw(index):
    backend, model, steps, evaluator = _worker_context
    original_random, original_block = backend.random, backend.evaluate_block
    blocks = []
    class RandomOffset:
        def Random(self, seed=None):
            if not isinstance(seed, int):
                raise ValueError('A fixed integer seed is required')
            return original_random.Random(seed + index)
        def __getattr__(self, name):
            return getattr(original_random, name)
    def record_block(model_arg, label, profile, starts):
        result = evaluator(model_arg, label, profile, starts)
        blocks.append((label, profile, tuple(starts), result))
        return result
    backend.random, backend.evaluate_block = RandomOffset(), record_block
    try:
        backend.predict(model, steps, draws=1)
    finally:
        backend.random, backend.evaluate_block = original_random, original_block
    return dict(blocks=blocks, pid=os.getpid(), compiled_phases=len(evaluator.phases),
                cached_profiles=len(evaluator.cost_profiles))


@_without_cycle_scans
def predict_lulesh(backend, model, steps, draws=3, workers=1, stats=None):
    """Reuse phase topology and optionally execute independent draws in parallel."""
    global _worker_context
    if workers < 1 or draws < 1:
        raise ValueError('workers and draws must be positive')
    saved_context = _worker_context
    _worker_context = (backend, model, steps)
    try:
        if workers == 1:
            _init_lulesh_worker()
            results = [_lulesh_draw(index) for index in range(draws)]
        else:
            context = multiprocessing.get_context('fork')
            with ProcessPoolExecutor(max_workers=min(workers, draws), mp_context=context,
                                     initializer=_init_lulesh_worker) as pool:
                results = list(pool.map(_lulesh_draw, range(draws)))
    finally:
        _worker_context = saved_context
    iterator = iter(block for draw in results for block in draw['blocks'])
    original = backend.evaluate_block
    replayed = 0
    def completed_block(model_arg, label, profile, starts):
        nonlocal replayed
        expected_label, expected_profile, expected_starts, result = next(iterator)
        if (label, profile, tuple(starts)) != (expected_label, expected_profile, expected_starts):
            raise ValueError('Profile selection or arrival state differs from the original predictor')
        replayed += 1
        return result
    backend.evaluate_block = completed_block
    try:
        result = backend.predict(model, steps, draws=draws)
        if next(iterator, None) is not None:
            raise ValueError('Backend iteration count changed')
        if stats is not None:
            stats.update(draws=draws, workers=len({r['pid'] for r in results}),
                         compiled_phases_per_draw=[r['compiled_phases'] for r in results],
                         replayed_blocks=replayed, original_aggregation=True,
                         frozen_prediction_read=False)
        return result
    finally:
        backend.evaluate_block = original
