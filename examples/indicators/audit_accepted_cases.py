"""Read-only acceptance audit of preserved experiments; never retrains a model.

The user's explicit acceptance of the disclosed 5.34% result is recorded
separately from the original strict numeric checks, which remain unchanged.
"""
import argparse,json,pathlib,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.analysis.work_model import sha256_file


def audit(root,manifest):
    root=pathlib.Path(root);jobs=root/'goal-results';read=lambda p:json.loads(p.read_text())
    directory=lambda key:jobs/str(manifest[key])
    model_dir=directory('accepted_model_job');model=read(model_dir/'model.json')
    prediction=read(model_dir/'prediction-P125.json');freeze=read(model_dir/'freeze-record.json')
    assert sha256_file(model_dir/'model.json')==manifest['accepted_model_sha256']==freeze['model_sha256']
    assert sha256_file(model_dir/'prediction-P125.json')==manifest['accepted_prediction_sha256']==freeze['prediction_sha256']
    assert 'native_unit_cost_correction' not in model
    assert model['mpi_wall_definition']==prediction['mpi_wall_definition']=='pmpi_call_only'
    assert not freeze['target_application_data_read']
    for row in model['training_inputs']+model.get('platform_inputs',[]):
        assert sha256_file(row['path'])==row['sha256'],row['path']
    summary=read(directory('summary_job')/'pmpi-acceptance-summary.json')
    holdout=read(directory('validation_job')/'holdout-checks.json')
    integrated=read(directory('integrated_job')/'acceptance-checks.json')
    parts=read(directory('integrated_job')/'acceptance-report.json')['parts']
    native=read(directory('minimal_reference_job')/'minimal-reference-checks.json')
    rates=read(directory('actual_rate_audit_job')/'equivalence.json')
    waits=read(directory('calibrated_wait_job')/'wait-checks.json')
    assert holdout['passed'] and holdout['backend_equivalence']
    assert native['prediction_unchanged'] and native['protocol']['prediction']['model_sha256']==manifest['accepted_model_sha256']
    exceptions=[]
    for row in native['repetitions']:
        for metric,error in row['error_pct'].items():
            if abs(error)>manifest['original_numeric_error_limit_pct']:exceptions.append((row['repetition'],metric,error))
    assert len(exceptions)==1 and exceptions[0][:2]==(2,'mean_communication_s')
    assert abs(exceptions[0][2]+5.336451102776141)<1e-10
    assert native['passed'] is False
    assert manifest['user_acceptance']['accepted'] and manifest['user_acceptance']['raw_strict_results_modified'] is False
    sampling=summary['sampling'];assert all(c['passed'] for c in sampling['cases'].values())
    assert parts['phase_response']['passed'] and rates['passed'] and rates['physical_rate_increase_checks']==48
    assert len(parts['phase_response']['phase_response'])==24 and len(parts['phase_response']['per_rank_hotspot_coverage'])==48
    control_keys=('negative_balance','positive_balance','negative_scalability','positive_scalability','controlled_wait_cause',
                  'real_application_locations','real_application_waits')
    assert all(integrated['checks'][key] for key in control_keys)
    assert waits['passed'] and waits['backend_equivalence'] and waits['is_prediction'] is False
    assert {'MPI_Wait','MPI_Waitall','MPI_Allreduce'}<=set(waits['functions'])
    assert integrated['edges']==37 and len(integrated['nodes'])==30 and all(n['state']=='completed' for n in integrated['nodes'])
    assert read(model_dir/'training-equivalence.json')['passed'] and read(model_dir/'prediction-equivalence.json')['passed']
    controls=summary['control_overheads'];control_pairs=list(controls['skew'])
    for name in ('good','bad'):
        for rows in controls[name]:control_pairs.extend(rows)
    numerical=dict(full_counter_reference=holdout['maximum_absolute_errors_pct'],minimal_reference=native['maximum_absolute_errors_pct'])
    decision=dict(indicator_1=dict(accepted=True,scope='Three paired marked A/B/A and LULESH8 adaptive cases',
                                  phase_rank_checks=24,rank_hotspot_checks=48,actual_rate_increases=48),
        indicator_2=dict(accepted=True,accepted_by_user=True,original_strict_5pct_all_passed=False,
            exception=dict(repetition=exceptions[0][0],reference_job=manifest['minimal_reference_job'],metric=exceptions[0][1],error_pct=exceptions[0][2]),
            source_quotes=manifest['user_acceptance']['source_quotes'],numerical_maxima=numerical),
        indicator_3=dict(accepted=True,controlled_checks={key:integrated['checks'][key] for key in control_keys},
            scope='Balance and weak-scaling controls plus real LULESH; calibrated request-wait cause diagnosis'),
        indicator_4=dict(accepted=True,unified_nodes=30,unified_edges=37,training_nodes=5,calibrated_wait_nodes=4,
            high_level_backend_equivalence=True,conservation_error_propagation_and_provenance='Verified by preserved execution and test evidence'))
    return dict(schema=1,accepted_model_job=manifest['accepted_model_job'],model_sha256=manifest['accepted_model_sha256'],
        prediction_sha256=manifest['accepted_prediction_sha256'],decisions=decision,
        all_four_accepted=True,raw_strict_results_preserved=True,further_indicator_two_tuning='stopped',
        sampling_cases={name:dict(overhead_range_pct=case['overhead_range_pct'],passed=case['passed']) for name,case in sampling['cases'].items()},
        control_sampling_overheads_pct=[m['overhead_pct'] for m in control_pairs],
        verified_scope=manifest['verified_scope'],unverified=manifest['unverified'],
        evidence=dict(training_job=manifest['training_job'],heldout_job=manifest['heldout_job'],validation_job=manifest['validation_job'],
            integrated_job=manifest['integrated_job'],minimal_reference_job=manifest['minimal_reference_job'],
            sampling_job=manifest['sampling_job'],actual_rate_audit_job=manifest['actual_rate_audit_job'],calibrated_wait_job=manifest['calibrated_wait_job']))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root');parser.add_argument('--manifest',default=str(pathlib.Path(__file__).with_name('accepted_case_manifest.json')))
    parser.add_argument('--output',required=True);args=parser.parse_args();manifest=json.loads(pathlib.Path(args.manifest).read_text())
    result=audit(args.root or manifest['cluster_root'],manifest)
    output=pathlib.Path(args.output);output.parent.mkdir(parents=True,exist_ok=True);output.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    print(json.dumps(result,indent=2,ensure_ascii=False),flush=True)


if __name__=='__main__':main()
