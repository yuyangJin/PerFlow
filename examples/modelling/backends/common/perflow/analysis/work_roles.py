"""LULESH source roles with calibrated instruction costs, never wait costs.

The origin subdomain receives the initial Sedov energy. It can execute a
different instruction mix from other ranks even at equal total instructions.
This is an explicit application role, not a per-rank timing lookup table.
"""
import math
import statistics
from .work_templates import coordinates,phase_work
from .work_mix import instruction_mix,predict_mix_cost
from .work_quantity_model import predict_cost


def application_role(rank,processes):
    side=round(processes**(1/3))
    if side**3!=processes or rank<0 or rank>=processes:
        raise ValueError('Invalid LULESH process geometry for a source role')
    return 'origin' if coordinates(rank,side)==(0,0,0) else 'bulk'


def unit_cost_at(anchors,load):
    lower=max((a for a in anchors if a['load']<=load),key=lambda a:a['load'],default=anchors[0])
    upper=min((a for a in anchors if a['load']>=load),key=lambda a:a['load'],default=anchors[-1])
    fraction=(load-lower['load'])/(upper['load']-lower['load']) if upper['load']!=lower['load'] else 0
    return lower['seconds_per_billion_instructions']+fraction*(upper['seconds_per_billion_instructions']-lower['seconds_per_billion_instructions'])


def predict_origin_cost(model,instructions,load):
    if instructions<0:raise ValueError('Negative origin instruction work')
    return instructions/1e9*unit_cost_at(model['unit_cost_anchors'],load)


def reference_cost(phase_model,row):
    if 'instruction_mix_cost' in phase_model:
        return predict_mix_cost(phase_model['instruction_mix_cost'],instruction_mix(phase_model['instructions'],row['features']),row['load'])
    instructions=phase_work(phase_model['instructions'],row['features'])
    misses=phase_work(phase_model['cache_misses'],row['features'],row['load'])
    return predict_cost(phase_model['cost'],instructions,misses,row['load'])


def calibrate_origin_cost(samples,phase_model):
    roots=[row for row in samples if application_role(row['rank'],row['p'])=='origin'
           and row['instructions']>=1e6 and row['seconds']>=.01]
    if len({row['p'] for row in roots})<2:
        return dict(selected=False,reason='Source role needs multiple application training scales')
    anchors=[];errors=[];reference_errors=[]
    for load in sorted({row['load'] for row in roots}):
        group=[row for row in roots if row['load']==load]
        if len({row['source_run'] for row in group})<3:
            return dict(selected=False,reason='Source role needs three independently collected repetitions per occupancy')
        coefficient=sum(row['seconds'] for row in group)/sum(row['instructions'] for row in group)*1e9
        anchors.append(dict(load=load,seconds_per_billion_instructions=coefficient))
        for test in group:
            train=[row for row in group if row['source_run']!=test['source_run']]
            cost=sum(row['seconds'] for row in train)/sum(row['instructions'] for row in train)*1e9
            work=phase_work(phase_model['instructions'],test['features'])
            errors.append(cost*work/1e9/test['seconds']-1)
            reference_errors.append(reference_cost(phase_model,test)/test['seconds']-1)
    score=math.sqrt(statistics.fmean(error*error for error in errors))
    reference_score=math.sqrt(statistics.fmean(error*error for error in reference_errors))
    bias=statistics.fmean(reference_errors)
    stderr=statistics.stdev(reference_errors)/math.sqrt(len(reference_errors)) if len(reference_errors)>1 else math.inf
    selected=abs(bias)>=max(.02,2*stderr) and score<.9*reference_score
    return dict(selected=selected,unit_cost_anchors=anchors,repeat_block_rmse=score,
        reference_repeat_block_rmse=reference_score,reference_bias=bias,
        minimum_systematic_bias=.02,minimum_relative_gain=.1,
        role='origin subdomain receiving initial Sedov energy',
        source='LULESH/lulesh-init.cc:180-189',
        validation='leave one collected repetition out within occupancy; role is seen in training; not unseen-role validation',
        cost_unit='seconds per billion user-space main-thread retired instructions',
        limitation='Fixed LULESH application adapter; role costs at unmeasured occupancy are interpolated or clamped')
