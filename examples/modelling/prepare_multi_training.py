"""Prepare lossless decoded multi-node training records, without model fitting."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import gc
import json
import multiprocessing
import os
from pathlib import Path
import pickle
import time
from demo_common import prepare_inputs, save, sha


def decode(path):
    gc.disable()
    path=Path(path)
    row=json.loads(path.read_text())
    target=path.with_suffix('.raw.pickle')
    with target.open('wb') as stream:pickle.dump(row,stream,protocol=4)
    return str(target),sha(target),len(row['events'])


def main():
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Prepare data through Slurm')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--workers',type=int,default=8)
    args=parser.parse_args()
    if args.workers<1:parser.error('workers must be positive')
    if args.output.exists() or args.output.with_name(args.output.name+'.sha256').exists():raise ValueError('Use a new preparation output directory')
    started=time.monotonic();temporary=args.output.with_name(args.output.name+'.preparing-'+os.environ['SLURM_JOB_ID'])
    manifest,archive_sha=prepare_inputs(args.archive,temporary)
    if manifest['case'] not in ('lulesh-multi','amss-multi'):raise ValueError('Expected multi-node archive')
    original_sha=sha(temporary/'manifest.json');configuration=manifest['configuration']
    paths=[temporary/'collection'/configuration['application']/f'I{steps}'/f'rep{rep}'/'trace/measurement'/f'rank_{rank}.json'
           for steps in configuration['training_steps'] for rep in (1,2,3) for rank in range(configuration['processes'])]
    events=0
    with ProcessPoolExecutor(max_workers=args.workers,mp_context=multiprocessing.get_context('fork')) as pool:
        for path,digest,count in pool.map(decode,paths,chunksize=8):
            path=Path(path);events+=count
            manifest['files'].append(dict(path=str(path.relative_to(temporary)),sha256=digest,bytes=path.stat().st_size))
    manifest['prepared_raw_training']=dict(schema=1,source_archive_sha256=archive_sha,
        source_manifest_sha256=original_sha,original_raw_files_retained=True,all_events_retained=True,
        models_included=False,predictions_included=False,rank_records=len(paths),events=events,
        preparation_s=time.monotonic()-started)
    save(temporary/'manifest.json',manifest);digest=sha(temporary/'manifest.json')
    temporary.rename(args.output)
    args.output.with_name(args.output.name+'.sha256').write_text(digest+'  manifest.json\n')
    print('PREPARED_TRAINING='+str(args.output),flush=True)
    print('RAW_RECORDS='+str(len(paths))+' EVENTS='+str(events),flush=True)
    print('PREPARATION_SECONDS='+str(time.monotonic()-started),flush=True)


if __name__=='__main__':main()
