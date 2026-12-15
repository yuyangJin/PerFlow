"""Calibrate instruction costs for distinct work sources, without fitting waits.

The application quantity adapter separates bulk and material-repeated work.
Their estimated instruction counts are inputs; costs are seconds per billion
instructions at measured NUMA occupancy. This is an opt-in LULESH adapter.
"""
import math
import statistics
from .work_quantity_model import nnls


def instruction_mix(quantity_model,features):
    coefficients=quantity_model['coefficients'];unit=quantity_model['unit']
    if len(coefficients)!=len(features):raise ValueError('Instruction quantity descriptor width mismatch')
    contributions=[max(0.0,unit*x*c) for x,c in zip(features,coefficients)]
    return [sum(value for i,value in enumerate(contributions) if i!=1),contributions[1]]


def fit_mix_cost(rows):
    if not rows:raise ValueError('Empty work-mixture calibration')
    return nnls([[v/1e9 for v in row['instruction_mix']] for row in rows],[row['seconds'] for row in rows])


def mix_cost(coefficients,work):
    if len(coefficients)!=2 or len(work)!=2 or min(coefficients+list(work))<0:
        raise ValueError('Invalid work-mixture costs or quantities')
    return sum(c*v/1e9 for c,v in zip(coefficients,work))


def predict_mix_cost(model,work,load):
    anchors=model['unit_cost_anchors']
    lower=max((a for a in anchors if a['load']<=load),key=lambda a:a['load'],default=anchors[0])
    upper=min((a for a in anchors if a['load']>=load),key=lambda a:a['load'],default=anchors[-1])
    fraction=(load-lower['load'])/(upper['load']-lower['load']) if upper['load']!=lower['load'] else 0
    coefficients=[a+(b-a)*fraction for a,b in zip(lower['coefficients'],upper['coefficients'])]
    return mix_cost(coefficients,work)


def calibrate_phase_mix(samples,quantity_model):
    """Select a work-mixture cost only with material work and rank-block gain.

    Every repetition of a rank belongs to the same validation fold. Quantity
    parameters are already fixed independently of these cost calibration folds.
    No MPI durations or held-out process counts enter the decision.
    """
    rows=[dict(row,instruction_mix=instruction_mix(quantity_model,row['features'])) for row in samples]
    totals=[sum(row['instruction_mix'][i] for row in rows) for i in range(2)]
    if min(totals)<.01*sum(totals):
        return dict(selected=False,reason='No substantial mixture of instruction work sources')
    errors=[];reference_errors=[];anchors=[]
    for load in sorted({row['load'] for row in rows}):
        group=[row for row in rows if row['load']==load]
        anchors.append(dict(load=load,coefficients=fit_mix_cost(group)))
        for fold in range(4):
            train=[row for row in group if row['rank']%4!=fold];test=[row for row in group if row['rank']%4==fold]
            if not train or not test:continue
            costs=fit_mix_cost(train)
            reference=nnls([[row['instructions']/1e9,row['cache_misses']/1e8] for row in train],[row['seconds'] for row in train])
            for row in test:
                if row['seconds']<=1e-9:continue
                # The reference is calibrated on measured counters, then used
                # with estimated quantities, as in the existing prediction.
                estimated_instructions=sum(row['instruction_mix'])
                cache=row.get('estimated_cache_misses',row['cache_misses'])
                errors.append(mix_cost(costs,row['instruction_mix'])/row['seconds']-1)
                reference_errors.append((reference[0]*estimated_instructions/1e9+reference[1]*cache/1e8)/row['seconds']-1)
    if not errors:return dict(selected=False,reason='Insufficient distinct ranks for validation')
    score=math.sqrt(statistics.fmean(error*error for error in errors))
    reference_score=math.sqrt(statistics.fmean(error*error for error in reference_errors))
    return dict(selected=score<.9*reference_score,unit_cost_anchors=anchors,
        rank_block_rmse=score,reference_rank_block_rmse=reference_score,minimum_relative_gain=.1,
        validation='rank modulo 4, every repetition held out together; cost validation with fixed work-quantity adapter',
        basis=['non-material estimated instructions','material-repeated estimated instructions'],
        cost_unit='seconds per billion estimated instructions')
