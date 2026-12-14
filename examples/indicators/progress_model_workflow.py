"""Freeze independently calibrated MPI progress before fresh holdout collection.

Compute/work parameters are reused byte-for-byte from an already frozen
training model. No new application timing is consulted to set this policy.
"""
import argparse,datetime,json,pathlib,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.dataflow import WorkflowBuilder,GraphExecutor
from perflow.analysis.mpi_progress import calibrate_progress,attach_progress
from perflow.analysis.work_model import sha256_file


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--source-model',required=True)
    parser.add_argument('--progress-calibration',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args();out=pathlib.Path(args.output);out.mkdir(parents=True,exist_ok=True)
    flow=(WorkflowBuilder('IndependentProgressModel')
        .load_frozen_model(args.source_model,name='source_model')
        .calibrate_mpi_progress(args.progress_calibration)
        .apply_mpi_progress(str(out/'model.json'),source='source_model')
        .predict_components(125,source='progress_model')
        .report_analysis(dict(prediction=('prediction','prediction')),str(out/'prediction-report.json')))
    executor=GraphExecutor().set_progress_callback(lambda done,total,name:print('PROGRESS_WORKFLOW',done,total,name,flush=True))
    results=flow.execute(executor=executor)
    prediction=results[flow.get_node('prediction').node_id]['prediction']
    prediction_path=out/'prediction-P125.json';prediction_path.write_text(json.dumps(prediction,indent=2,allow_nan=False)+'\n')
    (out/'prediction-P125.json.sha256').write_text(sha256_file(prediction_path)+'\n')
    source=json.loads(pathlib.Path(args.source_model).read_text());direct=attach_progress(source,calibrate_progress(args.progress_calibration))
    frozen=results[flow.get_node('progress_model').node_id]['model']['parameters']
    comparable=lambda model:{key:value for key,value in model.items() if key not in ('template_file','template_sha256')}
    assert comparable(direct)==comparable(frozen)
    assert source['template_sha256']==frozen['template_sha256']
    freeze=dict(prediction_frozen_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        model_sha256=sha256_file(out/'model.json'),prediction_sha256=sha256_file(prediction_path),
        protocol_sha256=sha256_file(out/'model-protocol.json'),source_model_sha256=sha256_file(args.source_model),
        progress_calibration_sha256=sha256_file(args.progress_calibration),target_application_data_read=False,
        training_directories=sorted({str(pathlib.Path(row['path']).parent.parent) for row in source['training_inputs']
            if row['path'].endswith('.work.events.csv')}))
    (out/'freeze-record.json').write_text(json.dumps(freeze,indent=2)+'\n')
    (out/'training-equivalence.json').write_text(json.dumps(dict(passed=True,compute_parameters_unchanged=True,
        direct_policy_parameters_equal=True,template_sha256=frozen['template_sha256'],model_sha256=freeze['model_sha256'],
        nodes=len(flow.build().nodes)),indent=2)+'\n')
    print('PROGRESS_MODEL_FROZEN',json.dumps({key:prediction[key] for key in ('mean_compute_s','mean_communication_s','program_s','communication_topology')}),flush=True)


if __name__=='__main__':main()
