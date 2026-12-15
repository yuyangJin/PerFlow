"""Audit existing paired trace jobs on Slurm without running applications."""
import argparse
import json
import os
from pathlib import Path
import statistics


def distribution(values):
    values = sorted(values)
    return dict(min=values[0],median=statistics.median(values),mean=statistics.fmean(values),max=values[-1])


def audit(directory):
    summary = json.loads((directory/'summary.json').read_text())
    baseline = summary['runs']['baseline']
    adaptive = summary['runs']['adaptive']
    rows=[]
    for path in sorted((directory/'adaptive/samples').glob('*.sampling.txt')):
        values=dict(line.split('=',1) for line in path.read_text().splitlines() if '=' in line and not line.startswith('#'))
        levels={int(key.removeprefix('samples_at_level_')):int(value) for key,value in values.items() if key.startswith('samples_at_level_')}
        count=int(values['samples']);elapsed=float(values['elapsed_s'])
        rows.append(dict(rank=int(path.name.split('rank_')[1].split('.')[0]),samples=count,elapsed_s=elapsed,
            mean_rate_hz=float(values['mean_rate_hz']),cost_per_sample_ns=float(values['cost_per_sample_ns']),
            reported_handler_pct=float(values['estimated_overhead_pct']),deferred_unwind_s=float(values['deferred_unwind_s']),
            level0_sample_pct=100*levels.get(0,0)/count,level_counts=levels,
            snapshot_copy_upper_bytes=count*int(values['snapshot_bytes']),
            capture_failures=int(values['capture_failures']),snapshot_dropped=int(values['snapshot_dropped'])))
    if len(rows)!=summary['configuration']['processes']:
        raise ValueError('Missing rank statistics: '+str(directory))
    result=dict(job=directory.name,directory=str(directory),configuration=summary['configuration'],hosts=summary['hosts'],
        library_sha256=summary['library_sha256'],binary_sha256=summary['binary_sha256'],
        application_s=dict(baseline=baseline['application_s'],adaptive=adaptive['application_s'],
            extra=adaptive['application_s']-baseline['application_s'],overhead_pct=summary['application_overhead_pct']),
        launch_s=dict(baseline=baseline['launch_wall_s'],adaptive=adaptive['launch_wall_s'],
            extra=adaptive['launch_wall_s']-baseline['launch_wall_s'],overhead_pct=summary['launch_overhead_pct']),
        outside_application_s=dict(baseline=baseline['launch_wall_s']-baseline['application_s'],
            adaptive=adaptive['launch_wall_s']-adaptive['application_s']),
        ranks={key:distribution([row[key] for row in rows]) for key in
            ('samples','elapsed_s','mean_rate_hz','cost_per_sample_ns','reported_handler_pct','deferred_unwind_s','level0_sample_pct')},
        total_samples=sum(row['samples'] for row in rows),
        snapshot_copy_upper_bytes=sum(row['snapshot_copy_upper_bytes'] for row in rows),
        top_handler_cost=sorted(rows,key=lambda row:row['reported_handler_pct'],reverse=True)[:5],
        top_unwind_cost=sorted(rows,key=lambda row:row['deferred_unwind_s'],reverse=True)[:5],
        capture_failures=sum(row['capture_failures'] for row in rows),snapshot_dropped=sum(row['snapshot_dropped'] for row in rows),
        interpretation='Reported handler cost excludes application slowdown and MPI amplification. Deferred unwind runs after disarming; these statistics alone do not prove the cause of in-region slowdown.')
    return result


if __name__=='__main__':
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Submit analysis through Slurm')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directories',type=Path,nargs='+');parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    result=[audit(path) for path in args.directories]
    with args.output.open('x') as stream:json.dump(result,stream,indent=2);stream.write('\n')
    for row in result:
        print(json.dumps({key:value for key,value in row.items() if key not in ('top_handler_cost','top_unwind_cost')},indent=2),flush=True)
