"""Use a frozen model's service/progress policy to diagnose a real trace.

Observed computation is used for cause reconstruction. This script never
changes or evaluates the model's frozen held-out prediction accuracy.
"""
import argparse,json,pathlib,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.dataflow import WorkflowBuilder,GraphExecutor
from perflow.analysis.dependency_diagnosis import analyze
from perflow.analysis.work_model import sha256_file


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--model',required=True);parser.add_argument('--directory',required=True)
    parser.add_argument('--executable',required=True);parser.add_argument('--output',required=True);args=parser.parse_args()
    out=pathlib.Path(args.output);out.mkdir(parents=True,exist_ok=True)
    flow=(WorkflowBuilder('FrozenPolicyWaitDiagnosis').load_frozen_model(args.model)
        .load_dependency_trace(args.directory)
        .diagnose_waits(args.executable,model_source='component_model')
        .report_analysis(dict(wait_causes=('wait_causes','summary')),str(out/'wait-report.json')))
    executor=GraphExecutor().set_progress_callback(lambda done,total,name:print('CALIBRATED_WAIT_WORKFLOW',done,total,name,flush=True))
    results=flow.execute(executor=executor);report=results[flow.get_node('report').node_id]['report']['parts']['wait_causes']
    parameters=json.loads(pathlib.Path(args.model).read_text());direct=analyze(args.directory,args.executable,model=parameters)
    direct['model_sha256']=sha256_file(args.model);assert report==direct
    assert report['is_prediction'] is False and report['calibrated_services']
    checks=dict(passed=True,backend_equivalence=True,is_prediction=False,nodes=len(flow.build().nodes),
        model_sha256=report['model_sha256'],progress_policy=report['progress_policy'],
        receiver_progress_messages=report['receiver_progress_messages'],functions=[row['function'] for row in report['by_function']],
        measured_mean_mpi_s=report['measured_mean_mpi_s'],reconstructed_mean_mpi_s=report['reconstructed_mean_mpi_s'])
    for row in report['by_function']:
        worst=row['worst'];print('WAIT_CAUSE',json.dumps(dict(function=row['function'],mean_rank_blocked_s=row['mean_rank_blocked_s'],
            rank=worst['rank'],origin_rank=worst['origin_rank'],origin_kind=worst['origin_kind'],upstream=worst['upstream_location'][:3])),flush=True)
    (out/'wait-checks.json').write_text(json.dumps(checks,indent=2)+'\n');print('CALIBRATED_WAIT_BACKEND_EQUIVALENT',flush=True)


if __name__=='__main__':main()
