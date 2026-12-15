"""Offline, lossless decoding of raw native training events; never fit a model."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import multiprocessing
import os
from pathlib import Path
import pickle
import time
from demo_common import activate_backend, prepare_inputs, read, save, sha


def prepare_run(directory):
    from perflow.analysis.work_model import load_run
    run = load_run(directory)
    # Keep original raw data and every typed event, without fitting/aggregation.
    run['directory'] = '.'
    path = Path(directory)/'prepared-native.pickle'
    with path.open('wb') as stream:
        pickle.dump(run, stream, protocol=4)
    return str(path), sha(path), sum(map(len, run['traces']))


def main():
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Prepare raw training data through Slurm')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=8)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error('workers must be positive')
    if args.output.exists() or args.output.with_name(args.output.name+'.sha256').exists():
        raise ValueError('Prepared input already exists; use a new output directory')
    started = time.monotonic()
    temporary = args.output.with_name(args.output.name+'.preparing-'+os.environ['SLURM_JOB_ID'])
    manifest, archive_sha = prepare_inputs(args.archive, temporary)
    if manifest['case'] != 'lulesh-single':
        raise ValueError('Native preparation only applies to lulesh-single')
    original_manifest_sha = sha(temporary/'manifest.json')
    activate_backend('lulesh-single')
    directories = [temporary/'collection'/f'P{p}'/f'rep{rep}'
                   for p in manifest['configuration']['training_processes'] for rep in (1,2,3)]
    with ProcessPoolExecutor(max_workers=min(args.workers, len(directories)),
                             mp_context=multiprocessing.get_context('fork')) as pool:
        prepared = list(pool.map(prepare_run, directories))
    for path, digest, events in prepared:
        path = Path(path)
        manifest['files'].append(dict(path=str(path.relative_to(temporary)), sha256=digest, bytes=path.stat().st_size))
        print('PREPARED_RAW_EVENTS', str(path.relative_to(temporary)), events, flush=True)
    manifest['prepared_raw_training'] = dict(schema=1, source_archive_sha256=archive_sha,
        source_manifest_sha256=original_manifest_sha, original_raw_files_retained=True,
        all_events_retained=True, models_included=False, predictions_included=False,
        preparation_s=time.monotonic()-started)
    save(temporary/'manifest.json', manifest)
    digest = sha(temporary/'manifest.json')
    temporary.rename(args.output)
    args.output.with_name(args.output.name+'.sha256').write_text(digest+'  manifest.json\n')
    print('PREPARED_TRAINING='+str(args.output), flush=True)
    print('PREPARATION_SECONDS='+str(time.monotonic()-started), flush=True)


if __name__ == '__main__':
    main()
