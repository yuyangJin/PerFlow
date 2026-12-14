"""Source-level real LULESH diagnosis with component work and dependency evidence."""
import argparse,json,pathlib,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.dataflow import WorkflowBuilder,GraphExecutor
from perflow.dataflow.graph import NodeState
from perflow.analysis import components,profile,scalability,dependency_diagnosis


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--output',required=True)
    parser.add_argument('--training-job',default='7294');parser.add_argument('--target-job',default='7297')
    parser.add_argument('--model-job',default='7296');parser.add_argument('--sampling-job',default='7284')
    args=parser.parse_args();root=pathlib.Path(args.root);out=pathlib.Path(args.output);out.mkdir(parents=True,exist_ok=True)
    training=root/'goal-results'/args.training_job;target=root/'goal-results'/args.target_job;model=root/'goal-results'/args.model_job
    executable=str(model/'bin/lulesh2.0')
    directories=[str(training/('P%d'%p)/('rep%d'%r)) for p in (8,27,64) for r in range(1,4)]
    directories += [str(target/'P125'/('rep%d'%r)) for r in range(1,4)]
    sample_directory=str(root/'goal-results'/args.sampling_job/'lulesh/rep1/fixed')
    trace_directory=str(training/'P8/rep1')
    flow=(WorkflowBuilder('LuleshNativeBottleneckAnalysis')
        .load_frozen_prediction(str(model/'prediction-P125.json'))
        .load_work_runs(directories,after='prediction',allow_repetitions=True)
        .extract_work_components(executable)
        .analyze_component_balance(processes=125)
        .analyze_component_scalability()
        .load_sample_profile(sample_directory,executable)
        .find_profile_hotspots()
        .analyze_profile_balance()
        .load_dependency_trace(trace_directory)
        .diagnose_waits(executable,top_n=20)
        .report_analysis(dict(component_balance=('component_balance','summary'),weak_scalability=('component_scalability','summary'),
                              hotspots=('profile_hotspots','summary'),sample_balance=('profile_balance','summary'),
                              wait_causes=('wait_causes','summary')),str(out/'lulesh-diagnosis.json')))
    executor=GraphExecutor().set_progress_callback(lambda done,total,name:print('LULESH_WORKFLOW',done,total,name,flush=True))
    results=flow.execute(executor=executor);parts=results[flow.get_node('report').node_id]['report']['parts']
    assert all(n.state==NodeState.COMPLETED for n in flow.build().nodes)
    direct_components=components.extract_runs(scalability.load_runs(directories,allow_repetitions=True),executable)
    assert parts['component_balance']==components.analyze_balance(direct_components,processes=125)
    assert parts['weak_scalability']==components.analyze_scalability(direct_components)
    direct_profile=profile.load_profile(sample_directory,executable)
    assert parts['hotspots']==profile.hotspots(direct_profile)
    assert parts['sample_balance']==profile.balance(direct_profile)
    assert parts['wait_causes']==dependency_diagnosis.analyze(trace_directory,executable)
    assert any(e['source_frames'] for e in parts['component_balance']['entries'])
    assert parts['wait_causes']['messages']>0
    for run in direct_components:
        means=[sum(c[field][rank] for c in run['components']) for field in ('compute_s','mpi_s') for rank in range(run['processes'])]
        if any(value<0 for value in means):raise ValueError('Negative component time')
    report=dict(passed=True,backend_equivalence=True,all_nodes_completed=True,strong_scaling_verified=False,
        nodes=[dict(name=n.name,state=n.state.value) for n in flow.build().nodes],
        balance_exists=parts['component_balance']['exists'],weak_scaling_loss=parts['weak_scalability']['exists'],
        scales=[p['processes'] for p in parts['weak_scalability']['points']],
        scope='Single-node packed physical cores; P125 spans sockets; no cross-node validation')
    (out/'lulesh-workflow-checks.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2),flush=True)


if __name__=='__main__':main()
