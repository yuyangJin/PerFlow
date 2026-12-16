"""Build a reviewable software/hardware report from immutable raw evidence."""
import collections
import hashlib
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / 'python'))
from perflow.analysis.bottlenecks import counters, scaling, diagnose
from .scaling_cases import case_for,validate_series,check_actual_input,observed_case

def load(path):
    return json.loads(Path(path).read_text())

def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')

def mean_metrics(measurements):
    result={}
    for key in ('ipc','cache_mpki','compute_cv','instruction_cv','unit_cost_cv','mean_compute_s','mean_mpi_s','mpi_fraction','imbalance_fraction'):
        values=[m[key] for m in measurements]
        result[key]=statistics.fmean(values)
        result[key+'_range']=[min(values),max(values)]
    result['ranks']=measurements[0]['ranks']
    result['rank_repetitions']=[m['ranks'] for m in measurements]
    result['rank_display_repetition']=1
    return result

def flatten(tree, path=()):
    current=(*path,tree.get('name',''))
    values=[dict(function=tree.get('name'),library=tree.get('library'),file=tree.get('file'),line=tree.get('line'),
                 self_samples=tree.get('self_samples',0),total_samples=tree.get('total_samples',0),
                 self_pct=tree.get('self_pct',0),total_pct=tree.get('total_pct',0),path=list(current))]
    for child in tree.get('children',[]):
        values.extend(flatten(child,current))
    return values

def analyze(root, output=None, post=None, calibration_path=None, archived_calibration=False, point_reports=None):
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Post-analysis requires Slurm')
    root=Path(root).resolve()
    started=time.perf_counter()
    protocol=load(root/'protocol.json')
    complete=load(root/'collection-complete.json')
    if not complete['passed']:
        raise ValueError('Incomplete collection')
    manifest=load(root/'build-manifest.json')
    output=Path(output).resolve() if output is not None else root/'report'
    output.mkdir(exist_ok=True)
    if archived_calibration and calibration_path is None:
        calibration_path=root/'hardware-calibration.json'
    elif calibration_path is None:
        calibration_path=REPO/'build/analysis-demo/hardware-calibration.json'
    calibration_path=Path(calibration_path)
    calibration=load(calibration_path) if calibration_path.exists() else None
    if archived_calibration and calibration is not None and not calibration.get('passed'):
        raise ValueError('Archived hardware calibration has not passed its controls')
    baselines={};points=[];overheads=[];evidence=[];timer_dirs=[];reused_points=[];problems=[];post_calls=[]
    for p in protocol['scales']:
        print(f"ANALYSIS_POINT {protocol['app']} {protocol['scaling']} P{p}",flush=True)
        problem=observed_case(protocol['app'],p,protocol['scaling'],root/('P'+str(p))/'rep1/baseline-counter')
        problems.append(problem)
        explicit=protocol.get('workload_policy')=='explicit-scaling-v1'
        expected=case_for(protocol['app'],p,protocol['scaling']) if explicit else None
        if explicit:check_actual_input(root/('P'+str(p))/'warmup',expected)
        measurements=[];times=[];functions=collections.defaultdict(lambda:dict(calls=0,bytes=0,mpi_s=0.0))
        for rep in range(1,protocol['repetitions']+1):
            directory=root/('P'+str(p))/('rep'+str(rep))
            for mode in ('baseline-counter','counter','baseline-timer','timer'):
                observed=observed_case(protocol['app'],p,protocol['scaling'],directory/mode)
                if observed!=problem:raise ValueError('Different actual workload between baseline/collector/repetitions')
                if explicit:check_actual_input(directory/mode,expected)
            rows=[load(path) for path in (directory/'counter/samples').glob('rank_*.json')]
            if len(rows)!=p:
                raise ValueError('Counter rank count does not match declared process scale')
            measurements.append(counters(rows))
            for row in rows:
                for context in row['contexts']:
                    value=functions[context['function']]
                    value['calls']+=context['calls'];value['bytes']+=context['bytes'];value['mpi_s']+=context['mpi_s']
            for mode in ('counter','timer'):
                base=load(directory/('baseline-'+mode)/'run.json')
                measured=load(directory/mode/'run.json')
                times.append(base['application_s'] if base['application_s'] is not None else base['launch_wall_s'])
                native=None
                if base['application_s'] is not None and measured['application_s'] is not None:
                    native=100*(measured['application_s']/base['application_s']-1)
                overheads.append(dict(processes=p,repetition=rep,mode=mode,
                    baseline_application_s=base['application_s'],measured_application_s=measured['application_s'],
                    baseline_launch_s=base['launch_wall_s'],measured_launch_s=measured['launch_wall_s'],
                    application_overhead_pct=native,launch_overhead_pct=100*(measured['launch_wall_s']/base['launch_wall_s']-1)))
            for path in directory.rglob('*'):
                if path.is_file() and (path.suffix in ('.json','.pflw','.libmap','.meta','.log','.input','.maps','.txt','.yaml') or path.name=='input' or path.name.startswith('in.')):
                    evidence.append(dict(path=str(path.relative_to(root)),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),bytes=path.stat().st_size))
        baselines[p]=times
        metrics=mean_metrics(measurements)
        points.append(dict(processes=p,problem=problem,metrics=metrics,diagnoses=diagnose(metrics,calibration),
            mpi_functions=[dict(function=name,**value) for name,value in sorted(functions.items(),key=lambda x:-x[1]['mpi_s'])]))
        timer_dir=root/('P'+str(p))/'rep1/timer/samples'
        timer_dirs.append(timer_dir)
        target=output/('P'+str(p))
        target.mkdir(exist_ok=True)
        cached=(point_reports or {}).get(p)
        if cached:
            cached=Path(cached)
            source_report=cached.parent/'bottlenecks.json'
            previous=load(source_report)
            expected={row['path']:row['sha256'] for row in previous['evidence']}
            actual={row['path']:row['sha256'] for row in evidence}
            prefix='P'+str(p)+'/rep1/timer/samples/'
            relevant=[key for key in actual if key.startswith(prefix)]
            if not relevant or any(expected.get(key)!=actual[key] for key in relevant):
                raise ValueError('Cached point-analysis inputs differ from the raw trace')
            previous_point=next(row for row in previous['scales'] if row['processes']==p)
            if load(cached/'calltree.json')!=previous_point['calltree'] or load(cached/'node_imbalance.json')!=previous_point['sample_balance']:
                raise ValueError('Cached point-analysis JSON changed since its source report')
            for name in ('calltree.json','node_imbalance.json','hotspot.json','imbalance.json','post.log'):
                source=cached/name
                if source.is_file():shutil.copyfile(source,target/name)
            reused_points.append(dict(processes=p,directory=str(cached),source_report_sha256=hashlib.sha256(source_report.read_bytes()).hexdigest()))
        else:
            command=[str(post or manifest['post']),str(timer_dir),'--json',str(target)]
            post_calls.append(command)
            with (target/'post.log').open('w') as log:
                subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=900)
        tree=load(target/'calltree.json')
        points[-1]['calltree']=tree
        points[-1]['sample_balance']=load(target/'node_imbalance.json')
        points[-1]['hotspots']=sorted((r for r in flatten(tree) if r['self_samples']>0),key=lambda r:-r['self_samples'])[:25]
    validate_series(problems)
    paths=output/'scaling'
    paths.mkdir(exist_ok=True)
    command=[str(post or manifest['post']),'--scalability',*map(str,timer_dirs),'--'+protocol['scaling'],
             '--freq',str(protocol['timer_hz']),'--json',str(paths)]
    post_calls.append(command)
    with (paths/'post.log').open('w') as log:
        subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=1800)
    result=dict(schema=1,application=protocol['app'],collection_job=root.name,analysis_job=os.environ['SLURM_JOB_ID'],
        collected_directory=str(root),protocol=protocol,scaling=scaling(baselines,protocol['scaling']),
        scales=points,overheads=overheads,source_manifest=manifest,
        sample_scalability=load(paths/'scalability.json'),
        reused_point_analysis=reused_points,
        postprocessor_invocations=post_calls,
        calibration=calibration,evidence=evidence,
        measurement_notes=[
            '全程序扩展效率仅使用无采样器基线；误差范围为重复运行范围，不是置信区间。',
            'PMU 硬件指标仅统计主线程、用户态、已包装 MPI 调用之外的区间。计算区间仍可能含文件 I/O 或未包装运行库调用。',
            '调用树来自独立 CPU 周期采样，百分比表示周期样本占比；按墙钟校准的函数耗时为估计量，不是函数直接计时。',
            'MPI 调用时间包括等待；逻辑 payload 不等于实际网络字节。',
            '通用 cache-misses 的硬件映射由处理器/内核决定；不自动等同于 LLC 未命中或内存带宽饱和。',
            'HPCG 使用官方 quick path 作功能测试，不提供正式 HPCG 排名分数。'],
        analysis_s=time.perf_counter()-started)
    save(output/'bottlenecks.json',result)
    from .evidence_viewer import export_report
    export_report(output,result)
    print('ANALYSIS_READY='+str(output/'bottlenecks.json'),flush=True)
    return result

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--input',type=Path,required=True)
    analyze(parser.parse_args().input)
