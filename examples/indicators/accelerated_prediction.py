"""Run an existing frozen predictor with optional exact acceleration.

The backend directory must contain the original application-specific scripts.
Use trusted model files: the LULESH frozen format contains Python pickle data.
"""
import argparse
import gzip
import hashlib
import importlib
import json
import os
from pathlib import Path
import pickle
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'python'))
from perflow.analysis.prediction_acceleration import predict_amss, predict_lulesh


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def main():
    started = time.monotonic()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--application', choices=['amss', 'lulesh'], required=True)
    parser.add_argument('--backend-dir', type=Path, required=True)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--steps', type=int, required=True)
    parser.add_argument('--draws', type=int, default=3,
                        help='LULESH draws; AMSS uses the ensemble in its frozen model')
    parser.add_argument('--workers', type=int, default=1)
    parser.add_argument('--mode', choices=['legacy', 'accelerated'], default='accelerated')
    parser.add_argument('--output', type=Path, required=True,
                        help='New output directory; existing directories are rejected')
    args = parser.parse_args()
    if min(args.steps, args.draws, args.workers) < 1:
        parser.error('steps, draws and workers must be positive')
    if args.workers > 1 and sys.platform != 'linux':
        parser.error('Parallel execution currently requires Linux fork workers')
    if hasattr(os, 'sched_getaffinity') and args.workers > len(os.sched_getaffinity(0)):
        parser.error('workers exceeds the process CPU allocation')
    sys.path.insert(0, str(args.backend_dir.resolve()))
    backend = importlib.import_module('communication_model' if args.application == 'amss' else 'time_model')
    if args.application == 'amss':
        model = json.loads(args.model.read_text(encoding='utf-8'))
    else:
        with gzip.open(args.model, 'rb') as stream:
            model = pickle.load(stream)
    args.output.mkdir(parents=True, exist_ok=False)
    loaded_s = time.monotonic() - started
    stats = {}
    begin = time.monotonic()
    if args.application == 'amss':
        result = (backend.predict_v2(model, args.steps) if args.mode == 'legacy' else
                  predict_amss(backend, model, args.steps, workers=args.workers, stats=stats))
    else:
        result = (backend.predict(model, args.steps, draws=args.draws) if args.mode == 'legacy' else
                  predict_lulesh(backend, model, args.steps, draws=args.draws,
                                 workers=args.workers, stats=stats))
    prediction_s = time.monotonic() - begin
    prediction_path = args.output / 'prediction.json'
    prediction_path.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    saved_s = time.monotonic() - started
    record = dict(application=args.application, mode=args.mode, steps=args.steps,
                  workers_requested=args.workers, stats=stats,
                  model_import_and_load_s=loaded_s, prediction_s=prediction_s,
                  load_predict_save_s=saved_s, slurm_job_id=os.environ.get('SLURM_JOB_ID'),
                  model=str(args.model.resolve()), model_sha256=sha256(args.model),
                  backend=str(Path(backend.__file__).resolve()),
                  backend_sha256=sha256(Path(backend.__file__)),
                  prediction_sha256=sha256(prediction_path), reference_prediction_read=False)
    (args.output / 'timing.json').write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(record), flush=True)


if __name__ == '__main__':
    main()
