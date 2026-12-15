"""Standalone AMSS fixed-grid, fixed-8-rank step-count predictor.

Estimate instruction work and exact repeated MPI topology first, then apply
training instruction costs and independent MPI service calibration. Waiting
comes from message/collective predecessors; no wait-time curve is fitted.
"""
import argparse
import collections
import copy
import datetime
import hashlib
import json
import pathlib
import statistics

from collect import read_run
from perflow.analysis.dependency_model import DependencyGraph


def digest(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def save(path, value):
    pathlib.Path(path).write_text(json.dumps(value, indent=2, sort_keys=True) + '\n')


def signature(e):
    return (e['function'], e['bytes'], e['site'], e['peer'], e['tag'], e['root'], len(e['completed']))


def split_steps(row, steps):
    events = row['events']
    marks = [i for i,e in enumerate(events) if e['function']=='Bcast']
    if len(marks)!=steps:
        raise ValueError('Expected exactly one abort-flag Bcast per step; unsupported AMSS case')
    blocks = [events[a+1:b+1] for a,b in zip(marks,marks[1:])]
    return events[:marks[0]+1], blocks, events[marks[-1]+1:]


def median_template(blocks):
    first = blocks[0]
    if any([signature(e) for e in block]!=[signature(e) for e in first] for block in blocks):
        raise ValueError('AMSS event pattern changes across steps/runs; refuse extrapolation')
    result = copy.deepcopy(first)
    for i,event in enumerate(result):
        event['instructions']=statistics.median(b[i]['instructions'] for b in blocks)
        # Measured target durations are never prediction inputs.
        event.pop('compute_s', None); event.pop('wall_s', None)
    return result


def train(collection):
    collection = pathlib.Path(collection)
    runs = [read_run(collection/f'trace_{steps}',True) for steps in (12,24)]
    totals = collections.defaultdict(lambda:[0.0,0])
    apis = collections.defaultdict(list)
    for run in runs:
        for row in run['ranks']:
            for event in row['events']:
                key=str(event['site'])
                totals[key][0]+=event['compute_s'];totals[key][1]+=event['instructions']
                if event['function'] in ('Isend','Irecv'):
                    apis[event['function']].append(event['wall_s'])
    rates = {key:seconds/instructions for key,(seconds,instructions) in totals.items() if instructions>0}
    templates=[]
    for rank in range(8):
        parts=[split_steps(run['ranks'][rank],run['metadata']['steps']) for run in runs]
        templates.append(dict(prefix=median_template([p[0] for p in parts]),
                              step=median_template([b for p in parts for b in p[1]]),
                              tail=median_template([p[2] for p in parts])))
    primitive={key:sorted(values)[len(values)//10] for key,values in apis.items()}
    costs=json.loads((collection/'mpi-costs.json').read_text())
    return dict(kind='AMSS_instruction_and_MPI_dependency_model_v1',
        scope='init_return_to_finalize_entry', processes=8,cells=32,levels=1,
        prediction_axis='steps only; fixed grid, process count, MPI stack and placement',
        training_steps=[12,24], instruction_cost_s=rates, local_api_s=primitive,
        mpi_costs=costs, templates=templates,
        training_inputs=[dict(path=str(p),sha256=digest(p)) for p in sorted(collection.glob('trace_*/measurement/rank_*.json'))]
            +[dict(path=str(collection/'mpi-costs.json'),sha256=digest(collection/'mpi-costs.json'))],
        limitations=['Instruction counts are a work proxy, not FLOP counts',
                    'Outside-MPI time includes packing, I/O, allocation and OS effects',
                    'No cross-node, rank-count, AMR or physics-configuration extrapolation',
                    'MPI service uses a same-NUMA ping-pong/collective microbenchmark',
                    'Blocking sends conservatively use rendezvous completion'])


def instantiate(model,steps):
    if steps<2:raise ValueError('At least two evolution steps are required')
    result=[]
    for template in model['templates']:
        events=[];identity=0
        for block in [template['prefix']]+[template['step']]*(steps-1)+[template['tail']]:
            active={}
            for original in block:
                event=copy.deepcopy(original)
                if event['request']:
                    identity+=1;active[event['request']]=identity;event['request']=identity
                completed=[]
                for old in event['completed']:
                    if old not in active:raise ValueError('Request crosses a step boundary')
                    completed.append(active.pop(old))
                event['completed']=completed;event['event']=len(events);events.append(event)
            if active:raise ValueError('Outstanding request in repeated block')
        result.append(events)
    return result


def service(model,event):
    operation=event['function'];n=event['bytes']
    rows=[r for r in model['mpi_costs']['collectives'] if r['function']==operation]
    if not rows:raise ValueError('No collective cost calibration: '+operation)
    # These small collective payloads use the nearest measured size.
    return min(rows,key=lambda r:abs(r['bytes']-n))['service_s']


def evaluate(model,events_by_rank,observed_work=False,diagnostics=False):
    graph=DependencyGraph();sends=collections.defaultdict(list);receives=collections.defaultdict(list)
    requests={};waits=[];collectives=collections.defaultdict(list);calls=[];work_nodes=[];ends=[]
    calibrated={r['bytes']:r for r in model.get('communication_calibration',{}).get('sizes',[])}
    progress_gates={};receiver_batches=collections.defaultdict(list);request_wait={}
    for rank,events in enumerate(events_by_rank):
        previous=None;collective_index=0;rank_work=[]
        for e in events:
            f=e['function']
            if f not in {'Isend','Irecv','Send','Recv','Waitall','Allreduce','Bcast','TAIL'}:
                raise ValueError('Unsupported AMSS MPI operation: '+f)
            seconds=e['compute_s'] if observed_work else e['instructions']*e.get('unit_instruction_cost_s',model['instruction_cost_s'][str(e['site'])])
            work=graph.node('compute',seconds,[] if previous is None else [previous],rank)
            graph.nodes[work].update(site=e['site'],event=e['event']);rank_work.append(work)
            if f=='TAIL':previous=work;continue
            local=model['local_api_s'].get(f,0)
            if calibrated and f in ('Isend','Irecv','Send'):
                cost=calibrated[e['bytes']]
                local=cost['rank_costs'][rank]['isend_s' if f=='Isend' else 'irecv_s'] if f!='Send' else cost['blocking_send_delayed_receive_s']
            api=graph.node(f,local,[work],rank);calls.append((rank,e,work,api))
            if f in ('Isend','Irecv','Send','Recv'):
                peer=e['peer']
                if not 0<=peer<8 or e['tag']<0:raise ValueError('Unsupported message endpoint/tag')
                key=(rank,peer,e['tag']) if f in ('Isend','Send') else (peer,rank,e['tag'])
                (sends if f in ('Isend','Send') else receives)[key].append((rank,e,work,api))
                if f in ('Isend','Irecv'):
                    if not e['request'] or (rank,e['request']) in requests:raise ValueError('Invalid request identity')
                    requests[(rank,e['request'])]=graph.node('request_completion')
            elif f=='Waitall':
                waits.append((rank,e,api))
                for identity in e['completed']:request_wait[(rank,identity)]=api
            else:
                collectives[collective_index].append((rank,e,work,api));collective_index+=1
            previous=api
        work_nodes.append(rank_work);ends.append(previous)
    if sends.keys()!=receives.keys():raise ValueError('Unmatched MPI message stream')
    messages=0
    costs={r['bytes']:r['one_way_s'] for r in model['mpi_costs']['costs']}
    for key,outgoing in sends.items():
        incoming=receives[key]
        if len(outgoing)!=len(incoming):raise ValueError('Unmatched MPI message count')
        for number,((sr,se,sw,sa),(rr,re,rw,ra)) in enumerate(zip(outgoing,incoming)):
            if se['bytes']!=re['bytes']:raise ValueError('MPI message payload mismatch')
            if se['bytes'] not in costs:raise ValueError('Uncalibrated MPI payload')
            if calibrated:
                calibration=calibrated[se['bytes']]
                needs_progress=calibration['nonblocking_send_delayed_wait_s']>=model['communication_calibration']['delay_s']/2
                if se['function']=='Send':
                    credits=[v for v in calibration['blocking_send_credits'][1:] if v<calibration['burst_messages']]
                    credit=min(credits) if credits else calibration['burst_messages']
                    if number>=credit:
                        graph.nodes[sa]['deps'].add(incoming[number-credit][3])
                    transfer=graph.node('buffered_message_arrival',0,[sa,rw])
                else:
                    transfer=graph.node('message_transfer',calibration['rank_costs'][rr]['waitall_s']/model['communication_calibration']['batch_peers'],[sa,ra])
                    if needs_progress:
                        progress_gates[transfer]=rr
                        receiver_batches[(rr,request_wait[(rr,re['request'])])].append((re['event'],transfer))
            else:
                transfer=graph.node('message_transfer',max(0,costs[se['bytes']]-model['local_api_s'].get('Isend',0)-model['local_api_s'].get('Irecv',0)),
                    [sa if se['function']=='Isend' else sw,ra if re['function']=='Irecv' else rw])
            for rank,e,api,is_send in ((sr,se,sa,True),(rr,re,ra,False)):
                if e['function'] in ('Send','Recv'):
                    if not calibrated or e['function']=='Recv':graph.nodes[api]['deps'].add(transfer)
                else:
                    eager=is_send and (not needs_progress if calibrated else e['bytes']<=8192)
                    graph.nodes[requests[(rank,e['request'])]]['deps'].add(api if eager else transfer)
            messages+=1
    completed=set()
    for rank,e,api in waits:
        for identity in e['completed']:
            key=(rank,identity)
            if key not in requests or key in completed:raise ValueError('Invalid request completion')
            graph.nodes[api]['deps'].add(requests[key]);completed.add(key)
    if completed!=requests.keys():raise ValueError('Outstanding MPI request')
    for batch in receiver_batches.values():
        ordered=sorted(batch)
        for (_,before),(_,after) in zip(ordered,ordered[1:]):graph.nodes[after]['deps'].add(before)
    for group in collectives.values():
        if len(group)!=8 or len({(e['function'],e['bytes'],e['root']) for _,e,_,_ in group})!=1:
            raise ValueError('Collective order/type/payload/root mismatch')
        event=group[0][1]
        deps=[work for rank,_,work,_ in group if event['function']!='Bcast' or rank==event['root']]
        broadcast=bool(calibrated) and event['function']=='Bcast'
        gate=graph.node(event['function']+'_service',0 if broadcast else service(model,event),deps)
        for _,_,_,api in group:
            graph.nodes[api]['deps'].add(gate)
            if broadcast:graph.nodes[api]['cost']+=service(model,event)
    adapted=[(rank,work,api,dict(function='MPI_'+e['function'],completed_requests=e['completed'])) for rank,e,work,api in calls]
    solution=graph.evaluate_mpi_progress(adapted,progress_gates) if progress_gates else graph.evaluate()
    compute=[sum(graph.nodes[n]['cost'] for n in group) for group in work_nodes]
    communication=[0.0]*8;causes=[];by_function=collections.defaultdict(lambda:[0.0]*8)
    for rank,e,work,api in calls:
        duration=solution['finish'][api]-solution['finish'][work];communication[rank]+=duration
        by_function[e['function']][rank]+=duration
        delay=solution['start'][api]-solution['finish'][work]
        if delay>0:
            cursor=api
            while graph.nodes[cursor]['deps']:
                cursor=max(graph.nodes[cursor]['deps'],key=lambda n:solution['finish'][n])
                if graph.nodes[cursor]['kind']=='compute' and graph.nodes[cursor]['cost']>1e-5:break
            cause=graph.nodes[cursor]
            causes.append(dict(rank=rank,function=e['function'],event=e['event'],site=e['site'],wait_s=delay,
                               origin_rank=cause['rank'],origin_kind=cause['kind'],origin_site=cause.get('site')))
    result=dict(compute_s=compute,communication_s=communication,region_s=solution['program_s'],
        rank_end_s=[solution['finish'][n] for n in ends],messages=messages,collectives=len(collectives),
        graph_nodes=len(graph.nodes),waiting_causes=sorted(causes,key=lambda r:r['wait_s'],reverse=True)[:30])
    if diagnostics:result['by_function_s']=dict(by_function)
    return result


def prediction_from_events(model,steps,events):
    if model.get('kind')=='AMSS_instruction_and_MPI_dependency_model_v2':
        from communication_model import predict_v2
        return predict_v2(model,steps,events)
    result=evaluate(model,events)
    result.update(steps=steps,processes=8,cells=32,scope=model['scope'],
        instructions=[sum(e['instructions'] for e in row) for row in events],
        calls=[dict(collections.Counter(e['function'] for e in row if e['function']!='TAIL')) for row in events],
        bytes=[sum(e['bytes'] for e in row) for row in events],
        definition='rank-local outside-MPI and inclusive MPI times; end-to-end application region excludes MPI initialization/finalization')
    return result


def predict(model,steps):
    return prediction_from_events(model,steps,instantiate(model,steps))


def freeze(collection,output,steps):
    output=pathlib.Path(output);output.mkdir(parents=True,exist_ok=True)
    if (output/'model.json').exists():raise ValueError('Refuse to overwrite frozen model')
    model=train(collection);prediction=predict(model,steps)
    save(output/'model.json',model);save(output/'prediction.json',prediction)
    save(output/'freeze.json',dict(created_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        model_sha256=digest(output/'model.json'),prediction_sha256=digest(output/'prediction.json'),
        target_steps=steps,training_steps=[12,24],target_observed=False))
    return prediction


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--collection',required=True);p.add_argument('--output',required=True)
    p.add_argument('--steps',type=int,default=36);a=p.parse_args()
    print(json.dumps(freeze(a.collection,a.output,a.steps),indent=2))
