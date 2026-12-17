"""Package and independently audit finished multi-scale analysis reports."""
import argparse
import json
import os
from pathlib import Path

def main():
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Packaging and audit require Slurm')
    parser=argparse.ArgumentParser();parser.add_argument('--inputs',type=Path,nargs='+',required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();applications=[]
    for root in args.inputs:
        check=json.loads((root/'merge-check.json').read_text());result=json.loads((root/'report/bottlenecks.json').read_text())
        if not check['passed'] or len(result['scales'])<3:raise ValueError('Merged trace series is incomplete')
        if [row['processes'] for row in result['scales']]!=check['scales']:raise ValueError('Scale manifest mismatch')
        applications.append(result)
    if len({row['application'] for row in applications})!=5:raise ValueError('Five distinct applications are required')
    if args.output.exists():raise ValueError('Refuse to overwrite a previous report bundle')
    args.output.mkdir(parents=True)
    bundle=dict(schema=1,kind='single_node_scalability_bundle',applications=applications,
        independent_applications=5,five_application_coverage=True,job_id=os.environ['SLURM_JOB_ID'])
    from original_viewer import export_report
    for root,result in zip(args.inputs,applications):export_report(root/'report',result)
    export_report(args.output,bundle)
    from verify import verify
    audit=verify(args.output/'bottlenecks.json',args.output/'audit.json')
    summary=[]
    for report in applications:
        first=report['scaling']['points'][0];last=report['scaling']['points'][-1]
        summary.append(dict(application=report['application'],scales=[row['processes'] for row in report['scales']],
            mode=report['scaling']['mode'],first_baseline_s=first['baseline_s'],last_baseline_s=last['baseline_s'],
            last_efficiency=last['efficiency'],source_batches=report['protocol']['source_batches']))
    (args.output/'summary.json').write_text(json.dumps(dict(passed=audit['passed'],applications=summary),indent=2)+'\n')
    print('FULL_SINGLE_NODE_REPORT='+str(args.output/'report.html'),flush=True)

if __name__=='__main__':main()
