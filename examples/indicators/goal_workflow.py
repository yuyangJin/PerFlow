"""Real cases expressed using reusable PerFlow nodes, with direct-backend checks."""
import argparse,json,pathlib,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.dataflow import WorkflowBuilder,GraphExecutor
from perflow.dataflow.graph import NodeState
from perflow.analysis import acceptance,profile,scalability


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--output',required=True)
    parser.add_argument('--sampling-job',required=True);parser.add_argument('--model-job',default='7279')
    args=parser.parse_args();root=pathlib.Path(args.root);out=pathlib.Path(args.output);out.mkdir(parents=True,exist_ok=True)
    samples=root/'goal-results'/args.sampling_job
    executables=dict(phases=str(samples/'phase_workload'),lulesh=str(root/'build/lulesh/lulesh2.0'))
    scale_dirs=[str(root/'work-results/7267'/('P%d'%p)) for p in (1,8,27,64,125)]
    model=root/'work-results'/('model-'+args.model_job)/'model.json'
    # The target run is only read by validation, downstream of frozen prediction.
    flow=(WorkflowBuilder('PerFlowAcceptance')
        .load_sampling_results(str(samples),executables)
        .verify_sampling()
        .load_sample_profile(str(samples/'phases/rep1/fixed'),executables['phases'],name='balanced')
        .find_profile_hotspots(source='balanced')
        .analyze_profile_balance(source='balanced')
        .load_frozen_model(str(model))
        .predict_components(125)
        .load_work_runs(scale_dirs,name='scales',after='prediction')
        .analyze_scalability(source='scales')
        .validate_predictions(str(root/'work-results/7267/P125'))
        .report_analysis(dict(sampling=('adaptive_acceptance','summary'),balanced_control=('profile_balance','summary'),
                              hotspots=('profile_hotspots','summary'),weak_scalability=('work_scalability','summary'),
                              modelling=('validation','summary')),str(out/'report.json')))
    executor=GraphExecutor().set_progress_callback(lambda done,total,name:print('WORKFLOW',done,total,name,flush=True))
    results=flow.execute(executor=executor);graph=flow.build()
    report=results[flow.get_node('report').node_id]['report']
    assert all(n.state==NodeState.COMPLETED for n in graph.nodes)
    direct_sampling=acceptance.verify_sampling(samples,json.loads((samples/'protocol.json').read_text()),executables)
    direct_profile=profile.load_profile(samples/'phases/rep1/fixed',executables['phases'])
    direct_balance=profile.balance(direct_profile)
    direct_scalability=scalability.analyze(scalability.load_runs(scale_dirs))
    assert direct_sampling==report['parts']['sampling']
    assert direct_balance==report['parts']['balanced_control']
    assert profile.hotspots(direct_profile)==report['parts']['hotspots']
    assert direct_scalability==report['parts']['weak_scalability']
    prediction=dict(report['parts']['modelling']['prediction']);prediction.pop('model_sha256')
    frozen_direct=json.loads(model.with_name('prediction-P125.json').read_text())
    assert all(prediction[key]==value for key,value in frozen_direct.items()),'Packaged dataflow prediction differs from frozen direct CLI result'
    if 'components' in prediction:
        for rank in range(125):
            assert abs(sum(c['rank_compute_s'][rank] for c in prediction['components'])-prediction['rank_compute_s'][rank])<1e-7
            assert abs(sum(c['rank_communication_s'][rank] for c in prediction['components'])-prediction['rank_communication_s'][rank])<1e-7
    checks=dict(backend_equivalence=True,all_nodes_completed=True,
                sampling_acceptance=direct_sampling['passed'],
                balanced_control=not direct_balance['exists'],
                model_5pct=report['parts']['modelling']['passed_5pct'])
    result=dict(checks=checks,goal_complete=False,nodes=[dict(name=n.name,state=n.state.value) for n in graph.nodes],
                edges=len(graph.edges),report=str((out/'report.json').resolve()))
    (out/'workflow-checks.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2),flush=True)


if __name__=='__main__':main()
