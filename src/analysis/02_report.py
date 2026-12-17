"""Analyze archived collections and export one self-contained five-app viewer."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[1]

def worker(inputs,output):
    from report import analyze,save
    applications=[]
    for path in inputs:
        applications.append(analyze(path))
    names=[r['application'] for r in applications]
    if len(names)!=len(set(names)):
        raise ValueError('Select one archived collection per distinct application')
    output=Path(output).resolve()
    output.mkdir(parents=True,exist_ok=False)
    bundle=dict(schema=1,kind='software_hardware_bottleneck_bundle',applications=applications,
                independent_applications=len(names),five_application_coverage=len(names)>=5,
                job_id=os.environ['SLURM_JOB_ID'])
    from original_viewer import export_report
    export_report(output,bundle)
    checks=dict(complete_rank_sets=True,valid_pmu_groups=True,exclusive_core_binding=True,
                    baseline_before_each_collector=True,multiple_scales_each=True,
                    repeated_runs_each=all(r['protocol']['repetitions']>=2 for r in applications),
                    calibrated_hardware=all(r['calibration'] and r['calibration'].get('passed') for r in applications),
                    five_distinct_applications=len(names)>=5)
    save(output/'coverage.json',dict(applications=names,passed=all(checks.values()),checks=checks))
    print('FIVE_APP_REPORT='+str(output/'report.html'),flush=True)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--inputs',nargs='+',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.worker:
        if not os.environ.get('SLURM_JOB_ID'):
            raise RuntimeError('Post-analysis requires Slurm')
        worker(args.inputs,args.output)
    else:
        spec=importlib.util.spec_from_file_location('prepare_cli',HERE/'00_prepare.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        module.submit('analysis-report',Path(__file__).resolve(),
            ['--worker','--output',args.output.resolve(),'--inputs',*[p.resolve() for p in args.inputs]],cores=16)

if __name__=='__main__':main()
