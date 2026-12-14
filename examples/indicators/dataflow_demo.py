"""Run the native-backed dataflow API on real rank files; default: eight ranks."""
import json, pathlib, sys
import perflow
from perflow.dataflow import WorkflowBuilder
from perflow.dataflow.graph import NodeState
from check import counts

source,output=map(pathlib.Path,sys.argv[1:3])
ranks=int(sys.argv[3]) if len(sys.argv)>3 else 8
expected=sum(counts(source,ranks))
samples=[(str(source/('perflow_mpi_rank_%d.pflw'%i)),i) for i in range(ranks)]
maps=[(str(source/('perflow_mpi_rank_%d.libmap'%i)),i) for i in range(ranks)]
def report(inputs):
    hot,balance=inputs['hot_summary'],inputs['balance_summary']
    assert hot['total_samples']==expected and hot['hotspot_count']>0
    assert balance['process_count']==ranks
    return {'report':dict(status='PASS',api='perflow.dataflow.WorkflowBuilder',native_version=perflow.__version__,
                         expected_samples=expected,hotspots=hot,balance=balance)}

workflow=(WorkflowBuilder('FourIndicatorDemo').load_data(samples,maps,mode='ContextAware',concurrency_model='Serial')
          .find_hotspots(top_n=10).analyze_balance()
          .custom(report,input_ports={'hot_summary':'dict','balance_summary':'dict'},output_ports={'report':'dict'},name='Report')
          .connect('hotspots','report','summary',source_port='summary',target_port='hot_summary')
          .connect('balance','report','summary',source_port='summary',target_port='balance_summary'))
graph=workflow.build(); results=workflow.execute()
assert len(graph.nodes)==4 and all(node.state==NodeState.COMPLETED for node in graph.nodes)
value=results[workflow.get_node('report').node_id]['report']
value['nodes']=[node.name for node in graph.nodes]
value['edges']=len(graph.edges)
assert value['edges']==4
(output/'result.json').write_text(json.dumps(value,indent=2,allow_nan=False)+'\n')
print(json.dumps(value,indent=2,allow_nan=False))
