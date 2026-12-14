"""CLI for the same phase-response backend used by the typed dataflow node."""
import argparse,json,pathlib,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.analysis.phase_response import verify


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--collection',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args();root=pathlib.Path(args.collection);protocol=json.loads((root/'protocol.json').read_text())
    result=verify(root,protocol,dict(phases=str(root/'phase_workload'),lulesh=str(root/'lulesh2.0')))
    pathlib.Path(args.output).write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print(json.dumps(dict(passed=result['passed'],phase_response_checks=len(result['phase_response']),
        per_rank_coverage_checks=len(result['per_rank_hotspot_coverage']),
        maximum_reset_delay_s=max((d for r in result['phase_response'] for d in r['reset_delay_s'].values() if d is not None),default=None),
        sampling_passed=result['sampling']['passed'])),flush=True)


if __name__=='__main__':main()
