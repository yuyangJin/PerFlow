"""Measure the unchanged native backend against existing raw training inputs."""
import argparse
from collections import defaultdict
from contextlib import ExitStack, contextmanager
import gc
import json
import os
from pathlib import Path
import time
from unittest.mock import patch

from demo_common import activate_backend, read, save
from accelerator.prediction_acceleration import pause_cyclic_gc


def main():
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Submit through Slurm')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    activate_backend('lulesh-single')
    from perflow.analysis import work_model as backend
    from perflow.analysis.platform_costs import attach_calibration
    from perflow.analysis.mpi_progress import calibrate_progress, attach_progress
    inputs = args.model / 'inputs'
    configuration = read(args.model / 'freeze.json')['configuration']
    directories = [str(inputs / 'collection' / f'P{p}' / f'rep{rep}')
                   for p in configuration['training_processes'] for rep in (1, 2, 3)]
    totals = defaultdict(float)
    counts = defaultdict(int)

    def instrument(label, function):
        def invoke(*a, **kw):
            started = time.monotonic()
            try:
                return function(*a, **kw)
            finally:
                elapsed = time.monotonic() - started
                totals[label] += elapsed
                counts[label] += 1
                if label in ('load_run', 'annotate', 'freeze_model', 'generate', 'build_mpi_graph'):
                    print('PROFILE_PHASE', label, elapsed, flush=True)
        return invoke

    started = time.monotonic()
    with ExitStack() as stack, pause_cyclic_gc():
        for name in ('load_run', 'annotate', 'fit_phase_work', 'fit_cost', 'calibrate_phase_mix',
                     'calibrate_origin_cost', 'training_manifest', 'freeze_model', 'generate', 'build_mpi_graph'):
            stack.enter_context(patch.object(backend, name, instrument(name, getattr(backend, name))))
        stack.enter_context(patch.object(gc, 'collect', instrument('explicit_gc', gc.collect)))
        begin = time.monotonic()
        model, templates = backend.train(directories, 32)
        totals['train_total'] = time.monotonic() - begin
        backend.calibrate_variability(model, templates)
        model = attach_calibration(model, str(inputs / 'platform/placements'), str(inputs / 'platform/platform-links.json'))
        model = attach_progress(model, calibrate_progress(str(inputs / 'platform/exchange-progress.json')))
        backend.freeze_model(model, templates, args.output / 'model.json')
        totals['build_and_save_total'] = time.monotonic() - started
        prediction = backend.predict(model, templates, configuration['processes'])
        expected = read(args.model / 'prediction.json')
        # The original native predictor does not include a model hash in its direct return.
        expected.pop('model_sha256', None)
        if prediction != expected:
            raise ValueError('Profile run prediction differs from the original numerical result')
    save(args.output / 'profile.json', dict(totals=dict(totals), counts=dict(counts),
                                          prediction_exact=True, total_s=time.monotonic()-started))
    print('PROFILE_COMPLETE', json.dumps(read(args.output / 'profile.json')), flush=True)


if __name__ == '__main__':
    main()
