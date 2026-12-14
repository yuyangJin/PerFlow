"""Prospective held-out checks; never modifies the frozen model or prediction."""
import argparse,json,pathlib,statistics,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.dataflow import WorkflowBuilder,GraphExecutor
from perflow.dataflow.graph import NodeState
from perflow.analysis.work_model import validate,sha256_file,read_templates


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--model',required=True);parser.add_argument('--collection',required=True)
    parser.add_argument('--output',required=True);args=parser.parse_args()
    root=pathlib.Path(args.model);collection=pathlib.Path(args.collection);out=pathlib.Path(args.output);out.mkdir(parents=True,exist_ok=True)
    freeze=json.loads((root/'freeze-record.json').read_text());model=json.loads((root/'model.json').read_text())
    assert sha256_file(root/'model.json')==freeze['model_sha256']
    assert sha256_file(root/'prediction-P125.json')==freeze['prediction_sha256']
    assert sha256_file(root/'model-protocol.json')==freeze['protocol_sha256']
    # Validate the template certificate as well as parameters and frozen output.
    templates=read_templates(model,root/'model.json');del templates
    assert json.loads((root/'training-equivalence.json').read_text())['passed']
    assert json.loads((root/'prediction-equivalence.json').read_text())['passed']
    directories=[str(collection/'P125'/('rep%d'%rep)) for rep in range(1,4)]
    for directory in map(pathlib.Path,directories):
        assert json.loads((directory/'context-equivalence.json').read_text())['passed']
        assert abs(json.loads((directory/'summary.json').read_text())['overhead_pct'])<=5
    flow=(WorkflowBuilder('ProspectiveHeldoutValidation')
        .load_frozen_prediction(str(root/'prediction-P125.json'))
        .load_work_runs(directories,name='heldout',after='prediction',allow_repetitions=True)
        .extract_work_components(str(collection/'bin/lulesh2.0'),source='heldout')
        .validate_component_details()
        .validate_predictions(directories[0],name='rep1')
        .validate_predictions(directories[1],name='rep2')
        .validate_predictions(directories[2],name='rep3')
        .report_analysis(dict(rep1=('rep1','summary'),rep2=('rep2','summary'),rep3=('rep3','summary'),
                              components=('component_validation','summary')),str(out/'validation-report.json')))
    executor=GraphExecutor().set_progress_callback(lambda done,total,name:print('VALIDATION_WORKFLOW',done,total,name,flush=True))
    results=flow.execute(executor=executor);parts=results[flow.get_node('report').node_id]['report']['parts']
    assert all(n.state==NodeState.COMPLETED for n in flow.build().nodes)
    prediction=json.loads((root/'prediction-P125.json').read_text());measurements=[]
    for repetition,directory in enumerate(directories,1):
        result=parts['rep%d'%repetition];assert result==validate(prediction,directory)
        measurements.append(dict(repetition=repetition,error_pct=result['error_pct'],actual=result['actual'],
                                 passed=result['passed_5pct'],sampling_overhead_pct=result['sampling_overhead_pct']))
    metrics=('mean_compute_s','mean_communication_s','program_s')
    report=dict(passed=all(m['passed'] for m in measurements),backend_equivalence=True,
        frozen_prediction_before_collection=True,model_sha256=freeze['model_sha256'],prediction_sha256=freeze['prediction_sha256'],
        repetitions=measurements,
        median_errors_pct={key:statistics.median(m['error_pct'][key] for m in measurements) for key in metrics},
        maximum_absolute_errors_pct={key:max(abs(m['error_pct'][key]) for m in measurements) for key in metrics},
        goal_complete=False)
    (out/'holdout-checks.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2),flush=True)


if __name__=='__main__':main()
