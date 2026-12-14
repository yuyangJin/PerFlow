"""Instruction unit-cost calibration using independent minimal PMPI clocks.

The observations are computation BEFORE each MPI function, not the duration
of that function. No waiting or held-out application timing enters fitting.
Corrections describe function groups, application roles and NUMA occupancy;
there is no per-rank timing lookup or end-to-end runtime fit.
"""
import collections,json,math,pathlib,statistics
from .work_templates import descriptors,material_work,phase_keys,phase_work
from .work_roles import application_role,predict_origin_cost
from .work_mix import instruction_mix,predict_mix_cost
from .work_quantity_model import predict_cost
from .platform_costs import domain_load


def reference_seconds(model,phases,features,role,load):
    total=0.0
    for phase in phases:
        parameters=model['phases'][phase]
        work=phase_work(parameters['instructions'],features)
        if role=='origin' and 'origin_instruction_cost' in parameters:
            total+=predict_origin_cost(parameters['origin_instruction_cost'],work,load)
        elif 'instruction_mix_cost' in parameters:
            total+=predict_mix_cost(parameters['instruction_mix_cost'],instruction_mix(parameters['instructions'],features),load)
        else:
            misses=phase_work(parameters['cache_misses'],features,load)
            total+=predict_cost(parameters['cost'],work,misses,load)
    return total


def load_observations(native_directory,counter_directory):
    from .work_model import sha256_file
    native=pathlib.Path(native_directory);counter=pathlib.Path(counter_directory)
    protocol=json.loads((native/'protocol.json').read_text())
    scales=protocol['training_processes']
    if sorted(scales)!=[8,27,64] or protocol['paired_repetitions']!=3:
        raise ValueError('Native unit costs require the declared three-repeat 8/27/64 training envelope')
    manifest={};records=[]
    def read(path):
        manifest[str(path.resolve())]=dict(path=str(path.resolve()),sha256=sha256_file(path))
        return json.loads(path.read_text())
    read(native/'protocol.json')
    for p in scales:
        full=[]
        for rep in (1,2,3):
            files=counter/('P%d/rep%d/samples'%(p,rep))
            full.append([read(files/('perflow_comm_rank_%d.work.json'%rank)) for rank in range(p)])
        layout=[row['placement'] for row in full[0]]
        for rank in range(p):
            if any(not rows[rank]['valid'] or rows[rank]['coverage']<.99 or rows[rank].get('mpi_wall_definition')!='pmpi_call_only'
                   or rows[rank]['placement']!=layout[rank] for rows in full):
                raise ValueError('Invalid instruction-quantity reference or changed placement')
            keys_by_rep=[]
            for rep in (1,2,3):
                prefix=counter/('P%d/rep%d/samples/perflow_comm_rank_%d'%(p,rep,rank))
                for suffix in ('.ctx.txt','.libmap'):
                    path=prefix.with_suffix(suffix);manifest[str(path.resolve())]=dict(path=str(path.resolve()),sha256=sha256_file(path))
                keys_by_rep.append(phase_keys(counter/('P%d/rep%d'%(p,rep)),rank))
            phases=collections.defaultdict(set);instructions=collections.defaultdict(list);signatures=[]
            for index,row in enumerate(full):
                keys=keys_by_rep[index]
                groups=collections.defaultdict(lambda:dict(instructions=0,calls=0,bytes=0))
                for component in row[rank]['components']:
                    name=component['function'];groups[name]['instructions']+=component['compute_before']['instructions']
                    groups[name]['calls']+=component['calls'];groups[name]['bytes']+=component['bytes']
                    phases[name].add(keys[component['context']])
                for name,group in groups.items():instructions[name].append(group['instructions'])
                tail=row[rank]['compute']['instructions']-sum(g['instructions'] for g in groups.values())
                if tail<0:raise ValueError('Negative instruction tail')
                instructions['COMPUTE_TAIL'].append(tail);signatures.append(groups)
            if any({k:(v['calls'],v['bytes']) for k,v in s.items()}!={k:(v['calls'],v['bytes']) for k,v in signatures[0].items()} for s in signatures):
                raise ValueError('Instruction references do not describe the same application work')
            phases['COMPUTE_TAIL'].add('COMPUTE_TAIL')
            role=application_role(rank,p);features=descriptors(rank,p,material_work(rank));load=domain_load(layout,rank)
            for rep in (1,2,3):
                directory=native/('P%d/rep%d'%(p,rep));summary=read(directory/'summary.json')
                if not summary['passed'] or abs(summary['overhead_pct'])>5:raise ValueError('Native cost observation exceeds overhead protocol')
                row=read(directory/'native'/('native_rank_%d.partition.json'%rank))
                if row.get('clock_definition')!='single_monotonic_wtime_markers' or row.get('mpi_wall_definition')!='pmpi_call_only':
                    raise ValueError('Native cost clocks must use the same PMPI-only monotonic marker contract')
                if not row['valid'] or row['host']!=layout[rank]['host'] or row['cpu']!=layout[rank]['cpu'] or row['affinity_count']!=1:
                    raise ValueError('Native and instruction references use different rank placement')
                if abs(sum(f['compute_before_s'] for f in row['functions'])+row['compute_tail_s']-row['compute_s'])>1e-6:
                    raise ValueError('Native function-group computation is not conserved')
                if abs(row['compute_s']+row['mpi_s']+row['observer_s']-row['region_s'])>1e-6:
                    raise ValueError('Native observation time is not conserved')
                if abs(row['region_s']-row['native_region_s'])>1e-5:raise ValueError('Native application and partition regions differ')
                groups={f['function']:f for f in row['functions']}
                for name,signature in signatures[0].items():
                    observed=groups[name]
                    if observed['calls']!=signature['calls'] or (name in ('MPI_Isend','MPI_Irecv') and observed['bytes']!=signature['bytes']):
                        raise ValueError('Native observation has a different call/byte workload')
                seconds={name:f['compute_before_s'] for name,f in groups.items()};seconds['COMPUTE_TAIL']=row['compute_tail_s']
                for name,values in instructions.items():
                    value=seconds[name]
                    if not math.isfinite(value) or value<0:raise ValueError('Invalid native computation observation')
                    records.append(dict(processes=p,rank=rank,repetition=rep,role=role,load=load,function=name,
                        instructions=statistics.fmean(values),native_seconds=value,phases=sorted(phases[name]),features=features))
    return dict(records=records,inputs=list(manifest.values()),training_processes=scales,
        time_definition='Computation before named MPI functions, excluding the minimal observer; not MPI function duration',
        work_definition='Main-thread retired instruction volumes from matched full-counter training runs')


def fit_group(rows):
    if any(not math.isfinite(r[field]) or r[field]<=0 for r in rows for field in ('native_seconds','reference_seconds','instructions')):
        raise ValueError('Native instruction cost calibration requires positive finite work and compute times')
    repetitions=sorted({row['repetition'] for row in rows})
    if len(repetitions)<3:return dict(selected=False,reason='Three independent native repetitions required')
    errors=[];reference=[]
    ratio=lambda data:sum(r['native_seconds'] for r in data)/sum(r['reference_seconds'] for r in data)
    for rep in repetitions:
        train=[r for r in rows if r['repetition']!=rep];test=[r for r in rows if r['repetition']==rep]
        if not train or not test:return dict(selected=False,reason='Empty repetition fold')
        expected=sum(r['reference_seconds'] for r in test);actual=sum(r['native_seconds'] for r in test)
        errors.append(ratio(train)*expected/actual-1);reference.append(expected/actual-1)
    score=math.sqrt(statistics.fmean(e*e for e in errors));baseline=math.sqrt(statistics.fmean(e*e for e in reference))
    bias=statistics.fmean(reference);stderr=statistics.stdev(reference)/math.sqrt(len(reference))
    factor=ratio(rows);work=sum(r['instructions'] for r in rows)
    individual=lambda f:math.sqrt(statistics.fmean((f*r['reference_seconds']/r['native_seconds']-1)**2 for r in rows))
    return dict(selected=abs(bias)>2*stderr and score<.9*baseline,factor=factor,
        repeat_block_relative_rmse=score,reference_repeat_block_relative_rmse=baseline,reference_bias=bias,
        reference_bias_standard_error=stderr,individual_relative_rmse_before=individual(1),individual_relative_rmse_after=individual(factor),
        native_seconds_per_billion_instructions=sum(r['native_seconds'] for r in rows)/work*1e9,
        reference_seconds_per_billion_instructions=sum(r['reference_seconds'] for r in rows)/work*1e9,
        validation='Leave all ranks in one native repetition out together; select on group work-weighted computation totals',
        minimum_relative_gain=.1,required_bias_standard_errors=2)


def calibrate(model,observations,parent_model_sha256=None):
    if model.get('mpi_wall_definition')!='pmpi_call_only':raise ValueError('Native calibration requires PMPI-only model timings')
    if set(observations['training_processes'])!=set(model['training_processes']):raise ValueError('Native cost scales must equal model training scales')
    if 'native_unit_cost_correction' in model:raise ValueError('Native cost calibration cannot be applied twice')
    groups=collections.defaultdict(list)
    for row in observations['records']:
        if row['processes'] not in model['training_processes']:raise ValueError('Held-out native computation cannot calibrate costs')
        base=reference_seconds(model,row['phases'],row['features'],row['role'],row['load'])
        if row['instructions']>=1e6 and row['native_seconds']>=.01 and base>=.01:
            groups[(row['function'],row['role'],row['load'])].append(dict(row,reference_seconds=base))
    anchors=[]
    for (function,role,load),rows in sorted(groups.items()):
        result=fit_group(rows);anchors.append(dict(function=function,role=role,load=load,**result))
    result=dict(model);result['native_unit_cost_correction']=dict(schema=1,anchors=anchors,
        training_processes=observations['training_processes'],inputs=observations['inputs'],
        work_definition=observations['work_definition'],time_definition=observations['time_definition'],
        scope='Function-group instruction costs by source role and measured NUMA occupancy; interpolate cost factors, not runtime versus P',
        waiting_used_for_fitting=False,limitation='Function grouping cannot identify a separate native correction for every call context')
    if parent_model_sha256:result['native_unit_cost_correction']['parent_model_sha256']=parent_model_sha256
    result['platform_inputs']=list(model.get('platform_inputs',[]))+observations['inputs']
    return result


def correction(calibration,function,role,load):
    rows=[a for a in calibration['anchors'] if a['function']==function and a['role']==role]
    if not rows:return 1.0
    rows=sorted(rows,key=lambda a:a['load'])
    low=max((a for a in rows if a['load']<=load),key=lambda a:a['load'],default=rows[0])
    high=min((a for a in rows if a['load']>=load),key=lambda a:a['load'],default=rows[-1])
    factor=lambda a:a['factor'] if a['selected'] else 1.0
    weight=(load-low['load'])/(high['load']-low['load']) if high['load']!=low['load'] else 0
    return factor(low)+weight*(factor(high)-factor(low))
