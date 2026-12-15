"""Work-first four-node iteration predictor with explicit MPI dependencies.

Calibration knows the target decomposition but only shorter iterations.
The held-out full-run times, waiting durations and instruction counts are
never inputs. This is not unseen-process-count extrapolation.
"""
import argparse,collections,copy,datetime,gzip,hashlib,json,math,os,pathlib,pickle,random,statistics as st
from perflow.analysis.dependency_model import DependencyGraph
from collect import save,read
from time_collect import CASES

def digest(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
def signature(e):return tuple(e[k] for k in ('function','bytes','site','peer','tag','root'))+(len(e['completed']),)

def split(row,app,steps):
    events=row['events'];marker='Allreduce' if app=='lulesh' else 'Bcast'
    marks=[i for i,e in enumerate(events) if e['function']==marker]
    expected=steps-1 if app=='lulesh' else steps
    if len(marks)!=expected:raise ValueError(f'{app} unexpected iteration markers {len(marks)} != {expected}')
    if app=='lulesh':
        prefix=events[:marks[0]];blocks=[events[a:b] for a,b in zip(marks,marks[1:])]+[events[marks[-1]:-1]];tail=events[-1:]
    else:
        prefix=events[:marks[0]+1];blocks=[events[a+1:b+1] for a,b in zip(marks,marks[1:])];tail=events[marks[-1]+1:]
    for block in [prefix]+blocks+[tail]:
        issued=[e['request'] for e in block if e['request']];done=[r for e in block for r in e['completed']]
        if sorted(issued)!=sorted(done) or len(set(issued))!=len(issued):raise ValueError('Request crosses iteration boundary or has duplicate identity')
    return prefix,blocks,tail

def train(collection,app):
    collection=pathlib.Path(collection);case=CASES[app];p=case['processes'];manifest=[];prefix=[];tail=[];bank=[];placement=None;apis=collections.defaultdict(list);audit=[];transport=None
    for steps in case['train']:
        for rep in (1,2,3):
            directory=collection/app/f'I{steps}'/f'rep{rep}'/'trace';metadata=read(directory/'run.json')
            if transport is not None and metadata.get('transport','default')!=transport:raise ValueError('Mixed MPI transports')
            transport=metadata.get('transport','default')
            if abs(metadata['overhead_pct'])>5:raise ValueError(f'{app} I{steps} rep{rep}: trace pair exceeds 5%: {metadata["overhead_pct"]}')
            byrank=[];instructions=[];compute=[];mpi=[];region=[];layout=[]
            for rank in range(p):
                path=directory/'measurement'/f'rank_{rank}.json';row=read(path);manifest.append(dict(path=str(path),sha256=digest(path)))
                if not row['valid'] or not row['counter_valid'] or row['affinity_count']!=1:raise ValueError('Invalid training rank')
                layout.append((row['host'],row['cpu']))
                parts=split(row,app,steps);byrank.append(parts)
                instructions.append(sum(e['instructions'] for e in row['events']));compute.append(row['compute_s']);mpi.append(row['mpi_s']);region.append(row['region_s'])
                for e in row['events']:
                    if e['function'] in ('Isend','Irecv'):apis[(e['function'],e['bytes'])].append(e['wall_s'])
            if placement is not None and layout!=placement:raise ValueError('Training placement changed')
            placement=layout;prefix.append([v[0] for v in byrank]);tail.append([v[2] for v in byrank])
            for index in range(len(byrank[0][1])):bank.append([v[1][index] for v in byrank])
            audit.append(dict(steps=steps,repetition=rep,instructions_mean=st.fmean(instructions),compute_mean_s=st.fmean(compute),mpi_mean_s=st.fmean(mpi),program_s=max(region),overhead_pct=metadata['overhead_pct']))
            print('WORK_TRAIN',app,steps,rep,len(bank),flush=True)
    def template(profiles,label):
        result=copy.deepcopy(profiles[0])
        for rank,row in enumerate(result):
            expected=[signature(e) for e in row]
            if any([signature(e) for e in sample[rank]]!=expected for sample in profiles):raise ValueError(f'{app} {label} event topology changed at rank {rank}')
            for i,e in enumerate(row):
                e['instructions']=st.median(s[rank][i]['instructions'] for s in profiles)
                for key in ('compute_s','wall_s'):e.pop(key,None)
        return result
    templates={k:template(profiles,k) for k,profiles in [('prefix',prefix),('step',bank),('tail',tail)]}
    # Retain joint rank/phase costs; instruction quantities remain separate.
    def rates(profiles):
        return [[[e['compute_s']/e['instructions'] if e['instructions'] else 0.0 for e in row] for row in profile] for profile in profiles]
    calibration=collection/app/'calibration.json';manifest.append(dict(path=str(calibration),sha256=digest(calibration)))
    incast=None
    if app=='amss' and os.environ.get('TIME_INCAST_FILE'):
        path=pathlib.Path(os.environ['TIME_INCAST_FILE']);incast=read(path)
        if incast['transport']!=transport or incast['processes']!=p:raise ValueError('Incast calibration placement/transport mismatch')
        manifest.append(dict(path=str(path),sha256=digest(path)))
    return dict(schema=1,application=app,case=case,placement=placement,templates=templates,transport=transport,
        unit_cost_profiles={k:rates(v) for k,v in [('prefix',prefix),('step',bank),('tail',tail)]},
        local_api=[dict(function=f,bytes=n,seconds=sorted(v)[len(v)//10]) for (f,n),v in sorted(apis.items())],
        calibration=read(calibration),incast=incast,inputs=manifest,training_audit=audit,
        scope='Four fixed nodes and target rank geometry; iterations only; source-specific verified MPI phase pattern',
        waiting_times_fitted=False,target_data_used=False)

def interpolate(rows,n,value):
    rows=sorted(rows,key=lambda r:r['bytes']);lo=max((r for r in rows if r['bytes']<=n),key=lambda r:r['bytes'],default=rows[0]);hi=min((r for r in rows if r['bytes']>=n),key=lambda r:r['bytes'],default=rows[-1])
    if lo['bytes']==hi['bytes']:
        if n>hi['bytes']:raise ValueError('Payload exceeds independent service calibration')
        return lo[value]
    return lo[value]+(hi[value]-lo[value])*(n-lo['bytes'])/(hi['bytes']-lo['bytes'])

def evaluate_block(model,label,profile,starts):
    ranks=len(starts);graph=DependencyGraph();send=collections.defaultdict(list);recv=collections.defaultdict(list);requests={};waits=[];collectives=collections.defaultdict(list);calls=[];workgroups=[];ends=[];request_wait={};gates={}
    api_cost={(r['function'],r['bytes']):r['seconds'] for r in model['local_api']}
    incast={(r['peer'],r['field']):r for r in (model.get('incast') or {}).get('messages',[])}
    for rank,row in enumerate(model['templates'][label]):
        previous=graph.node('previous_step',starts[rank],rank=rank);worknodes=[];ci=0
        for index,e in enumerate(row):
            if e['function']=='Send':
                # AMSS root collection has 24 fields. The source geometry
                # calibration is keyed by field order at each sender, not by
                # the (rank, peer, tag) message stream key.
                e['_send_field']=sum(x['function']=='Send' for x in row[:index])
            f=e['function'];seconds=e['instructions']*model['unit_cost_profiles'][label][profile][rank][index]
            work=graph.node('compute',seconds,[previous],rank);worknodes.append(work)
            if f=='TAIL':previous=work;continue
            if f not in {'Isend','Irecv','Send','Recv','Wait','Waitall','Allreduce','Bcast','Reduce','Barrier'}:raise ValueError('Unsupported operation '+f)
            cost=api_cost.get((f,e['bytes']),0.0)
            api=graph.node(f,cost,[work],rank);calls.append((rank,work,api,e))
            if f in ('Isend','Irecv','Send','Recv'):
                peer=e['peer']
                if not 0<=peer<ranks or e['tag']<0:raise ValueError('Unsupported endpoint or wildcard')
                key=(rank,peer,e['tag']) if f in ('Isend','Send') else (peer,rank,e['tag'])
                (send if f in ('Isend','Send') else recv)[key].append((rank,e,work,api))
                if f in ('Isend','Irecv'):
                    if (rank,e['request']) in requests:raise ValueError('Repeated logical request')
                    requests[rank,e['request']]=graph.node('request_completion')
            elif f in ('Wait','Waitall'):
                waits.append((rank,e,api))
                for identity in e['completed']:request_wait[rank,identity]=api
            else:collectives[ci].append((rank,e,work,api));ci+=1
            previous=api
        ends.append(previous);workgroups.append(worknodes)
    if send.keys()!=recv.keys():raise ValueError('Unmatched streams')
    batches=collections.defaultdict(list);messages=0
    for key,outgoing in send.items():
        incoming=recv[key]
        if len(outgoing)!=len(incoming):raise ValueError('Unmatched message count')
        for ordinal,((sr,se,sw,sa),(rr,re,rw,ra)) in enumerate(zip(outgoing,incoming)):
            if se['bytes']!=re['bytes']:raise ValueError('Message byte mismatch')
            sh,sc=model['placement'][sr];rh,rc=model['placement'][rr]
            distance=1 if sh!=rh else 4 if sc//32==rc//32 else 128
            rows=[r for r in model['calibration']['pairs'] if r['rank_distance']==distance]
            one_way=interpolate(rows,se['bytes'],'one_way_s')
            posting=api_cost.get(('Isend',se['bytes']),0)+api_cost.get(('Irecv',se['bytes']),0)
            cost=max(0,one_way-posting)
            if se['function']=='Send' and rr==0 and incast:
                unit=incast[sr,se.get('_send_field',ordinal)]
                if unit['bytes']!=se['bytes']:raise ValueError('Source geometry/trace dump bytes mismatch')
                cost=unit['service_s']
            transfer=graph.node('message_transfer',cost,[sa if se['function']=='Isend' else sw,ra if re['function']=='Irecv' else rw])
            if re['function']=='Irecv' and se['bytes']>8192:
                gates[transfer]=rr;batches[rr,request_wait[rr,re['request']]].append((re['event'],transfer))
            for r,e,api,is_send in ((sr,se,sa,True),(rr,re,ra,False)):
                if e['function'] in ('Send','Recv'):graph.nodes[api]['deps'].add(transfer)
                else:graph.nodes[requests[r,e['request']]]['deps'].add(api if is_send and se['bytes']<=8192 else transfer)
            messages+=1
    for batch in batches.values():
        ordered=sorted(batch)
        for (_,before),(_,after) in zip(ordered,ordered[1:]):graph.nodes[after]['deps'].add(before)
    completed=set()
    for rank,e,api in waits:
        for identity in e['completed']:
            key=(rank,identity)
            if key not in requests or key in completed:raise ValueError('Unmatched request completion')
            graph.nodes[api]['deps'].add(requests[key]);completed.add(key)
    if completed!=requests.keys():raise ValueError('Uncompleted request')
    for group in collectives.values():
        if len(group)!=ranks or len({(e['function'],e['bytes'],e['root']) for _,e,_,_ in group})!=1:raise ValueError('Collective mismatch')
        e=group[0][1];rows=[r for r in model['calibration']['collectives'] if r['function']==e['function']]
        cost=interpolate(rows,e['bytes'],'service_s')
        deps=[w for rank,_,w,_ in group if e['function']!='Bcast' or rank==e['root']]
        service=graph.node('collective_service',0 if e['function']=='Bcast' else cost,deps)
        for _,_,_,api in group:
            graph.nodes[api]['deps'].add(service)
            if e['function']=='Bcast':graph.nodes[api]['cost']+=cost
    adapted=[(r,w,a,dict(function='MPI_'+e['function'],completed_requests=e['completed'])) for r,w,a,e in calls]
    solution=graph.evaluate_mpi_progress(adapted,gates)
    compute=[sum(graph.nodes[n]['cost'] for n in ns) for ns in workgroups];mpi=[0.]*ranks
    for rank,w,a,e in calls:mpi[rank]+=solution['finish'][a]-solution['finish'][w]
    return dict(compute=compute,mpi=mpi,ends=[solution['finish'][n] for n in ends],messages=messages,nodes=len(graph.nodes))

def predict(model,steps,draws=3):
    p=model['case']['processes'];solutions=[]
    for draw in range(draws):
        generator=random.Random(20261215+draw);ends=[0.]*p;compute=[0.]*p;mpi=[0.]*p;totals=collections.Counter()
        for index,label in enumerate(['prefix']+['step']*(steps-1)+['tail']):
            bank=model['unit_cost_profiles'][label];profile=generator.randrange(len(bank));result=evaluate_block(model,label,profile,ends)
            ends=result['ends'];compute=[a+b for a,b in zip(compute,result['compute'])];mpi=[a+b for a,b in zip(mpi,result['mpi'])]
            totals.update({k:result[k] for k in ('nodes','messages')})
            if index%25==0:print('WORK_PREDICT',model['application'],draw,index,flush=True)
        solutions.append(dict(compute=st.fmean(compute),mpi=st.fmean(mpi),program=max(ends),rank_compute=compute,rank_mpi=mpi,rank_ends=ends,graph=dict(totals)))
    instructions=[sum(e['instructions'] for label,mult in [('prefix',1),('step',steps-1),('tail',1)] for e in model['templates'][label][rank] for _ in range(mult)) for rank in range(p)]
    return dict(application=model['application'],processes=p,steps=steps,metrics={k:st.fmean(s[k] for s in solutions) for k in ('compute','mpi','program')},
        instructions_mean=st.fmean(instructions),draws=solutions,axis=model['scope'],waiting_times_fitted=False,transport=model.get('transport','default'))

def freeze(collection,output,apps=None,work_only=False):
    output=pathlib.Path(output);output.mkdir(parents=True,exist_ok=False);manifest=[]
    for app in (apps or list(CASES)):
        case=CASES[app]
        model=train(collection,app)
        path=output/(app+'-model.pkl.gz')
        with gzip.open(path,'wb') as stream:pickle.dump(model,stream,protocol=4)
        if work_only:
            save(output/(app+'-training-audit.json'),model['training_audit'])
            manifest.append(dict(application=app,model=str(path),model_sha256=digest(path),inputs=model['inputs'],
                algorithm=str(pathlib.Path(__file__).resolve()),algorithm_sha256=digest(__file__)))
            continue
        short=predict(model,case['train'][0],draws=1)
        observed={k:st.fmean(r[field] for r in model['training_audit'] if r['steps']==case['train'][0]) for k,field in [('compute','compute_mean_s'),('mpi','mpi_mean_s'),('program','program_s')]}
        short_audit=dict(prediction=short['metrics'],training_mean=observed,error_pct={k:100*(short['metrics'][k]/v-1) for k,v in observed.items()},kind='Training-only mechanism diagnostic; not held-out validation')
        save(output/(app+'-short-audit.json'),short_audit);print('SHORT_AUDIT',app,json.dumps(short_audit),flush=True)
        prediction=predict(model,case['target']);target=output/(app+'-prediction.json');save(target,prediction)
        save(output/(app+'-training-audit.json'),model['training_audit']);manifest.append(dict(application=app,model=str(path),model_sha256=digest(path),prediction=str(target),prediction_sha256=digest(target),inputs=model['inputs'],algorithm=str(pathlib.Path(__file__).resolve()),algorithm_sha256=digest(__file__)))
    save(output/('work-freeze.json' if work_only else 'freeze.json'),dict(frozen_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),models=manifest,
        algorithm_sha256=digest(__file__),target_data_read=False,training_collection=str(collection)))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--collection',required=True);p.add_argument('--output',required=True);p.add_argument('--apps',default='lulesh,amss');p.add_argument('--work-only',action='store_true');a=p.parse_args();freeze(a.collection,a.output,a.apps.split(','),a.work_only)
