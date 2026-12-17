"""I/O acceleration around the unchanged multi-node training backends."""
from contextlib import contextmanager
from pathlib import Path
import pickle
import time
from types import SimpleNamespace
from unittest.mock import patch


def signature(event):
    return (event['function'],event['bytes'],event['site'],event['peer'],event['tag'],event['root'],len(event['completed']))


@contextmanager
def accelerate_multi(backend,stats,workers=8):
    original_train=backend.train;original_read=backend.read
    def train(collection,app):
        if app in ('lulesh','amss'):
            from .multi_training import train as parallel_train
            started=time.monotonic()
            try:return parallel_train(collection,backend.CASES[app],workers,app)
            finally:stats['multi_training']=dict(train_s=time.monotonic()-started,workers=workers,rank_parallel=True)
        cache={};metrics=dict(rank_records=0,rank_cache_hits=0,decoded_records=0,read_s=0.0)
        def cached_read(path):
            path=Path(path)
            if path.name.startswith('rank_') and path.suffix=='.json':
                key=str(path)
                if key in cache:
                    metrics['rank_cache_hits']+=1
                    return cache[key]
                started=time.monotonic();prepared=path.with_suffix('.raw.pickle')
                if prepared.exists():
                    with prepared.open('rb') as stream:row=pickle.load(stream)
                    metrics['decoded_records']+=1
                else:row=original_read(path)
                metrics['read_s']+=time.monotonic()-started
                metrics['rank_records']+=1;cache[key]=row
                return row
            return original_read(path)
        started=time.monotonic()
        try:
            with patch.object(backend,'read',cached_read),patch.object(backend,'signature',signature):
                return original_train(collection,app)
        finally:
            stats['multi_training']=dict(metrics,train_s=time.monotonic()-started)
            cache.clear()
    with patch.object(backend,'train',train):yield


@contextmanager
def accelerate_recipe_copy(replay,stats):
    # The original loop changes only scalar keys and replaces completed with a
    # fresh list. Other event values are read-only; a shallow copy is equivalent.
    started=time.monotonic()
    with patch.object(replay,'copy',SimpleNamespace(deepcopy=lambda event:event.copy())):
        try:yield
        finally:stats['mpi_recipe_and_replay_s']=time.monotonic()-started
