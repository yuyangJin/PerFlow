"""Contract tests for AMSS-specific request/collective/template handling."""
import copy
import unittest
from predict import evaluate,instantiate,median_template


def event(function='TAIL',instructions=0,**kw):
    item=dict(function=function,instructions=instructions,compute_s=float(instructions),wall_s=0,
        bytes=0,site=1,peer=-1,tag=1,root=-1,request=0,completed=[],event=0)
    item.update(kw);return item


def parameters():return dict(instruction_cost_s={'1':1},local_api_s={},mpi_costs=dict(
    costs=[dict(bytes=16,one_way_s=.5)],collectives=[dict(function='Allreduce',bytes=8,service_s=.25),
                                                   dict(function='Bcast',bytes=4,service_s=.1)]))


def calibrated_parameters():
    model=parameters()
    model['communication_calibration']=dict(delay_s=.02,batch_peers=7,sizes=[dict(bytes=16,
        nonblocking_send_delayed_wait_s=.02,blocking_send_delayed_receive_s=.1,
        burst_messages=192,blocking_send_credits=[192]+[1]*7,
        rank_costs=[dict(isend_s=.01,irecv_s=.01,waitall_s=3.5) for _ in range(8)])])
    return model


class Contracts(unittest.TestCase):
    def test_collective_wait_comes_from_slow_rank(self):
        rows=[[event('Allreduce',r+1,bytes=8),event()] for r in range(8)]
        result=evaluate(parameters(),rows)
        self.assertAlmostEqual(result['region_s'],8.25)
        self.assertAlmostEqual(result['communication_s'][0],7.25)
        self.assertEqual(result['waiting_causes'][0]['origin_rank'],7)

    def test_blocking_message_completion(self):
        rows=[[event()] for _ in range(8)]
        rows[0]=[event('Send',1,bytes=16,peer=1),event()]
        rows[1]=[event('Recv',2,bytes=16,peer=0),event()]
        result=evaluate(parameters(),rows)
        self.assertAlmostEqual(result['region_s'],2.5)
        self.assertAlmostEqual(result['communication_s'][0],1.5)

    def test_request_dependency_and_waitall(self):
        rows=[[event()] for _ in range(8)]
        rows[0]=[event('Isend',1,bytes=16,peer=1,request=1),event('Waitall',completed=[1]),event()]
        rows[1]=[event('Irecv',2,bytes=16,peer=0,request=1),event('Waitall',completed=[1]),event()]
        result=evaluate(parameters(),rows)
        self.assertEqual(result['messages'],1)
        self.assertAlmostEqual(result['region_s'],2.5)

    def test_unmatched_message_rejected(self):
        rows=[[event()] for _ in range(8)];rows[0]=[event('Send',bytes=16,peer=1),event()]
        with self.assertRaisesRegex(ValueError,'Unmatched'):evaluate(parameters(),rows)

    def test_collective_order_rejected(self):
        rows=[[event('Allreduce',bytes=8),event()] for _ in range(8)];rows[7]=[event()]
        with self.assertRaisesRegex(ValueError,'Collective'):evaluate(parameters(),rows)

    def test_unknown_operation_rejected(self):
        rows=[[event()] for _ in range(8)];rows[0]=[event('Comm_split')]
        with self.assertRaisesRegex(ValueError,'Unsupported'):evaluate(parameters(),rows)

    def test_template_cannot_change_payload(self):
        a=[event('Isend',bytes=16,peer=1,request=1)];b=copy.deepcopy(a);b[0]['bytes']=32
        with self.assertRaisesRegex(ValueError,'pattern changes'):median_template([a,b])

    def test_repeated_requests_get_new_identifiers(self):
        block=[event('Isend',bytes=16,peer=1,request=3),event('Waitall',completed=[3])]
        model=dict(templates=[dict(prefix=[],step=block,tail=[event()])])
        rows=instantiate(model,4)
        self.assertEqual([e['request'] for e in rows[0] if e['request']],[1,2,3])
        self.assertEqual([e['completed'] for e in rows[0] if e['completed']],[[1],[2],[3]])

    def test_request_crossing_step_boundary_rejected(self):
        model=dict(templates=[dict(prefix=[],step=[event('Isend',bytes=16,peer=1,request=3)],tail=[event()])])
        with self.assertRaisesRegex(ValueError,'Outstanding request'):instantiate(model,3)

    def test_receiver_must_reenter_mpi_to_progress(self):
        rows=[[event()] for _ in range(8)]
        rows[0]=[event('Isend',bytes=16,peer=1,request=1),event('Waitall',completed=[1]),event()]
        rows[1]=[event('Irecv',bytes=16,peer=0,request=1),event('Waitall',10,completed=[1]),event()]
        result=evaluate(calibrated_parameters(),rows)
        self.assertGreaterEqual(result['rank_end_s'][0],10.5)

    def test_receive_batch_uses_one_copy_resource(self):
        rows=[[event()] for _ in range(8)]
        for rank in (0,2):rows[rank]=[event('Isend',bytes=16,peer=1,request=1),event('Waitall',completed=[1]),event()]
        rows[1]=[event('Irecv',bytes=16,peer=0,request=1,event=0),event('Irecv',bytes=16,peer=2,request=2,event=1),
                 event('Waitall',completed=[1,2]),event()]
        result=evaluate(calibrated_parameters(),rows)
        self.assertGreaterEqual(result['region_s'],1)

    def test_first_buffered_send_does_not_wait_for_receive(self):
        rows=[[event()] for _ in range(8)]
        rows[0]=[event('Send',bytes=16,peer=1),event()]
        rows[1]=[event('Recv',10,bytes=16,peer=0),event()]
        result=evaluate(calibrated_parameters(),rows)
        self.assertAlmostEqual(result['rank_end_s'][0],.1)

    def test_exhausted_buffer_credit_waits_for_previous_receive(self):
        rows=[[event()] for _ in range(8)]
        rows[0]=[event('Send',bytes=16,peer=1),event('Send',bytes=16,peer=1),event()]
        rows[1]=[event('Recv',10,bytes=16,peer=0),event('Recv',bytes=16,peer=0),event()]
        result=evaluate(calibrated_parameters(),rows)
        self.assertGreaterEqual(result['rank_end_s'][0],10)

    def test_late_broadcast_receiver_still_pays_service(self):
        rows=[[event('Bcast',10 if r==7 else 0,bytes=4,root=0),event()] for r in range(8)]
        result=evaluate(calibrated_parameters(),rows)
        self.assertAlmostEqual(result['rank_end_s'][7],10.1)


if __name__=='__main__':unittest.main(verbosity=2)
