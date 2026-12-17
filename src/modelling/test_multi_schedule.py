"""Compare all node times with the original evaluator, including MPI progress."""
import copy
import os
import random
import unittest
from demo_common import activate_backend
activate_backend('lulesh-multi')
from perflow.analysis import dependency_model
from perflow.analysis.dependency_model import DependencyGraph, build_mpi_graph
from accelerator.compiled_schedule_native import NativeCompiledSchedule

def event(function,work=0,peer=-1,request=0,completed=()):
    return dict(function=function,work=work,peer=peer,tag=42,bytes=8,
                request_id=request,completed_requests=completed)


class CompiledScheduleTest(unittest.TestCase):
    def test_random_dags_preserve_all_node_times(self):
        for seed in range(40):
            rng=random.Random(seed)
            order=list(range(30));rng.shuffle(order)
            graph=DependencyGraph()
            for _ in order:graph.node('work',rng.randrange(30)/8)
            for i,node in enumerate(order):
                graph.nodes[node]['deps'].update(rng.sample(order[:i],min(i,rng.randrange(4))))
            engine=NativeCompiledSchedule(graph.nodes)
            self.assertEqual(engine.solve(trace=False),{k:v for k,v in graph.evaluate().items() if k in ('start','finish')})

    def capture(self,traces):
        state={}
        class CapturingGraph(DependencyGraph):
            def evaluate_mpi_progress(graph,calls,gates):
                state.update(nodes=copy.deepcopy(graph.nodes),calls=calls,gates=gates,
                             engine=NativeCompiledSchedule(graph.nodes,calls,gates))
                return super().evaluate_mpi_progress(calls,gates)
        original=dependency_model.DependencyGraph
        dependency_model.DependencyGraph=CapturingGraph
        try:
            build_mpi_graph(traces,lambda r,e:e['work'],lambda r,e:0,
                lambda s,r,p:2,lambda e,p:0,receiver_progress=lambda s,r,p:True)
        finally:
            dependency_model.DependencyGraph=original
        return state

    def compare_repeated_costs(self,state):
        nodes=state['nodes'];engine=state['engine']
        before=engine.dependencies
        for seed in range(20):
            rng=random.Random(seed)
            graph=DependencyGraph();graph.nodes=copy.deepcopy(nodes)
            costs=[rng.randrange(0,50)/8 if n['kind']=='compute' else n['cost'] for n in nodes]
            for n,cost in zip(graph.nodes,costs):n['cost']=cost
            expected=graph.evaluate_mpi_progress(state['calls'],state['gates'])
            actual=engine.solve(costs,trace=False)
            self.assertEqual(actual['start'],expected['start'])
            self.assertEqual(actual['finish'],expected['finish'])

            self.assertEqual(engine.dependencies,before)

    def test_changed_costs_recompute_receiver_opportunities(self):
        traces=[
            [event('MPI_Irecv',peer=1,request=1),event('MPI_Isend',3,1,2),
             event('MPI_Waitall',completed=[2]),event('MPI_Wait',completed=[1])],
            [event('MPI_Irecv',peer=0,request=1),event('MPI_Irecv',peer=2,request=2),
             event('MPI_Isend',1,0,3),event('MPI_Isend',0,2,4),event('MPI_Waitall',completed=[3,4]),
             event('MPI_Wait',completed=[1]),event('MPI_Wait',2,completed=[2])],
            [event('MPI_Irecv',peer=1,request=1),event('MPI_Isend',5,1,2),
             event('MPI_Waitall',completed=[2]),event('MPI_Wait',completed=[1])]]
        self.compare_repeated_costs(self.capture(traces))

    def test_null_wait_does_not_become_a_progress_opportunity(self):
        traces=[[event('MPI_Isend',3,1,1),event('MPI_Wait',completed=[1])],
                [event('MPI_Irecv',peer=0,request=1),event('MPI_Waitall',4),event('MPI_Wait',6,completed=[1])]]
        self.compare_repeated_costs(self.capture(traces))

    def test_future_data_cannot_use_a_completed_barrier(self):
        traces=[]
        for rank,work in enumerate((5,10)):
            traces.append([event('MPI_Irecv',peer=1-rank,request=1),event('MPI_Barrier'),
                event('MPI_Isend',work,1-rank,2),event('MPI_Waitall',completed=[2]),event('MPI_Wait',completed=[1])])
        self.compare_repeated_costs(self.capture(traces))

    def test_invalid_costs_and_cycles_are_rejected(self):
        graph=DependencyGraph();a=graph.node('a');b=graph.node('b',dependencies=[a])
        engine=NativeCompiledSchedule(graph.nodes)
        for costs in ([1],[-1,1],[float('nan'),1],[float('inf'),1]):
            with self.assertRaises(ValueError):engine.solve(costs,trace=False)
        graph.nodes[a]['deps'].add(b)
        with self.assertRaisesRegex(ValueError,'cycle'):NativeCompiledSchedule(graph.nodes).solve(trace=False)



if __name__=='__main__':
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Run through Slurm')
    unittest.main()
