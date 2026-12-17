"""Measured positive/negative controls for balance, scaling and request waits."""
import collections
import pathlib
import statistics
from .profile import load_profile,balance
from .acceptance import elapsed


def merge_profiles(profiles):
    ranks=profiles[0]['ranks']; rows=[]
    if any(p['ranks']!=ranks for p in profiles): raise ValueError('Control profiles have different rank counts')
    for rank in range(ranks):
        exclusive=collections.Counter(); inclusive=collections.Counter(); locations={}; total=0
        for profile in profiles:
            row=profile['rows'][rank];exclusive.update(row['exclusive']);inclusive.update(row['inclusive'])
            locations.update(row['locations']);total+=row['weighted_samples']
        rows.append(dict(rank=rank,weighted_samples=total,exclusive=dict(exclusive),inclusive=dict(inclusive),locations=locations))
    return dict(kind='merged_sample_profiles',ranks=ranks,rows=rows,directory=profiles[0]['directory'],
        executable=profiles[0]['executable'],total_weighted_samples=sum(r['weighted_samples'] for r in rows),
        provenance=[item for profile in profiles for item in profile['provenance']])


def load_control_runs(root,case,repetitions=3):
    root=pathlib.Path(root); runs=[]; executable=str(root/'phase_workload')
    for directory in (root/case).glob('P*'):
        p=int(directory.name[1:]);profiles=[];measurements=[]
        for rep in range(1,repetitions+1):
            path=directory/('rep%d'%rep); baseline=elapsed(path/'baseline.log');sampled=elapsed(path/'profile.log')
            profiles.append(load_profile(path/'samples',executable))
            if profiles[-1]['ranks']!=p: raise ValueError('Control process count mismatch')
            measurements.append(dict(repetition=rep,baseline_s=baseline,sampled_s=sampled,overhead_pct=100*(sampled/baseline-1)))
        runs.append(dict(processes=p,baseline_s=statistics.median(m['baseline_s'] for m in measurements),
            sampled_s=statistics.median(m['sampled_s'] for m in measurements),measurements=measurements,
            profile=merge_profiles(profiles)))
    if not runs: raise ValueError('No measured control runs: '+case)
    return sorted(runs,key=lambda r:r['processes'])


def analyze_balance(runs,threshold_pct=10):
    if len(runs)!=1: raise ValueError('Balance control needs one process count')
    result=balance(runs[0]['profile'],threshold_pct)
    result['paired_measurements']=runs[0]['measurements'];return result


def analyze_scalability(runs,efficiency_threshold=0.9):
    if len(runs)<2: raise ValueError('Scaling control needs multiple process counts')
    base=runs[0];points=[];issues=[]
    base_counts=collections.Counter()
    for row in base['profile']['rows']:base_counts.update(row['exclusive'])
    base_components={f:base['sampled_s']*n/base['profile']['total_weighted_samples'] for f,n in base_counts.items()}
    for run in runs:
        efficiency=base['baseline_s']/run['baseline_s'];counts=collections.Counter();locations={}
        for row in run['profile']['rows']:counts.update(row['exclusive']);locations.update(row['locations'])
        component_deltas=[]
        for function in counts.keys()|base_counts.keys():
            estimate=run['sampled_s']*counts[function]/run['profile']['total_weighted_samples']
            component_deltas.append(dict(function=function,location=locations.get(function),sampled_estimate_s=estimate,
                increase_s=estimate-base_components.get(function,0)))
        component_deltas.sort(key=lambda c:c['increase_s'],reverse=True)
        point=dict(processes=run['processes'],baseline_s=run['baseline_s'],efficiency=efficiency,
                   extra_wall_s=run['baseline_s']-base['baseline_s'],components=component_deltas,
                   paired_measurements=run['measurements'])
        points.append(point)
        if run is not base and efficiency<efficiency_threshold:
            issues.append(dict(scale_interval=[points[-2]['processes'],run['processes']],efficiency=efficiency,
                extra_wall_s=point['extra_wall_s'],components=component_deltas,
                explanation='Baseline scaling loss, with sampled component increases as location evidence'))
    return dict(kind='controlled_weak_scalability',exists=bool(issues),efficiency_threshold=efficiency_threshold,
                points=points,issues=issues,
                references=dict(efficiency='median unmodified baseline regions',components='fixed-rate sampled time estimates; not exact baseline decomposition'))
