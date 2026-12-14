"""Causal controls for receiver progress, separate from fitted application times."""
import itertools,json,pathlib,sys,tempfile,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'python'))
from perflow.analysis.dependency_model import build_mpi_graph
from perflow.analysis.mpi_progress import calibrate_progress,progress_required,attach_progress


def event(function,work=0,peer=-1,request=0,completed=()):
    return dict(function=function,work=work,peer=peer,tag=42,bytes=8,request_id=request,completed_requests=completed)


class MpiProgressTest(unittest.TestCase):
    def evaluate(self,traces,progress=True,eager_bytes=0):
        graph,result=build_mpi_graph(traces,lambda r,e:e['work'],lambda r,e:0,
            lambda s,r,p:2,lambda e,p:0,eager_bytes=eager_bytes,
            receiver_progress=(lambda s,r,p:True) if progress else None)
        # The selected opportunities become ordinary causal DAG edges.
        self.assertEqual(graph.evaluate()['finish'],result['finish'])
        for rank in range(len(traces)):
            self.assertAlmostEqual(result['compute_s'][rank]+result['communication_s'][rank],result['rank_end_s'][rank])
        return graph,result

    def test_earlier_barrier_does_not_progress_later_data(self):
        traces=[]
        for rank,work in enumerate((5,10)):
            traces.append([event('MPI_Irecv',peer=1-rank,request=1),event('MPI_Barrier'),
                event('MPI_Isend',work,1-rank,2),event('MPI_Waitall',completed=[2]),event('MPI_Wait',completed=[1])])
        graph,result=self.evaluate(traces)
        self.assertEqual(result['program_s'],12)
        self.assertTrue(all(result['start'][n]==10 for n,row in enumerate(graph.nodes) if row['kind']=='message_transfer'))

    def test_progress_in_unrelated_wait_changes_critical_path_without_changing_work(self):
        traces=[
            [event('MPI_Irecv',peer=1,request=1),event('MPI_Isend',3,1,2),
             event('MPI_Waitall',completed=[2]),event('MPI_Wait',completed=[1])],
            [event('MPI_Irecv',peer=0,request=1),event('MPI_Irecv',peer=2,request=2),
             event('MPI_Isend',1,0,3),event('MPI_Isend',0,2,4),event('MPI_Waitall',completed=[3,4]),
             event('MPI_Wait',completed=[1]),event('MPI_Wait',2,completed=[2])],
            [event('MPI_Irecv',peer=1,request=1),event('MPI_Isend',5,1,2),
             event('MPI_Waitall',completed=[2]),event('MPI_Wait',completed=[1])]]
        _,asynchronous=self.evaluate(traces,False);graph,cooperative=self.evaluate(traces)
        self.assertEqual(asynchronous['program_s'],7)
        self.assertEqual(cooperative['program_s'],9)
        self.assertEqual(cooperative['compute_s'],asynchronous['compute_s'])
        self.assertEqual(cooperative['messages'],4)
        self.assertEqual(cooperative['receiver_progress_gated_messages'],4)

    def test_null_wait_is_not_assumed_to_poll(self):
        traces=[[event('MPI_Isend',3,1,1),event('MPI_Wait',completed=[1])],
                [event('MPI_Irecv',peer=0,request=1),event('MPI_Waitall',4),event('MPI_Wait',6,completed=[1])]]
        _,result=self.evaluate(traces)
        self.assertEqual(result['program_s'],12)
        self.assertEqual(result['communication_s'],[9,2])

    def test_small_eager_send_can_complete_before_receiver_returns(self):
        traces=[[event('MPI_Isend',3,1,1),event('MPI_Wait',completed=[1])],
                [event('MPI_Irecv',peer=0,request=1),event('MPI_Wait',10,completed=[1])]]
        _,result=self.evaluate(traces,False,eager_bytes=8)
        self.assertEqual(result['rank_end_s'],[3,10])
        self.assertEqual(result['communication_s'],[0,0])

    def test_async_mode_retains_compute_communication_overlap(self):
        traces=[[event('MPI_Isend',3,1,1),event('MPI_Wait',completed=[1])],
                [event('MPI_Irecv',peer=0,request=1),event('MPI_Wait',4,completed=[1])]]
        _,result=self.evaluate(traces,False)
        self.assertEqual(result['program_s'],5)
        self.assertEqual(result['communication_s'],[2,1])


class ProgressCalibrationTest(unittest.TestCase):
    def probe(self):
        return dict(is_prediction=False,unprofiled=True,cross_node_validated=False,
            rank_placement=[dict(host='kp101')],results=[dict(processes=p,pattern=pattern,bytes=size,
                eligible=30,completed_before_delayed_peer=30 if size==8 else 0)
                for p,pattern,size in itertools.product((8,27,64,125),('full26','face6','directed26'),(8,32768))])

    def test_policy_rejects_unsupported_sizes_and_processes(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'probe.json';path.write_text(json.dumps(self.probe()))
            policy=calibrate_progress(path)
            self.assertFalse(progress_required(policy,dict(bytes=8),{},64))
            self.assertTrue(progress_required(policy,dict(bytes=32768),{},64))
            with self.assertRaisesRegex(ValueError,'size outside'):progress_required(policy,dict(bytes=4096),{},64)
            with self.assertRaisesRegex(ValueError,'process count'):progress_required(policy,dict(bytes=8),{},216)

    def test_incomplete_mixed_and_invalid_counts_do_not_become_calibration(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'probe.json'
            for variant in ('missing','mixed','impossible'):
                probe=self.probe()
                if variant=='missing':probe['results'].pop()
                elif variant=='mixed':probe['results'][0]['completed_before_delayed_peer']=15
                else:probe['results'][0]['completed_before_delayed_peer']=31
                path.write_text(json.dumps(probe))
                with self.subTest(variant=variant),self.assertRaises(ValueError):calibrate_progress(path)

    def test_attachment_rejects_changed_evidence_or_other_node(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'probe.json';path.write_text(json.dumps(self.probe()))
            policy=calibrate_progress(path);model=dict(application='LULESH',placements={'8':[dict(host='kp101')]})
            attached=attach_progress(model,policy)
            self.assertEqual(attached['platform_inputs'],[policy['input']])
            model['placements']['8'][0]['host']='kp102'
            with self.assertRaisesRegex(ValueError,'same single node'):attach_progress(model,policy)
            model['placements']['8'][0]['host']='kp101';path.write_text(path.read_text()+'\n')
            with self.assertRaisesRegex(ValueError,'changed since'):attach_progress(model,policy)

    def test_high_level_calibration_matches_backend_and_propagates_errors(self):
        from perflow.dataflow import WorkflowBuilder,CachingExecutor
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'probe.json';path.write_text(json.dumps(self.probe()))
            flow=(WorkflowBuilder().calibrate_mpi_progress(str(path))
                .report_analysis(dict(policy=('progress_calibration','policy'))))
            executor=CachingExecutor();result=flow.execute(executor=executor)
            report=result[flow.get_node('report').node_id]['report']['parts']['policy']
            self.assertEqual(report,calibrate_progress(path))
            broken=self.probe();broken['results'].pop();path.write_text(json.dumps(broken))
            with self.assertRaisesRegex(RuntimeError,'calibration envelope'):flow.execute(executor=executor)


if __name__=='__main__':unittest.main()
