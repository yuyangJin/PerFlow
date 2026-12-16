"""Check the current generated passes against freshly collected fixed/adaptive traces."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'python'))
from perflow import PerFlow
from perflow.analysis.application_run import validate_application_output
from analysis_workflow import declare_analysis


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Slurm required')
    args.output.mkdir(parents=True,exist_ok=False);records=[]
    for mode in ('fixed','adaptive'):
        previous=args.root/'results/pattern/live-v3'/mode
        collection=json.loads((previous/'collection/summary.json').read_text())
        for step in collection['order']:
            directory=previous/'collection'/step
            validate_application_output('lulesh',directory,(directory/'run.log').read_text())
        flow=PerFlow('Reanalysis '+mode)
        data=flow.operation('read_trace_evidence',dict(directory=collection['samples'],post=str(args.root/'build/pattern-tools/post/bin/perflow_post_analysis'),
            output_path={'$output':'evidence-1'},application='lulesh',counter_trace=collection['counter_samples'],processes=8,
            calibration=str(args.root/'build/analysis-demo/hardware-calibration.json'),collection_summary=str(previous/'collection/summary.json')))
        result=flow.report(output=args.output/mode,**declare_analysis(flow,data,processes=8))
        parts=json.loads(Path(result['results']).read_text())['outputs']['analysis']['parts']
        reference=json.loads((previous/'analysis/execution/results.json').read_text())['outputs']['analysis']['parts']
        if parts!=reference:raise ValueError('Reanalysis differs from the original end-to-end run: '+mode)
        records.append(dict(sampling=mode,backend_equal=True,new_application_run=False,report=result['report']))
    record=dict(passed=True,replays=records)
    (args.output/'complete.json').write_text(json.dumps(record,indent=2)+'\n')
    print('LIVE_REANALYSIS_EQUIVALENT='+json.dumps(record),flush=True)


if __name__=='__main__':main()
