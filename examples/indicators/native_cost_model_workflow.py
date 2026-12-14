"""Freeze a prediction after training-only native instruction-cost calibration."""
import argparse,datetime,json,pathlib,shutil,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.dataflow import WorkflowBuilder,GraphExecutor
from perflow.analysis.work_model import sha256_file,template_path_for


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--calibrated-model',required=True)
    parser.add_argument('--parent-directory',required=True);parser.add_argument('--output',required=True);args=parser.parse_args()
    source=pathlib.Path(args.calibrated_model);parent=pathlib.Path(args.parent_directory);out=pathlib.Path(args.output);out.mkdir(parents=True,exist_ok=True)
    if (out/'prediction-P125.json').exists():raise ValueError('Refusing to overwrite a frozen prediction')
    parameters=json.loads(source.read_text());calibration=parameters['native_unit_cost_correction']
    assert calibration['parent_model_sha256']==sha256_file(parent/'model.json')
    assert calibration['waiting_used_for_fitting'] is False
    selected=sum(row['selected'] for row in calibration['anchors'])
    if not selected:raise ValueError('No validated computation-cost adjustment; do not repeat a holdout with unchanged costs')
    for row in parameters['training_inputs']+parameters['platform_inputs']:
        assert sha256_file(row['path'])==row['sha256'],row['path']
    shutil.copyfile(source,out/'model.json')
    shutil.copyfile(source.with_name(source.name+'.sha256'),out/'model.json.sha256')
    template=template_path_for(parameters,source);assert sha256_file(template)==parameters['template_sha256']
    shutil.copyfile(template,out/parameters['template_file'])
    protocol=json.loads((parent/'model-protocol.json').read_text())
    protocol['native_instruction_cost_calibration']=dict(parent_model_sha256=calibration['parent_model_sha256'],
        training_processes=calibration['training_processes'],validation='Native repetition blocked; mean work-weighted group costs',
        grouping='following MPI function, source role, measured NUMA occupancy; no per-rank lookup',
        selection='At least 10% repetition-block RMSE improvement and systematic bias larger than two standard errors',
        waiting_used=False,selected_groups=selected)
    protocol['independent_native_reference']='Three extra baseline/minimal-PMPI pairs; every metric in every repetition must be within 5%'
    (out/'model-protocol.json').write_text(json.dumps(protocol,indent=2)+'\n')
    flow=(WorkflowBuilder('NativeCostProspectivePrediction').load_frozen_model(str(out/'model.json'))
        .predict_components(125).report_analysis(dict(prediction=('prediction','prediction')),str(out/'prediction-report.json')))
    executor=GraphExecutor().set_progress_callback(lambda done,total,name:print('NATIVE_PREDICTION_WORKFLOW',done,total,name,flush=True))
    result=flow.execute(executor=executor);prediction=result[flow.get_node('prediction').node_id]['prediction']
    target=out/'prediction-P125.json';target.write_text(json.dumps(prediction,indent=2,allow_nan=False)+'\n')
    (out/'prediction-P125.json.sha256').write_text(sha256_file(target)+'\n')
    freeze=dict(prediction_frozen_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),model_sha256=sha256_file(out/'model.json'),
        prediction_sha256=sha256_file(target),protocol_sha256=sha256_file(out/'model-protocol.json'),target_application_data_read=False,
        parent_model_sha256=calibration['parent_model_sha256'],native_cost_inputs=calibration['inputs'],
        training_directories=json.loads((parent/'freeze-record.json').read_text())['training_directories'])
    (out/'freeze-record.json').write_text(json.dumps(freeze,indent=2)+'\n')
    evidence=json.loads(source.with_name('native-unit-cost-checks.json').read_text());assert evidence['passed'] and evidence['backend_equivalence']
    (out/'training-equivalence.json').write_text(json.dumps(dict(passed=True,parent_training_equivalent=True,
        native_cost_calibration_equivalent=True,native_calibration_model_sha256=evidence['model_sha256'],
        template_sha256=parameters['template_sha256']),indent=2)+'\n')
    print('NATIVE_COST_PREDICTION_FROZEN',json.dumps({k:prediction[k] for k in ('mean_compute_s','mean_communication_s','program_s','native_compute_cost_calibration')}),flush=True)


if __name__=='__main__':main()
