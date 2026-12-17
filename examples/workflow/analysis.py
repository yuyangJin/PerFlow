"""High-level workflow entry point with the standard analysis report contract."""
from pathlib import Path
import argparse
import json
import sys

ROOT=Path(__file__).resolve().parents[2]
ANALYSIS=ROOT/'examples'/'analysis'
sys.path.insert(0,str(ANALYSIS))
sys.path.insert(0,str(ROOT/'examples'/'pattern'))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--case',required=True)
    parser.add_argument('--archive',type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--workers',type=int,default=16)
    args=parser.parse_args()
    catalog=json.loads((ROOT/'examples'/'pattern'/'profile-cases.json').read_text())['cases']
    if args.case not in catalog:
        raise SystemExit('unsupported case: '+args.case)
    spec=catalog[args.case]
    archive=(args.archive or ROOT/spec['archive']).resolve()
    output=(args.output or ROOT/'results/workflow'/args.case).resolve()
    # The declaration is kept in analysis_workflow.py and is the public
    # primitive-level interface. This command uses the standard acceptance
    # executor so its report contract is byte-for-byte compatible with the
    # direct analysis entry point.
    from analysis_demo import analyze_case
    record=analyze_case(args.case,archive,output,args.workers,spec.get('manifest_sha256'))
    report=output/'report.html'
    print('WORKFLOW_REPORT='+str(report))
    print('WORKFLOW_BUNDLE='+str(output/'bottlenecks.json'))
    print('WORKFLOW_AUDIT='+str(output/'audit.json'))
    return record

if __name__=='__main__':
    main()
