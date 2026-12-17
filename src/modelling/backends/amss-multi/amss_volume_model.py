"""AMSS-specific volume estimator driven by its original geometry planner.

The training data identify how many fields/exchanges each calling context
performs. Geometry supplies target peer counts and packed cells. No target
communication measurements or fitted curves against P enter prediction.
"""
import argparse,collections,datetime,hashlib,json,pathlib,re,statistics
from perflow.analysis.profile import library_map

def read(path):return json.loads(pathlib.Path(path).read_text())
def save(path,value):pathlib.Path(path).write_text(json.dumps(value,indent=2,sort_keys=True)+'\n')
def digest(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

def features(geometry):
    p=geometry['processes'];rows=geometry['ranks']
    if geometry['blocks']!=p or [r['rank'] for r in rows]!=list(range(p)):raise ValueError('Requires one static block per rank')
    result=[dict(constant_calls=1,constant_bytes=1,halo_calls_out=0,halo_bytes_out=0,halo_calls_in=0,halo_bytes_in=0,
        dump_calls_out=int(rank!=0),dump_bytes_out=0,dump_calls_in=p-1 if rank==0 else 0,dump_bytes_in=0) for rank in range(p)]
    for row in rows:
        rank=row['rank']
        if rank:result[rank]['dump_bytes_out']=row['block_cells']*8;result[0]['dump_bytes_in']+=row['block_cells']*8
        for msg in row['halo_messages']:
            peer=msg['peer'];size=msg['cells_per_variable']*8
            if peer==rank or not 0<=peer<p or size<=0:raise ValueError('Invalid planner halo edge')
            result[rank]['halo_calls_out']+=1;result[rank]['halo_bytes_out']+=size
            result[peer]['halo_calls_in']+=1;result[peer]['halo_bytes_in']+=size
    return result

def observed(directory,processes,granularity='calling_context'):
    directory=pathlib.Path(directory);rows=[];functions=set();paths=[]
    expected={f'perflow_comm_rank_{r}.ctx.txt' for r in range(processes)}
    if {p.name for p in directory.glob('perflow_comm_rank_*.ctx.txt')}!=expected:raise ValueError('Incomplete rank set')
    for rank in range(processes):
        prefix=directory/f'perflow_comm_rank_{rank}';ctx=prefix.with_suffix('.ctx.txt');lib=prefix.with_suffix('.libmap')
        text=ctx.read_text();match=re.search(r'calls:\s*(\d+)\s+sampled:\s*(\d+)\s+dropped_records:\s*(\d+)',text)
        if not match or int(match[1])!=int(match[2]) or int(match[3]):raise ValueError('Full-record communication data required')
        mappings=[m for m in library_map(lib) if m['executable'] and pathlib.Path(m['name']).name=='ABE']
        if not mappings:raise ValueError('AMSS executable map missing')
        contexts={}
        for line in text.splitlines():
            if not line or line.startswith('#'):continue
            columns=line.split();frames=[]
            for raw in columns[14:]:
                pc=int(raw,16)
                for m in mappings:
                    if m['base']<=pc<m['end']:
                        frames.append(pc if m['base']<0x10000000 else pc-m['base']);break
            if not frames:raise ValueError('Application calling context missing')
            key=columns[1] if granularity=='mpi_function' else columns[1]+':'+','.join(hex(pc) for pc in frames);functions.add(columns[1])
            item=contexts.setdefault(key,dict(function=columns[1],frames=frames,calls=0,bytes=0))
            item['calls']+=int(columns[2])
            # Same contract as the native reader: Wait/Test's est_bytes
            # column contains request counts, not transferred payload bytes.
            if not columns[1].startswith(('MPI_Wait','MPI_Test')):item['bytes']+=int(float(columns[12]))
        rows.append(contexts);paths.extend([ctx,lib])
    return dict(processes=processes,ranks=rows,input_files=paths,functions=sorted(functions))

def family(function):
    pairs={'MPI_Isend':('halo_calls_out','halo_bytes_out'),'MPI_Irecv':('halo_calls_in','halo_bytes_in'),
        'MPI_Send':('dump_calls_out','dump_bytes_out'),'MPI_Recv':('dump_calls_in','dump_bytes_in'),
        'MPI_Allreduce':('constant_calls','constant_bytes'),'MPI_Bcast':('constant_calls','constant_bytes'),
        'MPI_Waitall':('constant_calls','constant_bytes')}
    if function not in pairs:raise ValueError('Unsupported AMSS operation '+function)
    return pairs[function]

def invariant_coefficient(values):
    ratios=[]
    for value,amount in values:
        if amount==0:
            if value:raise ValueError('Observed communication contradicts source geometry')
        else:ratios.append(value/amount)
    if not ratios:return 0
    coefficient=round(statistics.median(ratios))
    if any(abs(value-coefficient*amount)>max(1e-6,abs(value)*1e-10) for value,amount in values):
        raise ValueError('Context multiplicity is not invariant across training ranks/scales')
    return coefficient

def train(collection,geometry_dir):
    collection,geometry_dir=pathlib.Path(collection),pathlib.Path(geometry_dir);runs=[];inputs=[]
    for p in (32,64,128):
        geo_path=geometry_dir/f'P{p}.json';geo=read(geo_path);obs=observed(collection/f'amss/P{p}/comm/measurement',p)
        runs.append((obs,features(geo)));inputs.extend(obs['input_files']+[geo_path])
    keys=sorted({key for obs,_ in runs for rank in obs['ranks'] for key in rank});models=[]
    for key in keys:
        specimen=next(rank[key] for obs,_ in runs for rank in obs['ranks'] if key in rank);function=specimen['function'];call_feature,byte_feature=family(function)
        values={quantity:[(rank.get(key,{}).get(quantity,0),feature[call_feature if quantity=='calls' else byte_feature])
            for obs,fs in runs for rank,feature in zip(obs['ranks'],fs)] for quantity in ('calls','bytes')}
        try:coefficients={q:invariant_coefficient(v) for q,v in values.items()}
        except ValueError as error:raise ValueError(f'{key}: {error}') from error
        models.append(dict(key=key,function=function,frames=specimen['frames'],call_feature=call_feature,byte_feature=byte_feature,coefficients=coefficients))
    return dict(kind='AMSS_source_geometry_communication_volume_v1',training_processes=[32,64,128],
        scope=dict(cells=128,steps=12,levels=1,moving_levels=0,symmetry=0,initial_data='Cao-Analytical',cell_centered=True),
        contexts=models,granularity='calling_context',inputs=[dict(path=str(path),sha256=digest(path)) for path in inputs],
        method='Original partition3/distribute/build_ghost_gsl/build_owned_gsl0/build_gstl; integer invariant fields/exchanges from training contexts',
        limitations=['Static single-level CPU BSSN case only; reject new operation or changing context multiplicity',
            'Application adapter, not automatic source-code extraction',
            'Calling contexts are normalized application return addresses from the unchanged binary',
            'Counts MPI argument payload bytes including both send and receive; not physical network wire bytes'])

def predict(model,geometry):
    if geometry['cells']!=model['scope']['cells']:raise ValueError('Unvalidated global mesh size')
    fs=features(geometry);ranks=[]
    for rank,feature in enumerate(fs):
        contexts={};functions={}
        for context in model['contexts']:
            values=dict(calls=context['coefficients']['calls']*feature[context['call_feature']],bytes=context['coefficients']['bytes']*feature[context['byte_feature']])
            contexts[context['key']]=dict(function=context['function'],**values)
            item=functions.setdefault(context['function'],dict(calls=0,bytes=0))
            for q in ('calls','bytes'):item[q]+=values[q]
        ranks.append(dict(rank=rank,functions=functions,contexts=contexts,total={q:sum(item[q] for item in functions.values()) for q in ('calls','bytes')}))
    totals={q:sum(rank['total'][q] for rank in ranks) for q in ('calls','bytes')}
    return dict(processes=geometry['processes'],grid=geometry['grid'],granularity=model['granularity'],ranks=ranks,total=totals,
        per_process={q:value/geometry['processes'] for q,value in totals.items()})

def validate(prediction,directory):
    p=prediction['processes'];actual=observed(directory,p,prediction['granularity']);entries=[];context_errors=[];rank_errors=[]
    functions=sorted({f for rank in prediction['ranks'] for f in rank['functions']}|set(actual['functions']))
    for function in ['[total]']+functions:
        for quantity in ('calls','bytes'):
            estimated=sum((row['total'][quantity] if function=='[total]' else row['functions'].get(function,{}).get(quantity,0)) for row in prediction['ranks'])/p
            measured=sum(sum(v[quantity] for v in row.values() if function=='[total]' or v['function']==function) for row in actual['ranks'])/p
            error=100*(estimated/measured-1) if measured else 0 if estimated==0 else None
            entries.append(dict(function=function,quantity=quantity,value=estimated,actual=measured,error_pct=error))
    for row,truth in zip(prediction['ranks'],actual['ranks']):
        for key in set(row['contexts'])|set(truth):
            for q in ('calls','bytes'):
                a=row['contexts'].get(key,{}).get(q,0);b=truth.get(key,{}).get(q,0)
                if a!=b:context_errors.append(dict(rank=row['rank'],context=key,quantity=q,predicted=a,actual=b))
        for q in ('calls','bytes'):
            a=row['total'][q];b=sum(v[q] for v in truth.values())
            if a!=b:rank_errors.append(dict(rank=row['rank'],quantity=q,predicted=a,actual=b))
    maximum=max((abs(e['error_pct']) for e in entries if e['error_pct'] is not None),default=0)
    return dict(processes=p,grid=prediction['grid'],functional_passed=True,precision_10pct_passed=maximum<=10 and all(e['error_pct'] is not None for e in entries),
        holdout_entries=entries,largest_absolute_error_pct=maximum,all_ranks_exact=not rank_errors,all_contexts_exact=not context_errors,
        granularity=prediction['granularity'],
        rank_mismatches=rank_errors[:20],context_mismatches=context_errors[:20],
        count_mismatch_contexts=len(context_errors),definition='Per-process means for function totals; exact integer comparisons also performed per rank/context')

def freeze(collection,geometry_dir,output):
    output=pathlib.Path(output);output.mkdir(parents=True,exist_ok=True)
    if (output/'model.json').exists():raise ValueError('Refuse to overwrite frozen model')
    model=train(collection,geometry_dir);save(output/'model.json',model);predictions=[]
    for p in (192,256):
        geo_path=pathlib.Path(geometry_dir)/f'P{p}.json';prediction=predict(model,read(geo_path));save(output/f'prediction-P{p}.json',prediction)
        predictions.append(dict(processes=p,path=str(output/f'prediction-P{p}.json'),sha256=digest(output/f'prediction-P{p}.json'),geometry_path=str(geo_path),geometry_sha256=digest(geo_path)))
    save(output/'freeze.json',dict(created_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),model_sha256=digest(output/'model.json'),
        predictions=predictions,algorithm=dict(path=__file__,sha256=digest(__file__)),training_processes=[32,64,128],new_prospective_processes=192,
        previous_256_data_used_for_fit=False))
    return model

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('collection','geometry','output'):p.add_argument('--'+name,required=True)
    a=p.parse_args();model=freeze(a.collection,a.geometry,a.output)
    print('AMSS_VOLUME_GEOMETRY_MODEL_FROZEN',len(model['contexts']),flush=True)
