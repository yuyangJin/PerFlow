"""Check arithmetic and MPI causality against the frozen reference backend."""
import copy
import json
import os
from pathlib import Path
import pickle
import random
import tempfile
import unittest
from demo_common import activate_backend

activate_backend('lulesh-single')
from perflow.analysis import dependency_model, work_quantity_model
from accelerator.native_acceleration import nnls, freeze_model
from accelerator.native_schedule import builder, executable


class NativeAcceleration(unittest.TestCase):
    def test_active_set_results_are_exact(self):
        generator = random.Random(7021)
        for width in range(1, 7):
            for singular in (False, True):
                features = [[generator.uniform(-1, 5) for _ in range(width)] for _ in range(18)]
                if singular and width > 1:
                    for row in features:
                        row[-1] = row[0]
                values = [generator.random()*9 for _ in features]
                weights = [generator.random()+.01 for _ in features]
                self.assertEqual(nnls(features, values, weights), work_quantity_model.nnls(features, values, weights))

    def test_every_template_field_survives_binary_storage(self):
        templates = [[dict(event=1, peer=3, compute_s=.125, instructions=2**60+3,
                           completed_requests=[1, 2], phase='MPI_Wait:0x123')]]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'model.json'
            frozen = freeze_model(dict(test=True), templates, path)
            with (Path(directory)/frozen['parameters']['template_file']).open('rb') as stream:
                self.assertEqual(pickle.load(stream), templates)

    def test_compact_scheduler_matches_request_progress_and_collective_results(self):
        stats = {}
        compiled = builder(executable(stats), stats)
        for ranks in (2, 3, 8):
            for seed in (0, 1, 7):
                generator = random.Random(seed)
                traces = []
                for rank in range(ranks):
                    events = []
                    def add(function, peer=-1, request=0, completed=(), size=8192):
                        events.append(dict(event=len(events)+1, function=function, peer=peer, tag=1024,
                            request_id=request, completed_requests=list(completed), bytes=size,
                            phase=function+':phase', compute_s=generator.random()/100 if seed else 0.))
                    for step in range(4):
                        add('MPI_Irecv', (rank-1)%ranks, step*2+1)
                        add('MPI_Isend', (rank+1)%ranks, step*2+2)
                        add('MPI_Waitall', completed=(step*2+1, step*2+2))
                        add(('MPI_Allreduce', 'MPI_Reduce', 'MPI_Barrier')[step%3], size=8)
                    add('COMPUTE_TAIL')
                    traces.append(events)
                for eager in (0, 8192):
                    for progress in (None, lambda send, receive, count: True):
                        arguments = dict(eager_bytes=eager, receiver_progress=progress)
                        callbacks = (lambda rank, event: event['compute_s'],
                            lambda rank, event: .00003, lambda send, receive, count: .0002,
                            lambda event, count: .0001)
                        expected = dependency_model.build_mpi_graph(traces, *callbacks, **arguments)[1]
                        actual = compiled(traces, *callbacks, **arguments)[1]
                        self.assertEqual(actual, {key: expected[key] for key in actual},
                                         (ranks, seed, eager, progress is not None))


if __name__ == '__main__':
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Run checks through Slurm')
    unittest.main()
