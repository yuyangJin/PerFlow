import json,pathlib,struct,sys,tempfile,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'python'))
from perflow.dataflow import WorkflowBuilder,DataflowGraph,DataflowNode,CachingExecutor,WorkRunsNode
from perflow.dataflow.graph import NodeState
from perflow.dataflow.analysis_nodes import SamplingCollectionNode
from perflow.analysis.profile import read_samples,balance
from perflow.analysis.dependency_diagnosis import analyze as diagnose


class ValueNode(DataflowNode):
    def __init__(self,name='source',inputs=None,kind='dict',fail=False):
        super().__init__(name,inputs or {},{'value':kind});self.fail=fail
    def execute(self,inputs):
        if self.fail: raise ValueError('deliberate source failure')
        return {'value':inputs}


class DataflowAnalysisTest(unittest.TestCase):
    def test_disconnected_required_input_rejected(self):
        graph=DataflowGraph();graph.add_node(ValueNode(inputs={'value':'dict'}))
        with self.assertRaisesRegex(ValueError,'unconnected'):graph.execute()

    def test_target_data_source_is_gated_by_prediction(self):
        flow=WorkflowBuilder().add_node(ValueNode('prediction',kind='PredictionReport'))
        # The fixture port is named value; wire it explicitly to the gated source.
        source=WorkRunsNode([],name='target',after_prediction=True)
        flow.add_node(source).connect('prediction','target','value',source_port='value',target_port='prediction')
        order=[n.name for n in flow.build().topological_sort()]
        self.assertLess(order.index('prediction'),order.index('target'))

    def test_port_type_mismatch_rejected(self):
        graph=DataflowGraph();source=ValueNode(kind='SampleProfile');target=ValueNode('target',{'value':'WorkRunSet'})
        graph.add_node(source);graph.add_node(target)
        with self.assertRaisesRegex(ValueError,'type mismatch'):graph.connect(source,target,'value')

    def test_duplicate_input_is_not_silently_overwritten(self):
        graph=DataflowGraph();a=ValueNode('a');b=ValueNode('b');c=ValueNode('c',{'value':'dict'})
        for node in (a,b,c):graph.add_node(node)
        graph.connect(a,c,'value');graph.connect(b,c,'value')
        with self.assertRaisesRegex(ValueError,'Multiple edges'):graph.execute()

    def test_cycles_rejected_before_execution(self):
        graph=DataflowGraph();a=ValueNode('a',{'value':'dict'});b=ValueNode('b',{'value':'dict'})
        graph.add_node(a);graph.add_node(b);graph.connect(a,b,'value');graph.connect(b,a,'value')
        with self.assertRaisesRegex(ValueError,'cycle'):graph.execute()
        self.assertEqual(a.state,NodeState.PENDING)

    def test_failed_source_does_not_execute_downstream(self):
        graph=DataflowGraph();source=ValueNode(fail=True);target=ValueNode('target',{'value':'dict'})
        graph.add_node(source);graph.add_node(target);graph.connect(source,target,'value')
        with self.assertRaisesRegex(RuntimeError,'deliberate source failure'):graph.execute()
        self.assertEqual(source.state,NodeState.FAILED);self.assertEqual(target.state,NodeState.PENDING)

    def test_file_source_is_not_served_from_stale_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'protocol.json';path.write_text('{"revision":1}')
            graph=DataflowGraph();node=SamplingCollectionNode(directory,{});graph.add_node(node);executor=CachingExecutor()
            first=graph.execute(executor=executor)[node.node_id]
            path.write_text('{"revision":2}')
            second=graph.execute(executor=executor)[node.node_id]
            self.assertEqual(first['collection']['protocol']['revision'],1)
            self.assertEqual(second['collection']['protocol']['revision'],2)

    def test_sample_reader_conserves_weights_and_rejects_truncation(self):
        with tempfile.TemporaryDirectory() as directory:
            path=pathlib.Path(directory)/'samples.pflw'
            header=struct.pack('<IHBBQIIQ32s',0x50464c57,1,0,0,1,100,0,0,b'')
            raw=header+struct.pack('<IIQQQ',2,0,17,0x400123,0x400456);path.write_bytes(raw)
            self.assertEqual(read_samples(path),[((0x400123,0x400456),17)])
            path.write_bytes(raw[:-1])
            with self.assertRaisesRegex(ValueError,'Invalid sample'):read_samples(path)

    def test_balanced_and_skewed_control_are_distinguished(self):
        def profile(counts):
            return dict(ranks=len(counts),rows=[dict(rank=i,exclusive={'phase_a':n},locations={'phase_a':{'file':'control.cpp','line':7}})
                       for i,n in enumerate(counts)])
        self.assertFalse(balance(profile([1000]*8))['exists'])
        skew=balance(profile([4000]+[1000]*7));self.assertTrue(skew['exists'])
        self.assertEqual(skew['entries'][0]['max_rank'],0)
        self.assertEqual(skew['entries'][0]['location']['line'],7)

    def test_calibrated_wait_diagnosis_rejects_other_measurement_contracts(self):
        trace=dict(region_definition='mpi_wtime_pair',mpi_wall_definition='pmpi_call_only',ranks=8,
                   placement=[dict(host='kp101')]*8,directory='unused')
        cases=[(dict(region_definition='mpi_init_finalize'),'model region'),
               (dict(region_definition='mpi_wtime_pair'),'MPI wall definition'),
               (dict(region_definition='mpi_wtime_pair',mpi_wall_definition='pmpi_call_only',
                     placements={'8':[dict(host='kp102')]*8}),'model placement')]
        for model,message in cases:
            with self.subTest(message=message),self.assertRaisesRegex(ValueError,message):
                diagnose(trace,'unused',model=model)


if __name__=='__main__':unittest.main()
