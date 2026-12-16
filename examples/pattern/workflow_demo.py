"""Submit an exclusive run -> collect -> generate -> analyze -> report workflow."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
import uuid

HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/'python'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case',choices=['lulesh','amss','hpcg','lammps','sweep3d'],default='lulesh')
    parser.add_argument('--source',choices=['run','archive'],default='run')
    parser.add_argument('--sampling',choices=['fixed','adaptive'],default='fixed')
    parser.add_argument('--frequency',type=int,default=1000)
    parser.add_argument('--minimum-frequency',type=int,default=125)
    parser.add_argument('--processes',type=int,default=8)
    parser.add_argument('--nodes',type=int,default=1)
    parser.add_argument('--size',type=int,default=30)
    parser.add_argument('--steps',type=int,default=300)
    parser.add_argument('--binary',type=Path)
    parser.add_argument('--app-args',help='Application argument string; use --app-args="..." for leading dashes')
    parser.add_argument('--input-file',action='append',default=[],help='Copy NAME=PATH into each separate run directory')
    parser.add_argument('--nodelist',help='Pin nodes when archived symbol paths differ across node images')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--detach',action='store_true')
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.source=='archive' and not args.nodelist:
        args.nodelist=json.loads((HERE/'profile-cases.json').read_text())['cases'][args.case].get('nodelist')
    if min(args.nodes,args.processes,args.size,args.steps)<1 or args.processes%args.nodes:parser.error('Positive dimensions and equal ranks per node are required')
    if args.case=='lulesh' and round(args.processes**(1/3))**3!=args.processes:parser.error('LULESH needs cubic MPI process counts')
    if args.source=='run' and args.case!='lulesh' and not args.binary:parser.error('Live runs of this application require --binary, plus its --app-args/--input-file as needed')
    input_files={}
    for item in args.input_file:
        if '=' not in item:parser.error('--input-file requires NAME=PATH')
        name,path=item.split('=',1)
        if name in input_files:parser.error('Duplicate input filename')
        input_files[name]=str(Path(path).resolve())
    arguments=shlex.split(args.app_args) if args.app_args is not None else (['-s',str(args.size),'-i',str(args.steps)] if args.case=='lulesh' else [])
    output=(args.output or ROOT/'results/pattern/workflows'/args.case/(args.source+'-'+args.sampling+'-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])).resolve()
    if args.worker:
        if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Slurm required')
        if output.exists():raise ValueError('Output must be a new directory')
        output.mkdir(parents=True)
        started=time.perf_counter()
        try:
            from analysis_workflow import archived_analysis,live_analysis
            if args.source=='archive':
                case=json.loads((HERE/'profile-cases.json').read_text())['cases'][args.case]
                result=archived_analysis(ROOT/case['archive'],args.case,case['processes'],output/'analysis',case['manifest_sha256'])
            else:
                binary=args.binary or Path(os.environ.get('PERFLOW_LULESH_BINARY',str(ROOT.parent/'LULESH/lulesh2.0')))
                from pattern_demo import application_sources,sha
                sources=application_sources(Path(binary).resolve())
                source_hashes={str(path):sha(path) for path in sources}
                calibration=ROOT/'build/analysis-demo/hardware-calibration.json'
                result=live_analysis(binary,args.processes,arguments,output,
                    sampling=args.sampling,frequency=args.frequency,minimum_frequency=args.minimum_frequency,
                    application=args.case,nodes=args.nodes,calibration=calibration if calibration.exists() else None,input_files=input_files)
                if source_hashes!={name:sha(name) for name in source_hashes}:raise ValueError('Application source changed during the workflow')
                result['application_source_files_checked']=len(sources)
                result['application_sources_unchanged']=True if sources else None
            execution=json.loads(Path(result['execution']).read_text())
            if not all(n['state']=='completed' for n in execution['nodes']):raise ValueError('Incomplete analysis graph')
            record=dict(passed=True,case=args.case,source=args.source,sampling=args.sampling,result=result,
                elapsed_s=time.perf_counter()-started,job_id=os.environ['SLURM_JOB_ID'])
            (output/'complete.json').write_text(json.dumps(record,indent=2,allow_nan=False)+'\n')
            print('WORKFLOW_REPORT='+result['report'],flush=True)
        except Exception as error:
            (output/'failed.json').write_text(json.dumps(dict(error=str(error)),indent=2));raise
        return
    if output.exists():parser.error('Output must be a new directory')
    logs=ROOT/'results/pattern/logs';logs.mkdir(parents=True,exist_ok=True)
    command=['sbatch','--parsable','--exclusive','--nodes='+str(args.nodes),'--ntasks='+str(args.processes),
        '--ntasks-per-node='+str(args.processes//args.nodes),'--cpus-per-task=1','--output='+str(logs/'workflow-%j.out'),
        '--error='+str(logs/'workflow-%j.err'),str(HERE/'workflow.sbatch'),str(Path(__file__).resolve()),'--worker',
        '--case',args.case,'--source',args.source,'--sampling',args.sampling,'--frequency',str(args.frequency),
        '--minimum-frequency',str(args.minimum_frequency),'--processes',str(args.processes),'--nodes',str(args.nodes),
        '--size',str(args.size),'--steps',str(args.steps),'--output',str(output)]
    if args.source=='archive':command.insert(2,'--time=01:30:00')
    if args.binary:command+=['--binary',str(args.binary.resolve())]
    if args.app_args is not None:command+=['--app-args='+args.app_args]
    for name,path in input_files.items():command+=['--input-file',name+'='+path]
    if args.nodelist:command.insert(2,'--nodelist='+args.nodelist)
    env=os.environ.copy();env.pop('LD_PRELOAD',None)
    job=subprocess.check_output(command,cwd=ROOT,env=env,text=True).strip().split(';')[0]
    print('SLURM_JOB_ID='+job+'\nLOG='+str(logs/('workflow-'+job+'.out'))+'\nOUTPUT='+str(output),flush=True)
    if args.detach:return
    offset=0
    while True:
        log=logs/('workflow-'+job+'.out')
        if log.exists():
            with log.open(encoding='utf-8',errors='replace') as stream:
                stream.seek(offset);chunk=stream.read();offset=stream.tell()
            if chunk:print(chunk,end='',flush=True)
        if (output/'complete.json').exists():
            print('WORKFLOW_REPORT='+json.loads((output/'complete.json').read_text())['result']['report'],flush=True);return
        if (output/'failed.json').exists():raise RuntimeError('Workflow failed; raw log: '+str(logs/('workflow-'+job+'.err')))
        state=subprocess.check_output(['squeue','-h','-j',job,'-o','%T'],text=True).strip()
        if not state and not (output/'complete.json').exists():raise RuntimeError('Slurm ended without completion; inspect raw logs')
        time.sleep(2)


if __name__=='__main__':main()
