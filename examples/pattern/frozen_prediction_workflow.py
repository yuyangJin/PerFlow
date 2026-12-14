"""Execute a frozen model through the high-level API, without retraining."""
import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'python'))
from perflow.dataflow import WorkflowBuilder, GraphExecutor
from perflow.dataflow.graph import NodeState
from perflow.analysis.work_model import predict, read_templates, sha256_file


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', required=True)
    parser.add_argument('--reference', required=True)
    parser.add_argument('--processes', type=int, default=125)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    model_path = pathlib.Path(args.model)
    reference_path = pathlib.Path(args.reference)
    out = pathlib.Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    model_hash = sha256_file(model_path)
    reference_hash = sha256_file(reference_path)
    assert reference_hash == reference_path.with_name(reference_path.name + '.sha256').read_text().strip()
    flow = (WorkflowBuilder('FrozenModelPrediction')
        .load_frozen_model(str(model_path))
        .predict_components(args.processes)
        .report_analysis(dict(prediction=('prediction', 'prediction')), str(out / 'prediction-report.json')))
    executor = GraphExecutor().set_progress_callback(
        lambda done, total, name: print('PATTERN_PREDICTION', done, total, name, flush=True))
    results = flow.execute(executor=executor)
    prediction = results[flow.get_node('prediction').node_id]['prediction']
    assert prediction == json.loads(reference_path.read_text())
    assert all(node.state == NodeState.COMPLETED for node in flow.build().nodes)
    parameters = json.loads(model_path.read_text())
    direct = predict(parameters, read_templates(parameters, model_path), args.processes)
    without_certificate = dict(prediction)
    without_certificate.pop('model_sha256')
    assert direct == without_certificate
    assert sha256_file(model_path) == model_hash and sha256_file(reference_path) == reference_hash
    checks = dict(passed=True, backend_equivalence=True, frozen_prediction_equivalence=True,
        model_unchanged=True, model_sha256=model_hash, reference_sha256=reference_hash,
        nodes=len(flow.build().nodes), edges=len(flow.build().edges), retrained=False)
    (out / 'prediction-checks.json').write_text(json.dumps(checks, indent=2) + '\n')
    print('PATTERN_FROZEN_PREDICTION_VERIFIED', json.dumps(checks), flush=True)


if __name__ == '__main__':
    main()
