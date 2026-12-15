"""Encode the same native dependency graph for a compact C++ evaluator."""
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time

KINDS = {name: i for i, name in enumerate(('COMPUTE_TAIL', 'MPI_Isend', 'MPI_Irecv',
    'MPI_Wait', 'MPI_Waitall', 'MPI_Waitany', 'MPI_Allreduce', 'MPI_Reduce', 'MPI_Barrier'))}
RECORD = struct.Struct('<iiiiiQQdddII')


def executable(stats):
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Build and execute through Slurm')
    source = Path(__file__).with_suffix('.cpp')
    fingerprint = hashlib.sha256(source.read_bytes()).hexdigest()[:20]
    cache = Path(__file__).resolve().parents[3] / 'build/modelling-native'
    cache.mkdir(parents=True, exist_ok=True)
    binary = cache / ('native-schedule-'+fingerprint)
    if not binary.exists():
        begin = time.monotonic()
        staging = binary.with_name(binary.name+'.'+str(os.getpid()))
        subprocess.run(['g++', '-std=c++17', '-O3', '-ffp-contract=off', str(source), '-o', str(staging)], check=True)
        staging.replace(binary)
        stats['native_schedule_compile_s'] = time.monotonic()-begin
    return binary


def builder(binary, stats):
    def build(events_by_rank, compute_cost, local_api_cost, transfer_cost, collective_cost,
              eager_bytes=0, diagnostics=False, receiver_progress=None):
        if diagnostics:
            raise ValueError('Compact evaluator is for numeric prediction, not diagnostic Timeline export')
        started = time.monotonic()
        phases = {}
        incoming = defaultdict(list)
        for rank, events in enumerate(events_by_rank):
            for event in events:
                phases.setdefault(event.get('phase', event['function']), len(phases))
                if event['function'] == 'MPI_Irecv' and event['peer'] >= 0:
                    incoming[(event['peer'], rank, event['tag'])].append(event)
        incoming = {key: iter(events) for key, events in incoming.items()}
        ranks = len(events_by_rank)
        with tempfile.TemporaryDirectory(prefix='schedule-', dir=binary.parent) as temporary:
            temporary = Path(temporary)
            with (temporary/'input.bin').open('wb', buffering=2**20) as stream:
                stream.write(b'PFNS0001'+struct.pack('<III', ranks, len(phases), receiver_progress is not None))
                for rank, events in enumerate(events_by_rank):
                    stream.write(struct.pack('<Q', len(events)))
                    for event in events:
                        name = event['function']
                        if name not in KINDS:
                            raise ValueError('Unsupported dependency operation: '+name)
                        service, gate = 0.0, 0
                        if name == 'MPI_Isend' and event['peer'] >= 0:
                            try:
                                receive = next(incoming[(rank, event['peer'], event['tag'])])
                            except (KeyError, StopIteration) as error:
                                raise ValueError('Unmatched message count') from error
                            service = transfer_cost(event, receive, ranks)
                            gate = int(receiver_progress is not None and receiver_progress(event, receive, ranks))
                            if event['bytes'] <= eager_bytes:
                                gate |= 2
                        elif name in ('MPI_Allreduce', 'MPI_Reduce', 'MPI_Barrier'):
                            service = collective_cost(event, ranks)
                        completed = event.get('completed_requests', [])
                        if isinstance(completed, str):
                            completed = [int(i) for i in completed.split(';') if i]
                        stream.write(RECORD.pack(KINDS[name], event['peer'], event['tag'],
                            phases[event.get('phase', name)], gate, event.get('request_id', 0), event['bytes'],
                            compute_cost(rank, event), local_api_cost(rank, event) if name != 'COMPUTE_TAIL' else 0.,
                            service, len(completed), event['event']))
                        if completed:
                            stream.write(struct.pack('<'+'Q'*len(completed), *completed))
            stats['native_schedule_encode_s'] = time.monotonic()-started
            begin = time.monotonic()
            subprocess.run([str(binary), str(temporary/'input.bin'), str(temporary/'output.json')], check=True)
            stats['native_schedule_solve_s'] = time.monotonic()-begin
            result = json.loads((temporary/'output.json').read_text())
        result['components'] = dict(zip(phases, result['components']))
        if receiver_progress is None:
            result.pop('receiver_progress_gated_messages')
        return None, result
    return build
