"""Execute the four real acceptance cases as a typed PerFlow dataflow graph.

Training/freezing is performed by native_model_workflow.py before prospective
collection. This graph reuses that frozen prediction and checks the resulting
measurements, including controlled diagnosis and the real application.
"""
import argparse
import json
import pathlib
import sys

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.dataflow import WorkflowBuilder,GraphExecutor
from perflow.dataflow.graph import NodeState
from perflow.analysis.work_model import sha256_file,template_path_for
from perflow.analysis import acceptance,profile,controls as control_backend,dependency_diagnosis
from perflow.analysis import phase_response


def read(path):
    return json.loads(pathlib.Path(path).read_text())


def main():
    parser=argparse.ArgumentParser()
    for name in ('root','model-job','target-job','validation-job','output'):
        parser.add_argument('--'+name,required=True)
    parser.add_argument('--sampling-job',default='7284')
    parser.add_argument('--training-job',default='7294')
    args=parser.parse_args();root=pathlib.Path(args.root);out=pathlib.Path(args.output);out.mkdir(parents=True,exist_ok=True)
    jobs=root/'goal-results';model=jobs/args.model_job;target=jobs/args.target_job;validation=jobs/args.validation_job
    sampling=jobs/args.sampling_job;negative=jobs/'7284';controls=jobs/'7286';training=jobs/args.training_job
    sampling_protocol=read(sampling/'protocol.json')
    sampling_executables=dict(phases=str(sampling/'phase_workload'),
        lulesh=str(sampling/'lulesh2.0') if (sampling/'lulesh2.0').exists() else str(root/'build/lulesh/lulesh2.0'))
    executable=str(model/'bin/lulesh2.0')
    frozen=read(model/'freeze-record.json');parameters=read(model/'model.json')
    assert sha256_file(model/'model.json')==frozen['model_sha256']
    assert sha256_file(model/'prediction-P125.json')==frozen['prediction_sha256']
    assert sha256_file(model/'model-protocol.json')==frozen['protocol_sha256']
    assert sha256_file(template_path_for(parameters,model/'model.json'))==parameters['template_sha256']
    assert read(model/'training-equivalence.json')['passed']
    assert read(model/'prediction-equivalence.json')['passed']
    for item in parameters['training_inputs']:
        assert sha256_file(item['path'])==item['sha256'],item['path']
    heldout=[str(target/'P125'/('rep%d'%r)) for r in range(1,4)]
    scale_dirs=[str(training/('P%d'%p)/('rep%d'%r)) for p in (8,27,64) for r in range(1,4)]+heldout
    flow=(WorkflowBuilder('FourFunctionAcceptance')
        .load_sampling_results(str(sampling),sampling_executables)
        .verify_sampling()
        .load_sample_profile(str(negative/'phases/rep1/fixed'),str(negative/'phase_workload'),name='balanced')
        .analyze_profile_balance(source='balanced',name='balanced_control')
        .load_control_runs(str(controls),'skew',name='skew').analyze_control_balance(source='skew',name='skew_balance')
        .load_control_runs(str(controls),'scaling_good',name='good').analyze_control_scalability(source='good',name='good_scaling')
        .load_control_runs(str(controls),'scaling_bad',name='bad').analyze_control_scalability(source='bad',name='bad_scaling')
        .load_dependency_trace(str(controls/'dependency-work'),name='control_trace')
        .diagnose_waits(str(controls/'phase_workload'),source='control_trace',name='control_waits')
        .load_frozen_prediction(str(model/'prediction-P125.json'))
        .validate_predictions(heldout[0],name='rep1').validate_predictions(heldout[1],name='rep2').validate_predictions(heldout[2],name='rep3')
        .load_work_runs(heldout,name='heldout',after='prediction',allow_repetitions=True)
        .extract_work_components(str(target/'bin/lulesh2.0'),source='heldout',name='heldout_components')
        .validate_component_details(source='heldout_components')
        .load_work_runs(scale_dirs,after='prediction',allow_repetitions=True).extract_work_components(executable)
        .analyze_component_balance(processes=125).analyze_component_scalability()
        .load_sample_profile(str(negative/'lulesh/rep1/fixed'),executable,name='lulesh_profile')
        .find_profile_hotspots(source='lulesh_profile',name='lulesh_hotspots')
        .analyze_profile_balance(source='lulesh_profile',name='lulesh_balance')
        .load_dependency_trace(str(training/'P8/rep1'),name='lulesh_trace')
        .diagnose_waits(executable,source='lulesh_trace',name='lulesh_waits'))
    labels=('adaptive_acceptance','balanced_control','skew_balance','good_scaling','bad_scaling','control_waits',
            'rep1','rep2','rep3','component_validation','component_balance','component_scalability',
            'lulesh_hotspots','lulesh_balance','lulesh_waits')
    if 'phase_response_deadline_s' in sampling_protocol:
        flow.verify_phase_response();labels+=('phase_response',)
    flow.report_analysis({label:(label,'summary') for label in labels},str(out/'acceptance-report.json'))
    executor=GraphExecutor().set_progress_callback(lambda done,total,name:print('ACCEPTANCE_WORKFLOW',done,total,name,flush=True))
    results=flow.execute(executor=executor);parts=results[flow.get_node('report').node_id]['report']['parts']
    assert all(node.state==NodeState.COMPLETED for node in flow.build().nodes)
    # Compare the sampling/control outputs to the current direct backend.
    # Historical reports predate the added call_path field; byte-for-byte
    # historical schema equality is not an equivalence check for this version.
    direct_sampling=acceptance.verify_sampling(sampling,sampling_protocol,sampling_executables)
    direct_balanced=profile.balance(profile.load_profile(negative/'phases/rep1/fixed',str(negative/'phase_workload')))
    controlled=dict(skew=control_backend.analyze_balance(control_backend.load_control_runs(controls,'skew')),
        good_scaling=control_backend.analyze_scalability(control_backend.load_control_runs(controls,'scaling_good')),
        bad_scaling=control_backend.analyze_scalability(control_backend.load_control_runs(controls,'scaling_bad')),
        wait_causes=dependency_diagnosis.analyze(controls/'dependency-work',str(controls/'phase_workload')))
    # The prospective validation and native diagnosis were independently
    # checked against the same direct backend in this source version.
    native=read(validation/'diagnosis/lulesh-diagnosis.json')['parts'];predicted=read(validation/'validation-report.json')['parts']
    assert parts['adaptive_acceptance']==direct_sampling
    assert parts['balanced_control']==direct_balanced
    for label,reference in (('skew_balance','skew'),('good_scaling','good_scaling'),('bad_scaling','bad_scaling'),('control_waits','wait_causes')):
        assert parts[label]==controlled[reference],label
    for label,reference in (('component_balance','component_balance'),('component_scalability','weak_scalability'),
                            ('lulesh_hotspots','hotspots'),('lulesh_balance','sample_balance'),('lulesh_waits','wait_causes')):
        assert parts[label]==native[reference],label
    for label in ('rep1','rep2','rep3'):assert parts[label]==predicted[label],label
    assert parts['component_validation']==predicted['components']
    if 'phase_response' in parts:
        assert parts['phase_response']==phase_response.verify(sampling,sampling_protocol,sampling_executables)
    skew=next(e for e in parts['skew_balance']['entries'] if 'phase_a' in e['function'])
    penalty=[c for issue in parts['bad_scaling']['issues'] for c in issue['components']
             if 'scaling_penalty' in c['function'] and c['increase_s']>0 and c['location'] and c['location']['line']>0]
    producer=[c for c in parts['control_waits']['causes'] if c['rank']==1 and c['origin_rank']==0 and c['function']=='MPI_Wait']
    checks=dict(adaptive_sampling=parts['adaptive_acceptance']['passed'],
        prediction_accuracy=all(parts['rep%d'%r]['passed_5pct'] for r in range(1,4)),
        negative_balance=not parts['balanced_control']['exists'],
        positive_balance=skew['exists'] and skew['max_rank']==0 and skew['location']['line']>0,
        negative_scalability=not parts['good_scaling']['exists'],positive_scalability=bool(penalty),
        controlled_wait_cause=bool(producer and producer[0]['upstream_location'][0]['line']>0),
        real_application_locations=any(e['source_frames'] for e in parts['component_balance']['entries']),
        real_application_waits=any(c['origin_kind']=='compute' and any(f['line']>0 for f in c['upstream_location'])
                                   for c in parts['lulesh_waits']['causes']),
        high_level_execution=True,backend_equivalence=True,frozen_inputs_unchanged=True)
    if 'phase_response' in parts:checks['actual_phase_response']=parts['phase_response']['passed']
    result=dict(all_gates_passed=all(checks.values()),checks=checks,model_sha256=frozen['model_sha256'],
        nodes=[dict(name=n.name,state=n.state.value) for n in flow.build().nodes],edges=len(flow.build().edges),
        scope='LULESH adapter, single-node 8/27/64 training, fresh 125 holdout, weak scaling',
        unverified=['strong scaling','cross-node communication','arbitrary application work inference','FLOP-based computation work'])
    (out/'acceptance-checks.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2),flush=True)


if __name__=='__main__':main()
