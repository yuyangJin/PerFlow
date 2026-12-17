"""Merge compatible archived scales without repeating application runs."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
from scaling_cases import case_for,check_actual_input

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[1]

def load(path):return json.loads(Path(path).read_text())
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def save(path,value):Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')

def problem_signature(app,root,p):
    """Compare the actual frozen workload, allowing only process decomposition."""
    directory=root/('P'+str(p))/'rep1/baseline-counter'
    protocol=load(root/'protocol.json')
    if protocol.get('workload_policy')=='explicit-scaling-v1':
        case=case_for(app,p,protocol['scaling']);check_actual_input(directory,case)
        key='work_units' if protocol['scaling']=='strong' else 'work_units_per_process'
        return dict(mode=protocol['scaling'],invariant=key,value=case[key],iterations=case['iterations'],policy='explicit-scaling-v1')
    record=load(directory/'run.json')
    args=record['command'];binary=load(root/'build-manifest.json')['binaries'][app]['path']
    if binary not in args:raise ValueError('Application binary not present in archived command')
    flags=args[args.index(binary)+1:]
    if app=='lulesh':return dict(arguments=flags,scope='fixed local grid and steps')
    if app=='hpcg':return dict(arguments=flags,scope='fixed local grid and quick-path run')
    if app=='amss':return dict(input_sha256=digest(directory/'case.input'),scope='fixed global grid and steps')
    if app=='lammps':return dict(input_sha256=digest(directory/'in.lj'),scope='fixed atoms and timesteps')
    if app=='sweep3d':
        lines=(directory/'input').read_text().splitlines()
        first=lines[0].split()
        return dict(problem=lines[1:],blocking=first[2:],scope='fixed global problem; rank-grid and remainder distribution vary')
    raise ValueError('Unknown archived application: '+app)

def plan(inputs):
    records=[];scales={};signature=None;reference=None;calibration=None
    for root in inputs:
        root=Path(root).resolve();protocol=load(root/'protocol.json');complete=load(root/'collection-complete.json')
        if not complete.get('passed'):raise ValueError('Incomplete source collection: '+str(root))
        manifest=load(root/'build-manifest.json');app=protocol['app']
        key=(app,protocol['scaling'],protocol['repetitions'],protocol['timer_hz'],manifest['binaries'][app]['sha256'],protocol.get('workload_policy','legacy-native'))
        if reference is None:reference=key
        if key!=reference:raise ValueError('Different application, workload mode, repeats, sampling frequency or binary')
        current_calibration=root/'hardware-calibration.json'
        if not current_calibration.is_file():raise ValueError('Archived calibration missing: '+str(root))
        if calibration is None:calibration=digest(current_calibration)
        if digest(current_calibration)!=calibration:raise ValueError('Collections use different hardware calibration inputs')
        for p in protocol['scales']:
            if p in scales:raise ValueError('Duplicate process scale; choose one complete collection per scale: '+str(p))
            actual=problem_signature(app,root,p)
            if signature is None:signature=actual
            if actual!=signature:raise ValueError('Actual problem size/steps differ between archived scales')
            for rep in range(1,protocol['repetitions']+1):
                directory=root/('P'+str(p))/('rep'+str(rep))
                for mode in ('baseline-counter','counter','baseline-timer','timer'):
                    row=load(directory/mode/'run.json')
                    if row['exit_code'] or row['processes']!=p or row['app']!=app:raise ValueError('Invalid archived run')
                    if protocol.get('workload_policy')=='explicit-scaling-v1':
                        check_actual_input(directory/mode,case_for(app,p,protocol['scaling']))
            scales[p]=root/('P'+str(p))
        records.append(dict(directory=str(root),collection_job=root.name,scales=protocol['scales'],
            protocol_sha256=digest(root/'protocol.json'),calibration_sha256=calibration,
            source_sha256=protocol.get('collection_source_sha256'),protocol=protocol,manifest=manifest))
    if len(scales)<3:raise ValueError('This acceptance series requires at least three distinct scales')
    return records,scales,signature

def merge(inputs,output,source_archives=()):
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Trace preparation and analysis require Slurm')
    records,scales,signature=plan(inputs);output=Path(output).resolve()
    if output.exists():raise ValueError('Refuse to overwrite a previous merged collection')
    output.mkdir(parents=True)
    for p,source in sorted(scales.items()):(output/('P'+str(p))).symlink_to(source,target_is_directory=True)
    first=records[0];original=Path(first['directory'])
    protocol=dict(first['protocol']);protocol['scales']=sorted(scales)
    if protocol.get('workload_policy')=='explicit-scaling-v1':
        protocol['problem_series']=[case_for(protocol['app'],p,protocol['scaling']) for p in sorted(scales)]
    protocol.pop('collection_source_sha256',None)
    protocol['source_batches']=[{key:value for key,value in row.items() if key not in ('protocol','manifest')} for row in records]
    protocol['problem_signature']=signature
    protocol['preparation']='Read-only links to separately collected exclusive-node batches; no application runs during merge'
    save(output/'protocol.json',protocol);save(output/'build-manifest.json',first['manifest'])
    shutil.copyfile(original/'hardware-calibration.json',output/'hardware-calibration.json')
    if (original/'topology.txt').exists():shutil.copyfile(original/'topology.txt',output/'topology.txt')
    source_root=output/'source-batches';source_root.mkdir()
    for row in records:
        source=Path(row['directory'])/'sources'
        if source.is_dir():shutil.copytree(source,source_root/row['collection_job'])
    for path in source_archives:
        path=Path(path).resolve();shutil.copyfile(path,source_root/path.name)
    save(output/'collection-complete.json',dict(passed=True,app=protocol['app'],scales=sorted(scales),
        repetitions=protocol['repetitions'],source_batches=protocol['source_batches'],application_runs_during_merge=0))
    print('MERGED_TRACE_READY='+str(output),flush=True)
    from report import analyze
    cached={p:source.parent/'report'/('P'+str(p)) for p,source in scales.items()}
    result=analyze(output,archived_calibration=True,point_reports=cached)
    save(output/'merge-check.json',dict(passed=True,application=protocol['app'],scales=sorted(scales),
        source_batches=protocol['source_batches'],problem_signature=signature,application_runs=0,
        scalability_points=len(result['sample_scalability']['scales']),baseline_points=len(result['scaling']['points'])))
    print('SCALABILITY_REPORT='+str(output/'report/report.html'),flush=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs',type=Path,nargs='+',required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--source-archives',type=Path,nargs='*',default=[])
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.worker:merge(args.inputs,args.output,args.source_archives)
    else:
        spec=importlib.util.spec_from_file_location('prepare_cli',HERE/'00_prepare.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        values=['--worker','--inputs',*[p.resolve() for p in args.inputs],'--output',args.output.resolve()]
        if args.source_archives:values+=['--source-archives',*[p.resolve() for p in args.source_archives]]
        module.submit('merge-trace-scales',Path(__file__).resolve(),values,cores=16,job_script=HERE/'trace_analysis.sbatch')

if __name__=='__main__':main()
