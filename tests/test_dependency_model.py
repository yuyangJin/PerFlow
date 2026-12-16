import pathlib,sys,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'python'))
from perflow.analysis.dependency_model import DependencyGraph,build_mpi_graph

def event(function,work=0,peer=-1,request=0,completed=()):
    return dict(function=function,work=work,peer=peer,tag=42,bytes=8,request_id=request,completed_requests=completed)

class DependencyModelTest(unittest.TestCase):
    def evaluate(self,traces):
        return build_mpi_graph(traces,lambda r,e:e['work'],lambda r,e:0,
                               lambda s,r,p:2,lambda e,p:1)[1]

    def test_early_receiver_waits_on_sender(self):
        result=self.evaluate([
            [event('MPI_Isend',3,1,1),event('MPI_Wait',completed=[1])],
            [event('MPI_Irecv',1,0,1),event('MPI_Wait',completed=[1])]])
        self.assertEqual(result['program_s'],5)
        self.assertEqual(result['communication_s'],[2,4])
        self.assertEqual(result['compute_s'],[3,1])

    def test_nonblocking_transfer_overlaps_compute(self):
        result=self.evaluate([
            [event('MPI_Isend',3,1,1),event('MPI_Wait',completed=[1])],
            [event('MPI_Irecv',0,0,1),event('MPI_Wait',4,completed=[1])]])
        self.assertEqual(result['program_s'],5)  # neither 4+2 nor 3+4+2
        self.assertEqual(result['communication_s'],[2,1])

    def test_collective_wait_is_a_predecessor_constraint(self):
        result=self.evaluate([[event('MPI_Allreduce',3)],[event('MPI_Allreduce',1)]])
        self.assertEqual(result['program_s'],4)
        self.assertEqual(result['communication_s'],[1,3])

    def test_missing_request_is_rejected(self):
        with self.assertRaisesRegex(ValueError,'Unmatched'):
            self.evaluate([[event('MPI_Wait',completed=[99])]])

    def test_wait_is_attributed_to_the_producing_rank(self):
        traces=[[event('MPI_Isend',3,1,1),event('MPI_Wait',completed=[1])],
                [event('MPI_Irecv',1,0,1),event('MPI_Wait',completed=[1])]]
        graph,result=build_mpi_graph(traces,lambda r,e:e['work'],lambda r,e:0,
                                    lambda s,r,p:0,lambda e,p:0,diagnostics=True)
        cause=next(c for c in result['waiting_causes'] if c['rank']==1)
        self.assertEqual(cause['origin_rank'],0)
        self.assertEqual(cause['origin_kind'],'compute')
        self.assertEqual(cause['dependency_wait_s'],2)
        self.assertEqual(sum(v['compute_s'][0] for v in result['components'].values()),result['compute_s'][0])
        self.assertEqual(sum(v['communication_s'][1] for v in result['components'].values()),result['communication_s'][1])

    def test_immediate_request_cannot_silently_drop_message_dependency(self):
        with self.assertRaisesRegex(ValueError,'null request'):
            self.evaluate([[event('MPI_Isend',peer=1)],[event('MPI_Irecv',peer=0)]])

    def test_cycles_are_rejected(self):
        graph=DependencyGraph(); first=graph.node('a'); second=graph.node('b',dependencies=[first])
        graph.nodes[first]['deps'].add(second)
        with self.assertRaisesRegex(ValueError,'cycle'): graph.evaluate()

    def test_forward_dependencies_and_diamond_preserve_longest_path(self):
        graph=DependencyGraph()
        a=graph.node('a',2);join=graph.node('join',5,[4,a])
        independent=graph.node('independent',3);branch=graph.node('branch',7,[a])
        merge=graph.node('merge',11,[independent,branch]);end=graph.node('end',0,[join])
        result=graph.evaluate()
        self.assertEqual(result['program_s'],25)
        self.assertEqual(result['critical_path'],[a,branch,merge,join])
        self.assertEqual(result['finish'][end],25)

if __name__=='__main__': unittest.main()
