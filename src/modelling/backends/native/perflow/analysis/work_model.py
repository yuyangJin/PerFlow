#!/usr/bin/env python3
"""Work-quantity, calibrated cost and MPI dependency prediction prototype.

The `replay` command uses observed compute durations to validate the graph;
it is explicitly not a prediction or a held-out accuracy result.
The `train`/`predict` commands use an explicit LULESH work/topology adapter.
"""
import argparse
import csv
import json
import pathlib
import statistics
import collections
import gc
import random
import hashlib
import os
from .dependency_model import build_mpi_graph
from .work_quantity_model import fit_cost, predict_cost, locality_load, nnls
from .work_templates import annotate, aggregate, descriptors, material_work, fit_phase_work, generate, phase_keys
from .platform_costs import measured_layout,domain_load,link_class,transfer_time
from .work_mix import instruction_mix,predict_mix_cost,calibrate_phase_mix
from .work_roles import application_role,calibrate_origin_cost,predict_origin_cost


def load_run(directory):
    directory=pathlib.Path(directory)
    paths=list((directory/'samples').glob('perflow_comm_rank_*.work.json'))
    if not paths: raise ValueError('No work-counter records')
    rows=[None]*len(paths); traces=[None]*len(paths)
    for path in paths:
        row=json.loads(path.read_text()); rank=row['rank']
        if rank<0 or rank>=len(rows) or rows[rank] is not None: raise ValueError('Invalid rank set')
        if not row['valid'] or row['coverage']<0.99: raise ValueError('Invalid/multiplexed hardware counters')
        if not row.get('trace_valid') or not row.get('trace_enabled'): raise ValueError('Invalid dependency trace')
        with path.with_suffix('').with_suffix('.work.events.csv').open() as file:
            events=list(csv.DictReader(file))
        for event in events:
            for key in ('event','context','peer','tag','bytes','request_id','compute_instructions','compute_cycles','compute_cache_misses'):
                event[key]=int(event[key])
            for key in ('start_s','duration_s','compute_s','compute_cpu_s'): event[key]=float(event[key])
            event['completed_requests']=[int(i) for i in event['completed_requests'].split(';') if i]
        if [e['event'] for e in events]!=list(range(1,len(events)+1)):
            raise ValueError('Broken event sequence')
        if sum(e['compute_instructions'] for e in events)!=row['compute']['instructions']:
            raise ValueError('Compute instruction accounting mismatch')
        if abs(sum(e['compute_s'] for e in events)-row['compute']['wall_s'])>1e-4:
            raise ValueError('Compute time accounting mismatch')
        rows[rank]=row; traces[rank]=events
    regions={row.get('region_definition','mpi_init_finalize') for row in rows}
    if len(regions)!=1: raise ValueError('Mixed measurement regions across ranks')
    region=next(iter(regions))
    mpi_walls={row.get('mpi_wall_definition','work_snapshot_span') for row in rows}
    if len(mpi_walls)!=1:raise ValueError('Mixed MPI wall definitions across ranks')
    if region=='mpi_wtime_pair':
        if not all(row.get('region_complete') and row.get('wtime_marks')==2 and
                   abs(row['application_region_s']-row['region_s'])<1e-4 for row in rows):
            raise ValueError('Incomplete or inconsistent native timing region')
    return dict(directory=str(directory),ranks=len(rows),rows=rows,traces=traces,region_definition=region,
        mpi_wall_definition=next(iter(mpi_walls)),placement=measured_layout(rows))


def sha256_file(path):
    digest=hashlib.sha256()
    with pathlib.Path(path).open('rb') as file:
        for block in iter(lambda:file.read(1024*1024),b''): digest.update(block)
    return digest.hexdigest()


def training_manifest(directories):
    records=[]
    for directory in directories:
        directory=pathlib.Path(directory)
        paths=[p for p in directory.glob('*.json') if p.is_file()]
        paths+=list(directory.glob('*.log'))
        for pattern in ('*.work.json','*.work.events.csv','*.ctx.txt','*.libmap'):
            paths+=list((directory/'samples').glob(pattern))
        records.extend(dict(path=str(path.resolve()),bytes=path.stat().st_size,sha256=sha256_file(path))
                       for path in sorted(set(paths)))
    return records


def freeze_model(model,templates,path):
    path=pathlib.Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    template_path=path.with_name(path.name+'.templates.json')
    template_path.write_text(json.dumps(templates,separators=(',',':'),allow_nan=False))
    model=dict(model,template_file=template_path.name,template_sha256=sha256_file(template_path))
    path.write_text(json.dumps(model,indent=2,allow_nan=False)+'\n')
    digest=sha256_file(path);path.with_name(path.name+'.sha256').write_text(digest+'\n')
    return dict(parameters=model,templates=templates,path=str(path.resolve()),sha256=digest)


def read_templates(model,path):
    template_path=template_path_for(model,path)
    if model.get('template_sha256') and sha256_file(template_path)!=model['template_sha256']:
        raise ValueError('Frozen template checksum mismatch')
    return json.loads(template_path.read_text())


def template_path_for(model,path):
    model_path=pathlib.Path(path).resolve()
    value=model.get('template_file')
    if value is None:return pathlib.Path(str(model_path)+'.templates.json')
    template_path=pathlib.Path(value)
    return template_path if template_path.is_absolute() else model_path.parent/template_path


def replay_lower_bound(run):
    graph,solution=build_mpi_graph(run['traces'],lambda rank,e:e['compute_s'],
                              lambda rank,e:0.0,lambda send,recv,p:0.0,lambda event,p:0.0)
    mean=lambda values:statistics.fmean(values)
    return dict(kind='observed_compute_dependency_replay_not_prediction',ranks=run['ranks'],
        graph_nodes=solution['nodes'],messages=solution['messages'],collectives=solution['collectives'],
        critical_compute_path_s=solution['program_s'],
        actual_region_s=mean(r['region_s'] for r in run['rows']),
        observer_s=mean(r['observer_s'] for r in run['rows']),
        actual_compute_s=mean(r['compute']['wall_s'] for r in run['rows']),
        actual_mpi_inclusive_s=mean(r['communication']['wall_s'] for r in run['rows']),
        dependency_only_mpi_s=mean(solution['communication_s']),
        critical_path_kinds=dict(collections.Counter(graph.nodes[n]['kind'] for n in solution['critical_path'])))


def percentile(values, fraction):
    if not values: return 0.0
    ordered=sorted(values)
    return ordered[int((len(ordered)-1)*fraction)]


def collective_service_s(group):
    if len({e['function'] for e in group})!=1: raise ValueError('Collective order mismatch')
    arrival=max(e['start_s'] for e in group)
    if group[0]['function']=='MPI_Reduce':
        event=group[group[0]['peer']]; finish=event['start_s']+event['duration_s']
    else:
        finishes=[e['start_s']+e['duration_s'] for e in group]
        if min(finishes)<arrival:return min(finishes)-arrival
        # The graph gives every participant one common completion cost. Its
        # calibration target is the mean post-arrival service, not the first
        # participant to return. Arrival imbalance remains a graph dependency.
        finish=statistics.fmean(finishes)
    return finish-arrival


def calibrate_variability(model,prototypes):
    """Measure intrinsic compute-cost fluctuations, never MPI wait durations."""
    if 'available_compute_cost_variability' in model:
        model['compute_cost_variability']=model.pop('available_compute_cost_variability')
        if 'available_compute_cost_variability_by_role' in model:
            model['compute_cost_variability_by_role']=model.pop('available_compute_cost_variability_by_role')
        model['variability_source_processes']=model['template_processes']
        model['variability_scope']='all largest-scale training repetitions; rank/phase mean normalized'
        return model
    profiles=collections.defaultdict(list)
    p=model['template_processes']
    layout=model.get('placements',{}).get(str(p))
    for rank,events in enumerate(prototypes):
        totals=collections.defaultdict(lambda:[0.0,0.0])
        candidates=[]
        for event in events:
            if event['compute_instructions']<1000000: continue
            predicted=predict_cost(model['phases'][event['phase']]['cost'],event['compute_instructions'],
                event['compute_cache_misses'],domain_load(layout,rank) if layout else locality_load(p,model['cores_per_domain'],rank))
            if predicted<=0: continue
            totals[event['phase']][0]+=event['compute_s']; totals[event['phase']][1]+=predicted
            candidates.append((event['phase'],event['compute_s'],predicted))
        for phase,observed,predicted in candidates:
            observed_sum,predicted_sum=totals[phase]
            if observed_sum>0: profiles[phase].append((observed/predicted)/(observed_sum/predicted_sum))
    model['compute_cost_variability']={key:values for key,values in profiles.items() if len(values)>=30}
    model['variability_source_processes']=p
    return model


def apply_variability(costs,phases,instructions,profiles,seed):
    """Vary local execution cost while preserving each rank/phase total work cost."""
    generator=random.Random(seed); original=collections.defaultdict(float); perturbed=collections.defaultdict(float)
    result=list(costs); groups=collections.defaultdict(list)
    for i,(cost,phase,work) in enumerate(zip(costs,phases,instructions)):
        if work<1000000 or phase not in profiles: continue
        original[phase]+=cost; result[i]*=generator.choice(profiles[phase])
        perturbed[phase]+=result[i]; groups[phase].append(i)
    for phase,indices in groups.items():
        if perturbed[phase]>0:
            scale=original[phase]/perturbed[phase]
            for i in indices: result[i]*=scale
    return result


def variability_profiles_for_role(model,role):
    profiles=dict(model.get('compute_cost_variability',{}))
    profiles.update(model.get('compute_cost_variability_by_role',{}).get(role,{}))
    return profiles


def calibrate_cache_locality(model,directories):
    """Cache-event work depends on occupancy, unlike source instruction work."""
    samples=collections.defaultdict(list)
    for directory in directories:
        paths=list((pathlib.Path(directory)/'samples').glob('perflow_comm_rank_*.work.json')); p=len(paths)
        if p not in model['training_processes']: raise ValueError('Cache calibration cannot read a held-out run')
        for path in paths:
            row=json.loads(path.read_text()); rank=row['rank']
            if not row['valid'] or row['coverage']<0.99: raise ValueError('Invalid cache calibration')
            keys=phase_keys(directory,rank); phases=collections.defaultdict(int)
            for component in row['components']: phases[keys[component['context']]]+=component['compute_before']['cache_misses']
            phases['COMPUTE_TAIL']=row['compute']['cache_misses']-sum(phases.values())
            features=descriptors(rank,p,material_work(rank))
            for phase,value in phases.items(): samples[phase].append(dict(p=p,features=features,value=value,
                load=locality_load(p,model['cores_per_domain'],rank)))
    for phase,rows in samples.items(): model['phases'][phase]['cache_misses']=fit_phase_work(rows)
    model['cache_locality_calibration_processes']=sorted(model['training_processes'])
    return model


def train(directories, cores_per_domain):
    directories=list(directories)
    samples=collections.defaultdict(list); api=collections.defaultdict(list)
    transport=collections.defaultdict(list); collective=collections.defaultdict(list);class_transport=collections.defaultdict(list)
    placements={}
    prototypes=None; largest=0; scales=[]; measurement_region=None;mpi_wall_definition=None;variance_runs=[]
    for directory in directories:
        run=annotate(load_run(directory)); p=run['ranks']; scales.append(p)
        if measurement_region is None: measurement_region=run['region_definition']
        if measurement_region!=run['region_definition']: raise ValueError('Training runs use different measurement regions')
        if mpi_wall_definition is None:mpi_wall_definition=run['mpi_wall_definition']
        if mpi_wall_definition!=run['mpi_wall_definition']:raise ValueError('Training runs use different MPI wall definitions')
        if run['placement'] is not None:
            if str(p) in placements and placements[str(p)]!=run['placement']:raise ValueError('Repeated training runs use different placement')
            placements[str(p)]=run['placement']
        if p==1:
            # With no neighbor MPI calls, the same next-MPI callsite absorbs
            # different compute phases. Its per-callsite work is not a valid
            # calibration for the multi-rank trace partition.
            print('P=1 retained as counter reference; excluded from multi-rank phase calibration',flush=True)
            del run; continue
        for rank,events in enumerate(run['traces']):
            features=descriptors(rank,p,material_work(rank))
            for phase,values in aggregate(events).items():
                samples[phase].append(dict(p=p,rank=rank,features=features,
                    source_run=str(pathlib.Path(directory).resolve()),
                    load=domain_load(run['placement'],rank) if run['placement'] else locality_load(p,cores_per_domain,rank),**values))
            for event in events:
                if event['function']=='COMPUTE_TAIL': continue
                api[event['function']].append(event['duration_s'])
        collective_events=[[e for e in events if e['function'] in ('MPI_Allreduce','MPI_Reduce','MPI_Barrier')]
                           for events in run['traces']]
        if len({len(events) for events in collective_events})!=1: raise ValueError('Collective count mismatch')
        for group in zip(*collective_events):
            service=collective_service_s(group)
            # Only service AFTER the latest participant arrives is intrinsic.
            # A percentile of whole call durations still includes dependency
            # waiting, even when it is a low percentile.
            if service>=0: collective[(p,group[0]['function'])].append(service)
        # A receiver already waiting when both endpoints become ready gives a
        # transport latency sample. Waiting before readiness is excluded.
        sends=collections.defaultdict(list); receives=collections.defaultdict(list)
        for rank,events in enumerate(run['traces']):
            waits={request:e for e in events for request in e['completed_requests']}
            for event in events:
                if event['function']=='MPI_Isend': sends[(rank,event['peer'],event['tag'])].append(event)
                if event['function']=='MPI_Irecv': receives[(event['peer'],rank,event['tag'])].append((event,waits.get(event['request_id'])))
        for key,outgoing in sends.items():
            for send,(receive,wait) in zip(outgoing,receives[key]):
                if wait is None: continue
                ready=max(send['start_s']+send['duration_s'],receive['start_s']+receive['duration_s'])
                finish=wait['start_s']+wait['duration_s']
                if wait['start_s']<=ready<=finish:
                    value=finish-ready
                    if 0<value<0.001:
                        transport[send['bytes']].append(value)
                        if run['placement']:
                            kind=link_class(run['placement'],key[0],key[1])
                            if kind=='cross_node': raise ValueError('This model requires single-node training')
                            class_transport[(kind,send['bytes'])].append(value)
        if p>largest:
            prototypes=run['traces']; largest=p;variance_runs=[]
        if p==largest:
            compact=[]
            for rank,events in enumerate(run['traces']):
                load=domain_load(run['placement'],rank) if run['placement'] else locality_load(p,cores_per_domain,rank)
                compact.append((load,[(e['phase'],e['compute_instructions'],e['compute_cache_misses'],e['compute_s'])
                                     for e in events if e['compute_instructions']>=1000000]))
            variance_runs.append(compact)
        del run; gc.collect()
        print('calibrated training input P=%d'%p,flush=True)
    models={}
    for phase,rows in samples.items():
        models[phase]={key:fit_phase_work([dict(p=s['p'],features=s['features'],value=s[key],
                                      **(dict(load=s['load']) if key=='cache_misses' else {})) for s in rows])
                       for key in ('instructions','cache_misses')}
        if len({s['p'] for s in rows})>=2:
            models[phase]['cost']=fit_cost(rows)
        else:
            # A phase absent at other scales cannot identify occupancy costs.
            # Retain its instruction unit cost and report that limitation.
            models[phase]['cost']=dict(columns=[0],coefficients=[sum(s['seconds'] for s in rows)/max(sum(s['instructions'] for s in rows)/1e9,1e-12)],
                                      cv_relative_error=None,training_processes=sorted({s['p'] for s in rows}))
        from .work_templates import phase_work
        calibration_rows=[dict(row,estimated_cache_misses=phase_work(models[phase]['cache_misses'],row['features'],row['load'])) for row in rows]
        mixture=calibrate_phase_mix(calibration_rows,models[phase]['instructions'])
        models[phase]['work_mix_validation']=mixture
        if mixture['selected']:
            models[phase]['instruction_mix_cost']=mixture
            print('selected instruction-mixture unit costs '+phase,flush=True)
        origin=calibrate_origin_cost(rows,models[phase])
        models[phase]['origin_role_validation']=origin
        if origin['selected']:
            models[phase]['origin_instruction_cost']=origin
            print('selected source-role instruction unit costs '+phase,flush=True)
    transport_rows=[([1.0,size/1e6],percentile(values,0.1)) for size,values in transport.items() if len(values)>=10]
    coefficients=nnls([x for x,y in transport_rows],[y for x,y in transport_rows]) if transport_rows else [0,0]
    class_coefficients={}
    for kind in {key[0] for key in class_transport}:
        rows=[([1.0,size/1e6],percentile(values,0.1)) for (label,size),values in class_transport.items() if label==kind and len(values)>=10]
        if rows: class_coefficients[kind]=nnls([x for x,y in rows],[y for x,y in rows])
    local={function:(0.0 if function in ('MPI_Allreduce','MPI_Reduce','MPI_Barrier') else
                     percentile(values,0.001 if function in ('MPI_Wait','MPI_Waitall','MPI_Waitany') else 0.1))
           for function,values in api.items()}
    # Collective latency is calibrated on minimum-wait samples. The all-arrivals
    # graph separately accounts for process imbalance. Log depth is explicit.
    import math
    collect={}
    for function in ('MPI_Allreduce','MPI_Reduce','MPI_Barrier'):
        estimates=[statistics.median(values)/max(math.log2(p),1) for (p,f),values in collective.items() if f==function and p>1]
        collect[function]=statistics.median(estimates) if estimates else 0.0
    reconstruction=collections.defaultdict(lambda:dict(instructions=0,predicted_instructions=0,seconds=0,predicted_seconds=0))
    from .work_templates import phase_work
    for phase,rows in samples.items():
        for row in rows:
            diagnostic=reconstruction[(row['p'],row['rank'])]
            instructions=phase_work(models[phase]['instructions'],row['features'])
            misses=phase_work(models[phase]['cache_misses'],row['features'],row['load'])
            diagnostic['instructions']+=row['instructions']; diagnostic['predicted_instructions']+=instructions
            diagnostic['seconds']+=row['seconds']
            diagnostic['predicted_seconds']+=(predict_origin_cost(models[phase]['origin_instruction_cost'],instructions,row['load'])
                if row['rank']==0 and 'origin_instruction_cost' in models[phase] else predict_mix_cost(models[phase]['instruction_mix_cost'],
                instruction_mix(models[phase]['instructions'],row['features']),row['load']) if 'instruction_mix_cost' in models[phase]
                else predict_cost(models[phase]['cost'],instructions,misses,row['load']))
    audit={}
    repetitions=collections.Counter(scales)
    for p in sorted(set(scales)-{1}):
        rows=[{key:value/repetitions[p] for key,value in row.items()} for (scale,rank),row in reconstruction.items() if scale==p]
        audit[p]={key:statistics.fmean(row[key] for row in rows) for key in rows[0]}
        audit[p]['max_instructions']=max(row['instructions'] for row in rows)
        audit[p]['predicted_max_instructions']=max(row['predicted_instructions'] for row in rows)
        audit[p]['repetitions']=repetitions[p]
    profiles=collections.defaultdict(list);role_profiles=collections.defaultdict(lambda:collections.defaultdict(list))
    for run in variance_runs:
        for rank,(load,records) in enumerate(run):
            role=application_role(rank,largest)
            totals=collections.defaultdict(lambda:[0.0,0.0]);candidates=[]
            for phase,instructions,misses,observed in records:
                # In mixture phases the aggregate unit cost is fixed within a
                # rank/phase. It cancels in the normalization below; use local
                # instructions to preserve its observed temporal work shape.
                predicted=(instructions/1e9 if 'instruction_mix_cost' in models[phase] or
                    (role=='origin' and 'origin_instruction_cost' in models[phase]) else
                    predict_cost(models[phase]['cost'],instructions,misses,load))
                if predicted<=0:continue
                totals[phase][0]+=observed;totals[phase][1]+=predicted;candidates.append((phase,observed,predicted))
            for phase,observed,predicted in candidates:
                observed_sum,predicted_sum=totals[phase]
                if observed_sum>0:
                    factor=(observed/predicted)/(observed_sum/predicted_sum)
                    profiles[phase].append(factor)
                    if 'origin_instruction_cost' in models[phase]:role_profiles[role][phase].append(factor)
    model=dict(schema=1,kind='work_quantity_and_dependency_graph',application='LULESH -s 30 -i 300; default regions/balance/cost',
        region_definition=measurement_region,training_inputs=training_manifest(directories),
        training_processes=sorted(set(scales)-{1}),reference_processes=sorted(set(scales)),template_processes=largest,cores_per_domain=cores_per_domain,
        phases=models,transport_coefficients=coefficients,local_api_s=local,collective_per_log2_s=collect,
        collective_service_statistic='mean participant completion after latest arrival; root completion for Reduce; pre-arrival waiting excluded',
        transport_coefficients_by_class=class_coefficients,placements=placements,
        training_reconstruction=audit,
        available_compute_cost_variability={phase:values for phase,values in profiles.items() if len(values)>=30},
        available_compute_cost_variability_by_role={role:{phase:values for phase,values in phases.items() if len(values)>=30}
            for role,phases in role_profiles.items()},
        variability_training_repetitions=len(variance_runs),
        quantity_features=['bulk','weighted_material_elements','face_neighbors','edge_neighbors','corner_neighbors','root'],
        instruction_cost_model='rank-block validated mixture of bulk and material-repeated instruction work; fallback instruction/cache costs',
        origin_role_cost_model='Repeated calibration of seconds per instruction for the source-defined initial-energy role; no target time or MPI waits',
        limitations=['Single-node WORLD, nonblocking point-to-point and supported collectives only',
                     'LULESH geometry and material-work adapter is application-specific',
                     'Cache events are a work proxy, not DRAM bytes or FLOPs',
                     'Contiguous core binding and shared locality capacity are assumptions',
                     'Collective all-arrivals gate approximates Reduce non-root completion'])
    if mpi_wall_definition!='work_snapshot_span':model['mpi_wall_definition']=mpi_wall_definition
    return model,prototypes


def predict(model,prototypes,processes,expand_rounds=None,phase_cost_factor=None):
    import math
    if processes in model['training_processes']: raise ValueError('Prediction target must be held out')
    layout=model.get('placements',{}).get(str(processes))
    if model.get('placements') and layout is None: raise ValueError('Target CPU/NUMA placement has not been supplied')
    loads=[domain_load(layout,rank) for rank in range(processes)] if layout else None
    traces,quantities=generate(prototypes,model['template_processes'],processes,model['phases'],model['cores_per_domain'],loads)
    costs=[]
    for rank,events in enumerate(traces):
        role=application_role(rank,processes)
        features=descriptors(rank,processes,material_work(rank))
        load=loads[rank] if loads is not None else locality_load(processes,model['cores_per_domain'],rank)
        mixed_unit_costs={phase:predict_mix_cost(phase_model['instruction_mix_cost'],
            instruction_mix(phase_model['instructions'],features),load)/max(quantities[rank][phase]['instructions'],1e-30)
            for phase,phase_model in model['phases'].items() if 'instruction_mix_cost' in phase_model and phase in quantities[rank]}
        if role=='origin':
            for phase,phase_model in model['phases'].items():
                if 'origin_instruction_cost' in phase_model and phase in quantities[rank]:
                    mixed_unit_costs[phase]=predict_origin_cost(phase_model['origin_instruction_cost'],1e9,load)/1e9
        values=[predict_cost(model['phases'][event['phase']]['cost'],event['compute_instructions'],event['compute_cache_misses'],
                            load) if event['phase'] not in mixed_unit_costs else
                mixed_unit_costs[event['phase']]*event['compute_instructions'] for event in events]
        if phase_cost_factor is not None:
            factors={phase:phase_cost_factor(phase,load,rank) for phase in quantities[rank]}
            values=[value*factors[e['phase']] for value,e in zip(values,events)]
        values=apply_variability(values,[e['phase'] for e in events],[e['compute_instructions'] for e in events],
                                 variability_profiles_for_role(model,role),rank)
        costs.append(values)
    if expand_rounds is not None:
        for rank in range(processes):
            traces[rank],costs[rank]=expand_rounds(traces[rank],costs[rank])
            totals=collections.defaultdict(lambda:dict(instructions=0.,cache_misses=0.))
            for event in traces[rank]:
                phase=totals[event['phase']]
                phase['instructions']+=event['compute_instructions']
                phase['cache_misses']+=event['compute_cache_misses']
            quantities[rank]=dict(totals)
    def compute(rank,event):
        return costs[rank][event['event']-1]
    def api(rank,event):
        # Blocking cost is supplied by dependency completion, not by the
        # measured mean duration of a Wait or collective.
        return model['local_api_s'].get(event['function'],0.0)
    used_links=collections.Counter()
    def transfer(send,receive,p):
        source,destination=receive['peer'],send['peer']
        used_links[link_class(layout,source,destination) if layout else 'legacy_unstratified']+=1
        return transfer_time(model,p,source,destination,send['bytes'])
    def collective(event,p):
        return model['collective_per_log2_s'].get(event['function'],0.0)*max(math.log2(p),1)
    policy=model.get('transport_progress');progress=None;eager=0
    if policy:
        from .mpi_progress import progress_required
        if not layout or any(row['host']!=policy['host'] for row in layout):
            raise ValueError('Target placement differs from MPI progress calibration')
        progress=lambda send,recv,p:progress_required(policy,send,recv,p)
        eager=max(policy['eager_send_sizes'])
    graph,solution=build_mpi_graph(traces,compute,api,transfer,collective,eager_bytes=eager,receiver_progress=progress)
    sends=[e for events in traces for e in events if e['function']=='MPI_Isend']
    component_reports=[]
    for phase,values in solution['components'].items():
        instructions=[q.get(phase,{}).get('instructions',0) for q in quantities]
        component_reports.append(dict(phase=phase,meaning='computation preceding this MPI context, plus MPI duration at that context',
            computation_cost_family='instruction_work_mixture' if 'instruction_mix_cost' in model['phases'][phase] else 'instruction_and_cache_cost',
            origin_role_calibrated='origin_instruction_cost' in model['phases'][phase],
            mean_instructions=statistics.fmean(instructions),max_instructions=max(instructions),
            mean_compute_s=statistics.fmean(values['compute_s']),mean_communication_s=statistics.fmean(values['communication_s']),
            rank_compute_s=values['compute_s'],rank_communication_s=values['communication_s']))
    result=dict(kind='heldout_work_and_dependency_prediction',processes=processes,training_processes=model['training_processes'],
        region_definition=model.get('region_definition','mpi_init_finalize'),
        target_placement=layout,
        communication_topology=dict(scope='single_node',message_classes=dict(used_links),cross_node_validated=False),
        compute_variability=bool(model.get('compute_cost_variability')),variability_seed_rule='rank; fixed before evaluation',
        mean_instructions=statistics.fmean(sum(v['instructions'] for v in q.values()) for q in quantities),
        max_instructions=max(sum(v['instructions'] for v in q.values()) for q in quantities),
        mean_compute_s=statistics.fmean(solution['compute_s']),mean_communication_s=statistics.fmean(solution['communication_s']),
        program_s=solution['program_s'],mean_dependency_blocked_s=statistics.fmean(solution['dependency_blocked_s']),
        send_calls=len(sends),send_bytes=sum(e['bytes'] for e in sends),graph_nodes=solution['nodes'],
        messages=solution['messages'],collectives=solution['collectives'],
        rank_compute_s=solution['compute_s'],rank_communication_s=solution['communication_s'],components=component_reports,
        critical_rank=max(range(processes),key=lambda rank:solution['rank_end_s'][rank]),
        rank_end_s=solution['rank_end_s'])
    if policy:
        result['communication_topology']['progress_policy']=policy['kind']
        result['communication_topology']['progress_calibration_sha256']=policy['input']['sha256']
        result['communication_topology']['receiver_progress_messages']=solution['receiver_progress_gated_messages']
    if 'mpi_wall_definition' in model:result['mpi_wall_definition']=model['mpi_wall_definition']
    return result


def validate(prediction,directory):
    paths=list((pathlib.Path(directory)/'samples').glob('perflow_comm_rank_*.work.json'))
    rows=[json.loads(path.read_text()) for path in paths]; p=len(rows)
    if {r['rank'] for r in rows}!=set(range(p)): raise ValueError('Invalid rank set')
    if not all(r['valid'] and r['trace_valid'] and r['coverage']>=0.99 for r in rows): raise ValueError('Invalid holdout counters/trace')
    regions={r.get('region_definition','mpi_init_finalize') for r in rows}
    if regions!={prediction.get('region_definition','mpi_init_finalize')}:
        raise ValueError('Prediction and validation measurement regions differ')
    mpi_walls={r.get('mpi_wall_definition','work_snapshot_span') for r in rows}
    if mpi_walls!={prediction.get('mpi_wall_definition','work_snapshot_span')}:
        raise ValueError('Prediction and validation MPI wall definitions differ')
    if prediction.get('target_placement') is not None and measured_layout(rows)!=prediction['target_placement']:
        raise ValueError('Held-out placement differs from the placement used in prediction')
    if p!=prediction['processes']: raise ValueError('Validation process count mismatch')
    summary=json.loads((pathlib.Path(directory)/'summary.json').read_text())
    # MPI-inclusive communication includes dependency waiting. Observer work
    # is excluded from application components and reported independently.
    actual=dict(mean_instructions=statistics.fmean(r['compute']['instructions'] for r in rows),
                max_instructions=max(r['compute']['instructions'] for r in rows),
                mean_compute_s=statistics.fmean(r['compute']['wall_s'] for r in rows),
                mean_communication_s=statistics.fmean(r['communication']['wall_s'] for r in rows),
                program_s=summary['baseline_s'],
                send_calls=sum(c['calls'] for r in rows for c in r['components'] if c['function']=='MPI_Isend'),
                send_bytes=sum(c['bytes'] for r in rows for c in r['components'] if c['function']=='MPI_Isend'))
    errors={key:100*(prediction[key]/value-1) if value else None for key,value in actual.items()}
    return dict(prediction=prediction,actual=actual,error_pct=errors,sampling_overhead_pct=summary['overhead_pct'],
        component_reference='instrumented MPI/compute partitions, observer excluded',
        total_reference='unmodified baseline runtime',
        passed_5pct=all(abs(errors[k])<=5 for k in ('mean_compute_s','mean_communication_s','program_s')))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['replay','train','predict','validate','calibrate-variability','calibrate-cache-locality'])
    parser.add_argument('directories',nargs='*')
    parser.add_argument('--output',required=True)
    parser.add_argument('--model')
    parser.add_argument('--processes',type=int)
    parser.add_argument('--cores-per-domain',type=int,default=32)
    args=parser.parse_args()
    if args.command=='replay': result=replay_lower_bound(load_run(args.directories[0]))
    elif args.command=='train':
        result,templates=train(args.directories,args.cores_per_domain)
        result=freeze_model(result,templates,args.output)['parameters']
    elif args.command=='calibrate-cache-locality':
        result=calibrate_cache_locality(json.loads(pathlib.Path(args.model).read_text()),args.directories)
    elif args.command in ('predict','calibrate-variability'):
        model=json.loads(pathlib.Path(args.model).read_text())
        templates=read_templates(model,args.model)
        result=(predict(model,templates,args.processes) if args.command=='predict' else calibrate_variability(model,templates))
        if args.command=='calibrate-variability':
            # Keep the trained template path explicit without copying 500 MB.
            result['template_file']=os.path.relpath(template_path_for(model,args.model),pathlib.Path(args.output).resolve().parent)
    else:
        result=validate(json.loads(pathlib.Path(args.model).read_text()),args.directories[0])
    pathlib.Path(args.output).write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    if args.command in ('train','calibrate-variability','calibrate-cache-locality'):
        pathlib.Path(args.output+'.sha256').write_text(sha256_file(args.output)+'\n')
    print(json.dumps(result,indent=2,allow_nan=False))


if __name__=='__main__': main()
