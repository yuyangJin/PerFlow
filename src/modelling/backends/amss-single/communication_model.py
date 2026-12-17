"""AMSS v2: measured MPI progress plus joint training instruction-cost profiles.

Unit work costs retain rank/phase variation. Averaging rank costs before a
max-dependency graph discards waiting (E[max(X)] != max(E[X])). The deterministic
ensemble estimates the expectation after scheduling, not before scheduling.
"""
import argparse,copy,datetime,json,pathlib,random,statistics as st
from collect import read_run
from predict import train,split_steps,digest,save,instantiate,evaluate


def build(collection,calibration):
    collection=pathlib.Path(collection);model=train(collection)
    model['kind']='AMSS_instruction_and_MPI_dependency_model_v2'
    model['communication_calibration']=json.loads(pathlib.Path(calibration).read_text())
    model['training_inputs'].append(dict(path=str(calibration),sha256=digest(calibration)))
    parts=[]
    for steps in (12,24):
        rows=read_run(collection/f'trace_{steps}',True)['ranks']
        parts.append([split_steps(row,steps) for row in rows])
    # Prefix/tail are not repeated; calibrate unit instruction costs at their
    # exact rank/event context. Mid-step profiles remain jointly correlated.
    for rank,template in enumerate(model['templates']):
        for label,index in [('prefix',0),('tail',2)]:
            for i,e in enumerate(template[label]):
                seconds=sum(p[rank][index][i]['compute_s'] for p in parts)
                work=sum(p[rank][index][i]['instructions'] for p in parts)
                e['unit_instruction_cost_s']=seconds/work if work else model['instruction_cost_s'][str(e['site'])]
    profiles=[]
    for p in parts:
        for step in range(len(p[0][1])):
            profiles.append([[e['compute_s']/e['instructions'] if e['instructions'] else model['instruction_cost_s'][str(e['site'])]
                for e in p[rank][1][step]] for rank in range(8)])
    model.update(joint_step_unit_cost_profiles=profiles,ensemble=dict(draws=32,seed=20261214),
        mechanism='receiver MPI opportunity, serialized receive batches, finite blocking-send buffering; joint instruction-cost ensemble')
    model['limitations']=[v for v in model['limitations'] if 'Blocking sends' not in v]
    model['limitations']+=['Observed training cost profiles model variability; no guarantee outside this fixed placement/configuration',
        'Receive-copy serialization is a single-thread MPI approximation',
        'Buffer credit measured in a delayed-receiver burst; application I/O variation remains uncertain']
    return model


def predict_v2(model,steps,base_events=None):
    generator=random.Random(model['ensemble']['seed']);solutions=[];instructions=None;events=None
    if base_events is None:base_events=instantiate(model,steps)
    for draw in range(model['ensemble']['draws']):
        events=copy.deepcopy(base_events)
        selections=[generator.randrange(len(model['joint_step_unit_cost_profiles'])) for _ in range(steps-1)]
        for rank,row in enumerate(events):
            prefix=len(model['templates'][rank]['prefix']);width=len(model['templates'][rank]['step'])
            for step,selection in enumerate(selections):
                for i,rate in enumerate(model['joint_step_unit_cost_profiles'][selection][rank]):
                    row[prefix+step*width+i]['unit_instruction_cost_s']=rate
        solutions.append(evaluate(model,events,diagnostics=True))
    result=copy.deepcopy(solutions[0])
    for key in ('compute_s','communication_s','rank_end_s'):
        result[key]=[st.fmean(solution[key][rank] for solution in solutions) for rank in range(8)]
    result['region_s']=st.fmean(solution['region_s'] for solution in solutions)
    result['by_function_s']={f:[st.fmean(s['by_function_s'][f][rank] for s in solutions) for rank in range(8)] for f in result['by_function_s']}
    result.update(steps=steps,processes=8,cells=32,scope=model['scope'],
        instructions=[sum(e['instructions'] for e in row) for row in events],
        calls=[dict(__import__('collections').Counter(e['function'] for e in row if e['function']!='TAIL')) for row in events],
        bytes=[sum(e['bytes'] for e in row) for row in events],
        ensemble=dict(draws=len(solutions),seed=model['ensemble']['seed'],
            mpi_mean_range_s=[min(st.fmean(s['communication_s']) for s in solutions),max(st.fmean(s['communication_s']) for s in solutions)]),
        definition='Prospective work estimate; expected schedule over joint training unit-cost profiles. Waits are dependencies, not a time fit.')
    return result


def freeze_v2(collection,calibration,output,steps=48):
    output=pathlib.Path(output);output.mkdir(parents=True,exist_ok=True)
    if (output/'model.json').exists():raise ValueError('Refuse to overwrite a frozen model')
    model=build(collection,calibration);prediction=predict_v2(model,steps)
    save(output/'model.json',model);save(output/'prediction.json',prediction)
    files=[pathlib.Path(__file__),pathlib.Path(__file__).with_name('predict.py')]
    save(output/'freeze.json',dict(created_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        model_sha256=digest(output/'model.json'),prediction_sha256=digest(output/'prediction.json'),
        algorithm_sources=[dict(path=str(p),sha256=digest(p)) for p in files],
        target_steps=steps,training_steps=[12,24],target_observed=False))
    return prediction


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for key in ('collection','calibration','output'):p.add_argument('--'+key,required=True)
    p.add_argument('--steps',type=int,default=48);a=p.parse_args()
    result=freeze_v2(a.collection,a.calibration,a.output,a.steps)
    print(json.dumps({k:v for k,v in result.items() if k not in ('waiting_causes','calls')},indent=2))
