"""Dependency/quantity contracts, independent of application held-out data."""
import copy,unittest
from time_model import evaluate_block,interpolate,split

def event(f,work=0,peer=-1,n=8,request=0,done=(),root=-1):
    return dict(function=f,instructions=work,peer=peer,bytes=n,request=request,completed=list(done),root=root,tag=7,site=1,event=0)
def model(rows):
    return dict(templates={'step':rows},unit_cost_profiles={'step':[[[1.]*len(row) for row in rows]]},local_api=[],placement=[('h'+str(i),0) for i in range(len(rows))],
        calibration=dict(pairs=[dict(rank_distance=d,bytes=n,one_way_s=.2) for d in (1,4,128) for n in (8,32768)],
            collectives=[dict(function=f,bytes=n,service_s=.1) for f in ('Allreduce','Bcast') for n in (8,32768)]))

class Contracts(unittest.TestCase):
    def test_slow_rank_wait_is_dependency(self):
        result=evaluate_block(model([[event('Allreduce',1)],[event('Allreduce',3)]]),'step',0,[0,0])
        self.assertEqual(result['compute'],[1,3]);self.assertAlmostEqual(result['mpi'][0],2.1);self.assertAlmostEqual(result['mpi'][1],.1)
        self.assertAlmostEqual(max(result['ends']),3.1)
    def test_bcast_late_participant_pays_service(self):
        result=evaluate_block(model([[event('Bcast',1,root=0)],[event('Bcast',3,root=0)]]),'step',0,[0,0])
        self.assertAlmostEqual(result['ends'][1],3.1)
    def test_eager_send_completion_does_not_wait_for_receiver(self):
        rows=[[event('Isend',1,peer=1,request=1),event('Wait',done=[1])],
              [event('Irecv',3,peer=0,request=1),event('Wait',done=[1])]]
        result=evaluate_block(model(rows),'step',0,[0,0]);self.assertAlmostEqual(result['ends'][0],1);self.assertAlmostEqual(result['ends'][1],3.2)
    def test_rendezvous_wait_depends_on_remote_work(self):
        rows=[[event('Isend',1,peer=1,n=32768,request=1),event('Wait',done=[1])],
              [event('Irecv',3,peer=0,n=32768,request=1),event('Wait',done=[1])]]
        result=evaluate_block(model(rows),'step',0,[0,0]);self.assertAlmostEqual(result['ends'][0],3.2);self.assertAlmostEqual(result['mpi'][0],2.2)
    def test_mismatched_payload_is_rejected(self):
        rows=[[event('Isend',peer=1,n=8,request=1),event('Wait',done=[1])],[event('Irecv',peer=0,n=32,request=1),event('Wait',done=[1])]]
        with self.assertRaisesRegex(ValueError,'byte mismatch'):evaluate_block(model(rows),'step',0,[0,0])
    def test_outstanding_request_is_rejected(self):
        rows=[[event('Isend',peer=1,request=1)],[event('Irecv',peer=0,request=1)]]
        with self.assertRaisesRegex(ValueError,'Uncompleted'):evaluate_block(model(rows),'step',0,[0,0])
    def test_unmeasured_larger_payload_is_rejected(self):
        with self.assertRaises(ValueError):interpolate([dict(bytes=8,value=1)],16,'value')
    def test_no_measured_wait_duration_enters_graph(self):
        rows=[[event('Allreduce',1)],[event('Allreduce',3)]];m=model(rows);before=evaluate_block(m,'step',0,[0,0])
        for row in m['templates']['step']:
            for e in row:e.update(wall_s=900,compute_s=900)
        after=evaluate_block(m,'step',0,[0,0]);self.assertEqual(before,after)
    def test_iteration_boundary_rejects_request_crossing(self):
        row=dict(events=[event('Isend',peer=1,request=7),event('Bcast',root=0),event('Wait',done=[7]),event('Bcast',root=0),event('TAIL')])
        with self.assertRaisesRegex(ValueError,'boundary'):split(row,'amss',2)
    def test_root_collection_uses_independent_incast_service(self):
        rows=[[event('Recv',1,peer=1)],[event('Send',3,peer=0)]];m=model(rows)
        m['incast']=dict(messages=[dict(peer=1,field=0,bytes=8,service_s=.05)])
        result=evaluate_block(m,'step',0,[0,0]);self.assertAlmostEqual(result['ends'][0],3.05);self.assertAlmostEqual(result['mpi'][0],2.05)
    def test_root_collection_geometry_mismatch_is_rejected(self):
        rows=[[event('Recv',1,peer=1)],[event('Send',3,peer=0)]];m=model(rows)
        m['incast']=dict(messages=[dict(peer=1,field=0,bytes=16,service_s=.05)])
        with self.assertRaisesRegex(ValueError,'geometry/trace'):evaluate_block(m,'step',0,[0,0])

if __name__=='__main__':unittest.main()
