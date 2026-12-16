"""Evidence-based bottleneck metrics independent of any application name.

Counter values must be measured without multiplexing. MPI time includes waits;
generic cache misses never establish DRAM bandwidth saturation by themselves.
"""
import math
import statistics

def ratio(a, b):
    return a / b if b > 0 else None

def coefficient_of_variation(values):
    mean = statistics.fmean(values)
    return statistics.pstdev(values) / mean if mean > 0 else 0.0

def counters(rows):
    if not rows or sorted(r['rank'] for r in rows) != list(range(len(rows))):
        raise ValueError('Incomplete or duplicate rank set')
    if not all(r['valid'] and r['coverage'] >= .99 and r['affinity_count'] == 1 for r in rows):
        raise ValueError('Invalid PMU coverage/binding')
    if len({(r['host'], r['cpu']) for r in rows}) != len(rows):
        raise ValueError('Shared CPU binding')
    output = []
    for row in sorted(rows, key=lambda r:r['rank']):
        c, m = row['compute'], row['mpi']
        if any(not math.isfinite(v) or v < 0 for value in (c, m) for v in value.values()):
            raise ValueError('Negative or nonfinite measurements')
        if abs(row['region_s'] - c['wall_s'] - m['wall_s'] - row['observer_s']) > 1e-6:
            raise ValueError('Nonconserving timing partition')
        if not c['instructions'] or not c['cycles']:
            raise ValueError('Empty compute counters')
        output.append(dict(rank=row['rank'], host=row['host'], cpu=row['cpu'], coverage=row['coverage'],
            compute_s=c['wall_s'], mpi_s=m['wall_s'], observer_s=row['observer_s'],
            region_s=row['region_s'], instructions=c['instructions'], cycles=c['cycles'],
            cache_misses=c['cache_misses'], ipc=c['instructions']/c['cycles'],
            cache_mpki=1000*c['cache_misses']/c['instructions'],
            cpu_utilization=ratio(c['cpu_s'],c['wall_s']),
            instruction_cost_ns=1e9*c['wall_s']/c['instructions']))
    instructions=sum(r['instructions'] for r in output)
    cycles=sum(r['cycles'] for r in output)
    misses=sum(r['cache_misses'] for r in output)
    compute=[r['compute_s'] for r in output]
    costs=[r['instruction_cost_ns'] for r in output]
    return dict(ranks=output, ipc=instructions/cycles, cache_mpki=1000*misses/instructions,
        compute_cv=coefficient_of_variation(compute), instruction_cv=coefficient_of_variation([r['instructions'] for r in output]),
        unit_cost_cv=coefficient_of_variation(costs), mean_compute_s=statistics.fmean(compute),
        mean_mpi_s=statistics.fmean(r['mpi_s'] for r in output),
        mpi_fraction=sum(r['mpi_s'] for r in output)/sum(r['compute_s']+r['mpi_s'] for r in output),
        imbalance_fraction=(max(compute)-statistics.fmean(compute))/max(compute) if max(compute)>0 else 0,
        scope=rows[0]['scope'])

def scaling(times, mode):
    if mode not in ('weak','strong') or len(times)<2:
        raise ValueError('Strong/weak scaling needs at least two scales')
    points=[]
    base_p=min(times);base=statistics.fmean(times[base_p])
    if base<=0:
        raise ValueError('Positive baseline runtime required')
    for p,values in sorted(times.items()):
        if not values or any(not math.isfinite(v) or v<=0 for v in values):
            raise ValueError('Invalid baseline runtime')
        actual=statistics.fmean(values)
        ideal=base*(base_p/p if mode=='strong' else 1)
        points.append(dict(processes=p,baseline_s=actual,baseline_range_s=[min(values),max(values)],
            repetitions=len(values),ideal_s=ideal,efficiency=ideal/actual,speedup=base/actual))
    return dict(mode=mode,base_processes=base_p,points=points,
                exists=points[-1]['efficiency']<.9,efficiency_threshold=.9,
                statistic='Mean unprofiled application runtime; HPCG uses complete launch wall time in quick-path mode')

def diagnose(metrics, calibration=None):
    results=[]
    def add(kind, status, title, evidence, limitation, suggestion):
        results.append(dict(kind=kind,status=status,title=title,evidence=evidence,limitation=limitation,suggestion=suggestion))
    add('balance','detected' if metrics['compute_cv']>.10 else 'not_detected','计算均衡性',
        dict(compute_cv=metrics['compute_cv'],instruction_cv=metrics['instruction_cv'],unit_cost_cv=metrics['unit_cost_cv']),
        '工作量不均与单位指令成本差异分别呈现；不能仅按耗时差异断定硬件原因。',
        '定位最慢 rank 的调用路径，检查分区工作量与 CPU/NUMA 放置。')
    add('communication','detected' if metrics['mpi_fraction']>.20 else 'not_detected','通信与同步时间',
        dict(mpi_fraction=metrics['mpi_fraction'],mean_mpi_s=metrics['mean_mpi_s']),
        'MPI 调用时间含依赖等待；不是网络纯传输时间，也不能据此断定网络带宽瓶颈。',
        '按 MPI 函数和调用位置查看等待、调用次数及逻辑消息大小。')
    if calibration:
        reference=calibration['compute']
        miss_threshold=max(5.0,4*reference['cache_mpki'])
        ipc_threshold=.75*reference['ipc']
        detected=metrics['cache_mpki']>miss_threshold and metrics['ipc']<ipc_threshold
        add('memory','candidate' if detected else 'not_detected','缓存与访存压力',
            dict(cache_mpki=metrics['cache_mpki'],ipc=metrics['ipc'],cache_mpki_threshold=miss_threshold,ipc_threshold=ipc_threshold,
                 reference=reference,calibration_job=calibration['job_id']),
            '同平台计数器和受控负载对照支持访存压力候选；通用 cache-misses 不等同于特定层级缺失或 DRAM 带宽饱和。',
            '检查热点数据访问、局部性、布局和 NUMA；需要带宽饱和结论时补充内存控制器测量。')
    else:
        add('memory','insufficient_evidence','缓存与访存压力',dict(cache_mpki=metrics['cache_mpki'],ipc=metrics['ipc']),
            '尚未导入同平台对照校准；展示实测硬件指标，不作阈值归因。','先运行 00_calibrate.py。')
    return results
