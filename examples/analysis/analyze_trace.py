"""Analyze existing trace directories; never launch an application or collector."""
import argparse
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[1]
sys.path.insert(0,str(REPO/'python'))
from perflow.analysis.profile import read_samples,library_map
from perflow.analysis.bottlenecks import counters,diagnose

def save(path,value):
    Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')

def raw_samples(directory):
    """Validate a complete, uncompressed PFLW/libmap rank set before analysis."""
    directory=Path(directory)
    files=list(directory.glob('perflow_mpi_rank_*.pflw'))
    ranks={};evidence=[]
    for path in files:
        match=re.fullmatch(r'perflow_mpi_rank_(\d+)\.pflw',path.name)
        if not match or int(match[1]) in ranks:
            raise ValueError('Invalid or duplicate trace rank filename: '+path.name)
        rank=int(match[1]);entries=read_samples(path)
        mapping=path.with_suffix('.libmap')
        if not library_map(mapping):raise ValueError('Empty library map: '+str(mapping))
        ranks[rank]=dict(rank=rank,weighted_samples=sum(weight for _,weight in entries),stacks=len(entries))
        for item in (path,mapping,path.with_suffix('.meta')):
            if item.exists():evidence.append(dict(path=item.name,sha256=hashlib.sha256(item.read_bytes()).hexdigest(),bytes=item.stat().st_size))
    if not ranks or set(ranks)!=set(range(len(ranks))):
        raise ValueError('Trace requires a contiguous, complete rank set starting at rank 0')
    return [ranks[i] for i in sorted(ranks)],evidence

def sample_balance(tree,imbalance):
    """Rank-normalized sample occupancy, explicitly separate from timed work."""
    rows={row['node_id']:row for row in imbalance['items']};entries=[];n=imbalance['num_ranks']
    def walk(node):
        values=[0.0]*n
        for rank,value in rows.get(node['node_id'],{}).get('pct_nonzero',[]):
            if not 0<=rank<n or not math.isfinite(value) or value<0:raise ValueError('Invalid per-rank sample percentage')
            values[rank]=value
        mean=statistics.fmean(values)
        if mean>=1 and node['name']!='[root]':
            cv=statistics.pstdev(values)/mean
            entries.append(dict(node_id=node['node_id'],function=node['name'],mean_pct=mean,cv=cv,rank_percentages=values,detected=cv>.1))
        for child in node.get('children',[]):walk(child)
    walk(tree)
    entries.sort(key=lambda row:-row['cv'])
    return dict(kind='rank_sample_occupancy',threshold_cv=.1,minimum_mean_pct=1.,
        exists=any(row['detected'] for row in entries),entries=entries,
        limitation='Rank-normalized sampled occupancy, not direct function time or instruction-work imbalance')

def export_viewer(output,result):
    from original_viewer import export_report
    export_report(output,result)

def export_single_html(output,result):
    from original_viewer import export_single_html as export
    export(output,result)

def analyze_raw(trace,output,post,app=None,counter_trace=None,calibration=None):
    if calibration and not counter_trace:raise ValueError('Raw trace calibration requires an existing --counter-trace directory')
    started=time.perf_counter();ranks,evidence=raw_samples(trace);p=len(ranks)
    output.mkdir(parents=True,exist_ok=False)
    target=output/'json_out';target.mkdir()
    with (output/'post.log').open('w') as log:
        subprocess.run([str(post),str(trace),'--json',str(target)],stdout=log,stderr=subprocess.STDOUT,check=True,timeout=300)
    tree=json.loads((target/'calltree.json').read_text());imbalance=json.loads((target/'node_imbalance.json').read_text())
    if imbalance['num_ranks']!=p or tree['total_samples']!=sum(row['weighted_samples'] for row in ranks):
        raise ValueError('Postprocessor rank/sample totals differ from validated trace')
    balance=sample_balance(tree,imbalance);metrics=None;mpi=[];cal=None
    missing=lambda kind,title,reason:dict(kind=kind,title=title,status='insufficient_evidence',evidence={},limitation=reason,suggestion='补充对应的已有采集数据后重新分析。')
    diagnoses=[dict(kind='sample_balance',title='函数采样占比均衡性',status='detected' if balance['exists'] else 'not_detected',
        evidence=dict(threshold_cv=.1,significant_functions=len(balance['entries'])),
        limitation='按各 rank 的采样占比比较调用路径分布；不等同于实测函数耗时或计算工作量均衡性。',suggestion='在调用树和各 rank 占比中定位差异显著的路径。')]
    if counter_trace:
        paths=list(counter_trace.glob('rank_*.json'));rows=[json.loads(path.read_text()) for path in paths]
        if len(rows)!=p:raise ValueError('PMU directory and sampled trace have different rank counts')
        metrics=counters(rows)
        if calibration:
            cal=json.loads(calibration.read_text())
            if not cal.get('passed'):raise ValueError('Hardware calibration has not passed its controls')
        diagnoses=diagnose(metrics,cal)
        aggregate={}
        for row in rows:
            for context in row.get('contexts',[]):
                value=aggregate.setdefault(context['function'],dict(function=context['function'],calls=0,bytes=0,mpi_s=0.))
                for key in ('calls','bytes','mpi_s'):value[key]+=context[key]
        mpi=sorted(aggregate.values(),key=lambda row:-row['mpi_s'])
        for path in paths:evidence.append(dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),bytes=path.stat().st_size))
        if calibration:evidence.append(dict(path=str(calibration),sha256=hashlib.sha256(calibration.read_bytes()).hexdigest(),bytes=calibration.stat().st_size))
    else:
        diagnoses.extend([missing('communication','通信与同步时间','没有导入 MPI 调用计时，不能从调用栈样本恢复精确 MPI 时间。'),
                          missing('memory','缓存与访存压力','trace 没有 instructions/cycles/cache-misses 计数，不能计算 IPC/MPKI。')])
    result=dict(schema=1,application=app or trace.name,input_kind='raw_trace',collection_job='已有 trace',analysis_job=os.environ['SLURM_JOB_ID'],
        collected_directory=str(trace),sample_unit='加权样本',
        protocol=dict(scales=[p],repetitions=1,scaling=None,input_kind='raw_trace'),
        scaling=dict(available=False,exists=None,points=[dict(processes=p,baseline_s=None,efficiency=None)],base_processes=p,
                     reason='单次 trace 缺少可比的多个规模和无采样器基线；不生成扩展效率。'),
        scales=[dict(processes=p,metrics=metrics,diagnoses=diagnoses,mpi_functions=mpi,calltree=tree,
                     sample_balance=imbalance,sample_balance_analysis=balance,trace_ranks=ranks)],
        overheads=[],calibration=cal,source_manifest=dict(binaries={}),evidence=evidence,
        capabilities=dict(hotspots=True,sample_balance=True,hardware=metrics is not None,mpi_timing=metrics is not None,scalability=False),
        analysis_tools=dict(post=str(post),post_sha256=hashlib.sha256(Path(post).read_bytes()).hexdigest()) if Path(post).is_file() else {},
        measurement_notes=[
            '本次只读取已有 trace，未运行应用、采样器或硬件校准。',
            '热点和调用树表示加权样本占比；具体时间/周期含义由原采集方式决定。',
            '函数采样分布均衡性与计算耗时、指令工作量均衡性分别处理。',
            '缺少 PMU 计数时不生成 IPC/MPKI；缺少可比多规模与基线时不生成扩展效率。',
            'PMU 伴随目录可能来自独立计数运行，其数值不回填为本 trace 的逐函数计数。',
            '源文件和应用/共享库符号需可访问；缺失符号保留未知结果。'],analysis_s=time.perf_counter()-started)
    export_viewer(output,result);return result

def worker(args):
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Trace analysis requires Slurm')
    trace=args.trace.resolve();output=args.output.resolve()
    if not trace.is_dir():raise ValueError('Trace directory does not exist: '+str(trace))
    if output==trace or trace in output.parents:raise ValueError('Output must be outside the read-only input trace directory')
    if output.exists():raise ValueError('Refuse to overwrite output directory: '+str(output))
    if args.calibration and not args.calibration.is_file():raise ValueError('Calibration file does not exist')
    if args.counter_trace and not args.counter_trace.is_dir():raise ValueError('Counter trace directory does not exist')
    post=args.post.resolve() if args.post else REPO/'build/analysis-demo/perflow/bin/perflow_post_analysis'
    if not post.is_file():raise ValueError('Postprocessor unavailable; provide --post /path/to/perflow_post_analysis')
    if (trace/'protocol.json').is_file() and (trace/'collection-complete.json').is_file():
        if args.counter_trace or args.app:raise ValueError('Archived collection already defines application and counter directories')
        from report import analyze
        output.mkdir(parents=True)
        result=analyze(trace,output=output,post=post,calibration_path=args.calibration,archived_calibration=True)
        result['input_kind']='collection_trace';save(output/'bottlenecks.json',result);export_viewer(output,result)
    else:
        result=analyze_raw(trace,output,post,args.app,args.counter_trace,args.calibration)
    save(output/'analysis-run.json',dict(passed=True,trace=str(trace),output=str(output),
        analysis_job=os.environ['SLURM_JOB_ID'],input_kind=result['input_kind'],application_executed=False,collector_executed=False))
    print('TRACE_ANALYSIS_READY='+str(output/'report.html'),flush=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trace',type=Path,required=True,help='Existing PFLW/libmap directory or complete archived collection')
    parser.add_argument('--output',type=Path,required=True,help='New output directory outside the input trace')
    parser.add_argument('--app',help='Display label for a raw trace; no application is launched')
    parser.add_argument('--post',type=Path,help='Existing postprocessor binary')
    parser.add_argument('--counter-trace',type=Path,help='Optional existing PMU/MPI rank JSON directory')
    parser.add_argument('--calibration',type=Path,help='Optional archived same-platform hardware calibration JSON')
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args()
    for field in ('trace','output','post','counter_trace','calibration'):
        value=getattr(args,field)
        if value is not None:setattr(args,field,value.resolve())
    if args.worker:worker(args)
    else:
        spec=importlib.util.spec_from_file_location('prepare_cli',HERE/'00_prepare.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        values=['--worker','--trace',args.trace,'--output',args.output]
        for field in ('post','counter_trace','calibration','app'):
            value=getattr(args,field)
            if value is not None:values+=['--'+field.replace('_','-'),value]
        module.submit('trace-analysis',Path(__file__).resolve(),values,cores=16,job_script=HERE/'trace_analysis.sbatch')

if __name__=='__main__':main()
