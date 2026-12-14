"""Ground-truth controls expressed through reusable analysis nodes."""
import argparse,json,pathlib,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.dataflow import WorkflowBuilder,GraphExecutor
from perflow.dataflow.graph import NodeState
from perflow.analysis import controls,dependency_diagnosis


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--collection',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args();root=pathlib.Path(args.collection);out=pathlib.Path(args.output);out.mkdir(parents=True,exist_ok=True)
    flow=(WorkflowBuilder('MeasuredBottleneckControls')
        .load_control_runs(str(root),'skew',name='skew')
        .analyze_control_balance(source='skew',name='skew_balance')
        .load_control_runs(str(root),'scaling_good',name='scaling_good')
        .analyze_control_scalability(source='scaling_good',name='good_scalability')
        .load_control_runs(str(root),'scaling_bad',name='scaling_bad')
        .analyze_control_scalability(source='scaling_bad',name='bad_scalability')
        .load_dependency_trace(str(root/'dependency-work'))
        .diagnose_waits(str(root/'phase_workload'))
        .report_analysis(dict(skew=('skew_balance','summary'),good_scaling=('good_scalability','summary'),
                              bad_scaling=('bad_scalability','summary'),wait_causes=('wait_causes','summary')),str(out/'controls.json')))
    executor=GraphExecutor().set_progress_callback(lambda done,total,name:print('CONTROL_WORKFLOW',done,total,name,flush=True))
    results=flow.execute(executor=executor);report=results[flow.get_node('report').node_id]['report']['parts']
    assert all(n.state==NodeState.COMPLETED for n in flow.build().nodes)
    assert report['skew']==controls.analyze_balance(controls.load_control_runs(root,'skew'))
    assert report['good_scaling']==controls.analyze_scalability(controls.load_control_runs(root,'scaling_good'))
    assert report['bad_scaling']==controls.analyze_scalability(controls.load_control_runs(root,'scaling_bad'))
    assert report['wait_causes']==dependency_diagnosis.analyze(root/'dependency-work',str(root/'phase_workload'))
    skew=next((e for e in report['skew']['entries'] if 'phase_a' in e['function']),None)
    attributed=[c for c in report['wait_causes']['causes'] if c['rank']==1 and c['function']=='MPI_Wait' and c['origin_rank']==0]
    penalty=[c for issue in report['bad_scaling']['issues'] for c in issue['components']
             if 'scaling_penalty' in c['function'] and c['increase_s']>0 and c['location'] and c['location']['line']>0]
    checks=dict(backend_equivalence=True,skew_detected=bool(skew and skew['exists']),
        skew_rank_located=bool(skew and skew['max_rank']==0),
        skew_source_located=bool(skew and skew['location'] and skew['location']['line']>0),
        balanced_scaling_not_flagged=not report['good_scaling']['exists'],
        scaling_loss_detected=report['bad_scaling']['exists'],scaling_component_located=bool(penalty),
        receiver_wait_traced_to_producer=bool(attributed),
        wait_source_located=bool(attributed and attributed[0]['upstream_location'] and attributed[0]['upstream_location'][0]['line']>0))
    result=dict(passed=all(checks.values()),checks=checks,skew_cv_pct=skew['cv_pct'] if skew else None,
                good_scaling_efficiencies=[p['efficiency'] for p in report['good_scaling']['points']],
                bad_scaling_efficiencies=[p['efficiency'] for p in report['bad_scaling']['points']],
                attribution=attributed,scope='Measured single-node controlled weak scaling; strong scaling not validated')
    (out/'control-checks.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2),flush=True)


if __name__=='__main__':main()
