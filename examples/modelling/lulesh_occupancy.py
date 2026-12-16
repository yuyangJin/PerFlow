"""Calibrate phase cost below measured NUMA occupancies using training scales only."""
from collections import Counter, defaultdict
import json
from statistics import fmean
from pathlib import Path

def fit(points,power):
    # A nonnegative base cost plus an occupancy-dependent contention cost.
    from perflow.analysis.work_quantity_model import nnls
    return nnls([[1,(load/32)**power] for load,value in points],
                [value for load,value in points])

def curve(coeff,load,power):
    return coeff[0]+coeff[1]*(load/32)**power

def points(rows):
    grouped=defaultdict(list)
    for p,load,value in rows:
        grouped[load].append(value)
    return sorted((load,fmean(v)) for load,v in grouped.items())

def calibrate(directories):
    from perflow.analysis.work_templates import phase_keys
    samples=defaultdict(list)
    for directory in directories:
        directory=Path(directory)
        records=[json.loads(p.read_text()) for p in (directory/'samples').glob('*.work.json')]
        loads=Counter(r['placement']['numa'] for r in records)
        # Aggregate at scale and occupancy first so large runs do not dominate.
        groups=defaultdict(lambda:[0.,0.])
        for r in records:
            keys=phase_keys(directory,r['rank'])
            for component in r['components']:
                counter=component['compute_before']
                group=groups[keys[component['context']],loads[r['placement']['numa']]]
                group[0]+=counter['wall_s']
                group[1]+=counter['instructions']
        for (phase,load),(seconds,instructions) in groups.items():
            if instructions>0:
                samples[phase].append((len(records),load,seconds*1e9/instructions))
    result={}
    for phase,rows in samples.items():
        trials={k:[] for k in (0,1,2)}
        for p in sorted({r[0] for r in rows}):
            train=points(r for r in rows if r[0]!=p)
            if len(train)<2:continue
            # The intended use is downward extrapolation. Keep an entire
            # process scale out and score the groups below the training range.
            for scale,load,actual in rows:
                if scale!=p or load>=train[0][0] or actual<=0:continue
                trials[0].append(abs(train[0][1]/actual-1))
                for power in (1,2):
                    trials[power].append(abs(curve(fit(train,power),load,power)/actual-1))
        if not trials[0]:continue
        scores={k:fmean(v) for k,v in trials.items()}
        winner=min(scores,key=scores.get)
        if winner and scores[winner]<0.9*scores[0]:
            ps=points(rows)
            coeff=fit(ps,winner)
            if min(coeff)<=0:continue
            result[phase]=dict(power=winner,coefficients=coeff,min_load=ps[0][0],
                               validation=scores,training_points=ps)
    return result

def factor(calibration,load,rank=None):
    if calibration and 'ratio' in calibration:
        fraction=max(0.,min(1.,(calibration['high']-load)/(calibration['high']-calibration['low'])))
        ratio=calibration.get('role_ratio',{}).get('origin' if rank==0 else 'other',calibration['ratio'])
        return 1+fraction*(ratio-1)
    if not calibration or load>=calibration['min_load']:return 1.
    coeff=calibration['coefficients']
    power=calibration['power']
    return curve(coeff,load,power)/curve(coeff,calibration['min_load'],power)

def sparse_anchors(compact,sparse):
    """Pair corresponding ranks of the same 27-rank domain on two placements."""
    from perflow.analysis.work_templates import phase_keys
    def counters(directory):
        path=Path(directory)
        records={}
        layout={}
        for r in range(27):
            prefix=path/'samples'/f'perflow_comm_rank_{r}.work.json'
            row=json.loads(prefix.read_text())
            if row['rank']!=r or not row['valid'] or row['coverage']<.99:
                raise ValueError('Invalid occupancy calibration counters')
            layout[r]=row['placement']['numa']
            phases=defaultdict(lambda:[0.,0])
            keys=phase_keys(path,r)
            for c in row['components']:
                z=phases[keys[c['context']]]
                z[0]+=c['compute_before']['wall_s'];z[1]+=c['compute_before']['instructions']
            records[r]=phases
        return records,Counter(layout.values())
    dense,hi=counters(compact)
    spread,lo=counters(sparse)
    if sorted(hi.values())!=[27] or sorted(lo.values())!=[6,7,7,7]:
        raise ValueError('Unexpected NUMA placement in paired calibration')
    paired=defaultdict(lambda:[0.,0.])
    by_role=defaultdict(lambda:defaultdict(lambda:[0.,0.]))
    for r,phases in spread.items():
        for phase,(seconds,ins) in phases.items():
            ts,count=dense[r][phase]
            if ts>0 and count and ins:
                for z in (paired[phase],by_role[phase]['origin' if r==0 else 'other']):
                    z[0]+=seconds*count/ins;z[1]+=ts
    return {k:dict(ratio=a/b,role_ratio={role:c/d for role,(c,d) in by_role[k].items()},
                   low=sum(x*x for x in lo.values())/27,high=27)
            for k,(a,b) in paired.items() if a>0 and b>0}
