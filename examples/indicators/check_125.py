"""Validate the larger run and compare frozen forecasts with new measurements."""
import json,math,pathlib,sys
from check import counts,write
root,old=map(pathlib.Path,sys.argv[1:])
load=lambda p: json.loads(p.read_text())
result={'ranks':125,'status':'PASS'}
adaptive=load(root/'01_adaptive/result.json')
assert adaptive['status']=='PASS' and len(adaptive['per_rank'])==125
result['adaptive_overhead_pct']=adaptive['overhead_pct']
for kind in ('timer','comm'):
    data=load(root/('scales/P125/'+kind+'-overhead.json'))
    assert data['ranks']==125
    result[kind+'_overhead_pct']=data['overhead_pct']
new=load(root/'02_modelling/time/model.json'); previous=load(old/'02_modelling/time/model.json')
comm=load(root/'02_modelling/comm/comm_model.json'); old_comm=load(old/'02_modelling/comm/comm_model.json')
for model in (new,comm):
    assert model['procs']==[1,8,27,64,125] and model['fit_points']==4
assert {c['category'] for c in new['components']} >= {'computation','communication'}
def compare(before,after):
    forecast=next(p for p in before['predictions'] if p['procs']==125)
    measured=next(p for p in after['holdout'] if p['procs']==125)
    assert measured['actual']>0 and math.isfinite(measured['value'])
    return dict(actual=measured['actual'],frozen_prediction=forecast['value'],
                frozen_error_pct=100*(forecast['value']/measured['actual']-1),
                updated_prediction=measured['value'],updated_error_pct=measured['error_pct'])
result['time_models']={item['name']:compare(before,item) for before,item in zip(previous['aggregates'],new['aggregates'])}
result['comm_models']={metric:compare(old_comm['total'][metric],comm['total'][metric]) for metric in ('calls','bytes')}
scale=load(root/'03_bottlenecks/scalability/scalability.json')
assert [s['procs'] for s in scale['scales']]==[1,8,27,64,125]
assert all(s['time_source']=='wall' and math.isfinite(s['efficiency']) for s in scale['scales'])
result['scalability']=scale['summary']
log=(root/'03_bottlenecks/balance.log').read_text()
assert 'Loaded 125 / 125 ranks' in log and 'Built tree from 125 rank(s)' in log
dataflow=load(root/'04_dataflow/result.json')
assert dataflow['status']=='PASS' and dataflow['balance']['process_count']==125
assert len(dataflow['nodes'])==4 and dataflow['edges']==4
assert dataflow['expected_samples']==sum(counts(root/'scales/P125/timer',125))
result['dataflow_samples']=dataflow['expected_samples']
write(root/'result-125.json',result)
