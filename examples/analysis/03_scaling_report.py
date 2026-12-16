"""Submit packaging and independent raw audit for five strong/weak experiment pairs."""
import argparse
import importlib.util
import json
import os
from pathlib import Path

HERE=Path(__file__).resolve().parent


def assemble(inputs,output):
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Report packaging/audit requires Slurm')
    from scaling_cases import observed_case,validate_series
    from original_viewer import export_report
    from verify import verify
    reports=[]
    for path in inputs:
        path=Path(path)
        if path.is_dir():path=path/'report/bottlenecks.json'
        value=json.loads(path.read_text())
        reports.extend(value['applications'] if 'applications' in value else [value])
    expected={(app,mode) for app in ('lulesh','amss','hpcg','lammps','sweep3d') for mode in ('strong','weak')}
    keys=[(row['application'],row['protocol']['scaling']) for row in reports]
    if len(keys)!=10 or set(keys)!=expected:
        raise ValueError('Exactly one complete strong and weak report per application is required')
    output=Path(output).resolve()
    if output.exists():raise ValueError('Refuse to overwrite an earlier report')
    output.mkdir(parents=True)
    reports.sort(key=lambda row:(['lulesh','amss','hpcg','lammps','sweep3d'].index(row['application']),row['protocol']['scaling']))
    summary=[]
    for report in reports:
        root=Path(report['collected_directory']);mode=report['protocol']['scaling']
        problems=[]
        for point in report['scales']:
            point['problem']=observed_case(report['application'],point['processes'],mode,root/('P'+str(point['processes']))/'rep1/baseline-counter')
            problems.append(point['problem'])
        validate_series(problems)
        summary.append(dict(application=report['application'],mode=mode,scales=[p['processes'] for p in report['scales']],
            problems=problems,baseline=report['scaling']['points'],collection=report['collected_directory']))
    bundle=dict(schema=1,kind='strong_weak_bottleneck_bundle',applications=reports,
        independent_applications=5,five_application_coverage=True,strong_weak_coverage=True,job_id=os.environ['SLURM_JOB_ID'])
    # Audit before publishing any HTML so an incomplete pair cannot look accepted.
    path=output/'bottlenecks.json';path.write_text(json.dumps(bundle,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    audit=verify(path,output/'audit.json')
    for app in ('lulesh','amss','hpcg','lammps','sweep3d'):
        target=output/app;target.mkdir()
        export_report(target,dict(bundle,kind='application_strong_weak_pair',
            applications=[row for row in reports if row['application']==app],
            independent_applications=1,five_application_coverage=False))
    export_report(output,bundle)
    (output/'summary.json').write_text(json.dumps(dict(passed=audit['passed'],series=summary),indent=2)+'\n')
    print('STRONG_WEAK_REPORT='+str(output/'report.html'),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs',type=Path,nargs='+',required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.worker:assemble(args.inputs,args.output)
    else:
        spec=importlib.util.spec_from_file_location('prepare_cli',HERE/'00_prepare.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        module.submit('strong-weak-report',Path(__file__).resolve(),
            ['--worker','--inputs',*[p.resolve() for p in args.inputs],'--output',args.output.resolve()],
            cores=16,job_script=HERE/'trace_analysis.sbatch')


if __name__=='__main__':main()
