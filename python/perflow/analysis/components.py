"""Per-component work, time, source locations and measured scaling evidence."""
import collections
import json
import pathlib
import statistics
from .work_templates import phase_keys
from .dependency_diagnosis import context_locations


def cv(values):
    mean=statistics.fmean(values)
    return 100*statistics.pstdev(values)/mean if mean>0 else 0.0


def extract(directory,executable):
    directory=pathlib.Path(directory);summary=json.loads((directory/'summary.json').read_text());p=summary['ranks']
    paths=list((directory/'samples').glob('perflow_comm_rank_*.work.json'))
    rows=[json.loads(path.read_text()) for path in paths]
    if {r['rank'] for r in rows}!=set(range(p)) or len(rows)!=p:raise ValueError('Incomplete component rank set')
    if not all(r['valid'] and r['coverage']>=0.99 for r in rows):raise ValueError('Invalid component work counters')
    if len({r.get('region_definition','mpi_init_finalize') for r in rows})!=1:raise ValueError('Mixed component timing regions')
    if len({r.get('mpi_wall_definition','work_snapshot_span') for r in rows})!=1:raise ValueError('Mixed component MPI wall definitions')
    phases={}
    def phase_record(name):
        return phases.setdefault(name,dict(phase=name,source_frames=[],instructions=[0]*p,cache_misses=[0]*p,
            compute_s=[0.0]*p,mpi_s=[0.0]*p,calls=[0]*p,payload_bytes=[0]*p))
    for row in sorted(rows,key=lambda r:r['rank']):
        rank=row['rank'];keys=phase_keys(directory,rank);locations=context_locations(directory,rank,executable)
        sums=dict(instructions=0,cache_misses=0,wall_s=0.0)
        for component in row['components']:
            values=component['compute_before'];name=keys[component['context']];record=phase_record(name)
            frames=locations[component['context']]
            if len(frames)>=3:frames=frames[1:]
            if not record['source_frames']:record['source_frames']=[f for f in frames if f['line']>0]
            record['instructions'][rank]+=values['instructions'];record['cache_misses'][rank]+=values['cache_misses']
            record['compute_s'][rank]+=values['wall_s'];record['mpi_s'][rank]+=component['communication']['wall_s']
            record['calls'][rank]+=component['calls']
            if component['function'] in ('MPI_Isend','MPI_Irecv','MPI_Send','MPI_Recv'):record['payload_bytes'][rank]+=component['bytes']
            for key in sums:sums[key]+=values[key]
        tail=phase_record('COMPUTE_TAIL')
        for key,field in (('instructions','instructions'),('cache_misses','cache_misses'),('wall_s','compute_s')):
            delta=row['compute'][key]-sums[key]
            if delta<-1e-6:raise ValueError('Negative compute-tail accounting')
            tail[field][rank]=max(0,delta)
        if abs(sum(c['mpi_s'][rank] for c in phases.values())-row['communication']['wall_s'])>1e-5:
            raise ValueError('Component MPI-time accounting mismatch')
    return dict(processes=p,directory=str(directory.resolve()),baseline_s=summary['baseline_s'],
        local_edge=summary.get('local_edge'),iterations=summary.get('iterations'),
        mean_region_s=statistics.fmean(r['region_s'] for r in rows),
        region_definition=rows[0].get('region_definition','mpi_init_finalize'),
        mpi_wall_definition=rows[0].get('mpi_wall_definition','work_snapshot_span'),components=[phases[key] for key in sorted(phases)])


def extract_runs(runs,executable):
    return [extract(run['directory'],executable) for run in runs]


def aggregate_repetitions(runs):
    groups=collections.defaultdict(list)
    for run in runs:groups[run['processes']].append(run)
    result=[]
    for p,group in sorted(groups.items()):
        if len({(r['region_definition'],r.get('mpi_wall_definition','work_snapshot_span'),r.get('local_edge'),r.get('iterations')) for r in group})!=1:
            raise ValueError('Repeated component runs have different regions or problem sizes')
        phases=sorted({c['phase'] for run in group for c in run['components']});components=[]
        for phase in phases:
            values=[next((c for c in run['components'] if c['phase']==phase),None) for run in group]
            record=dict(phase=phase,source_frames=next((c['source_frames'] for c in values if c and c['source_frames']),[]))
            for key in ('instructions','cache_misses','compute_s','mpi_s','calls','payload_bytes'):
                record[key]=[statistics.fmean(c[key][rank] if c else 0 for c in values) for rank in range(p)]
            components.append(record)
        result.append(dict(processes=p,repetitions=len(group),baseline_s=statistics.fmean(r['baseline_s'] for r in group),
            local_edge=group[0].get('local_edge'),iterations=group[0].get('iterations'),
            mean_region_s=statistics.fmean(r['mean_region_s'] for r in group),components=components,
            region_definition=group[0]['region_definition'],mpi_wall_definition=group[0].get('mpi_wall_definition','work_snapshot_span'),
            directories=[r['directory'] for r in group]))
    return result


def analyze_balance(runs,processes=None,threshold_pct=10.0):
    runs=aggregate_repetitions(runs);run=next((r for r in runs if r['processes']==processes),runs[-1] if processes is None else None)
    if run is None:raise ValueError('Requested balance scale is absent')
    entries=[]
    for component in run['components']:
        instructions=component['instructions'];times=component['compute_s'];mean=statistics.fmean(times)
        instruction_cv=cv(instructions);time_cv=cv(times)
        rates=[t/i for t,i in zip(times,instructions) if i>1e6];rate_cv=cv(rates) if rates else None
        reasons=[]
        if time_cv>threshold_pct:
            if instruction_cv>threshold_pct:reasons.append('measured instruction-work imbalance')
            if rate_cv is not None and rate_cv>threshold_pct:reasons.append('measured execution-cost variation beyond instruction work')
        fraction=mean/run['mean_region_s'];significant=fraction>=0.01
        entries.append(dict(phase=component['phase'],source_frames=component['source_frames'],
            exists=bool(reasons) and significant,significant=significant,compute_fraction=fraction,
            instruction_cv_pct=instruction_cv,compute_cv_pct=time_cv,unit_cost_cv_pct=rate_cv,
            mean_compute_s=mean,max_rank=max(range(len(times)),key=times.__getitem__),max_compute_s=max(times),
            rank_instructions=instructions,rank_compute_s=times,rank_mpi_s=component['mpi_s'],
            instructions_max_to_mean=max(instructions)/statistics.fmean(instructions) if sum(instructions) else None,
            excess_rank_time_s=sum(max(times)-t for t in times),explanations=reasons))
    entries.sort(key=lambda e:e['excess_rank_time_s'],reverse=True)
    return dict(kind='instruction_and_time_balance',exists=any(e['exists'] for e in entries),processes=run['processes'],
        threshold_cv_pct=threshold_pct,significant_compute_fraction=0.01,repetitions=run['repetitions'],entries=entries,
        scope='MPI-external compute regions ending at named MPI contexts; tail has no MPI context',
        limitation='Designed boundary work can explain imbalance; execution-cost variation does not by itself identify a hardware cause')


def analyze_scalability(runs,efficiency_threshold=0.9):
    runs=aggregate_repetitions(runs)
    if len(runs)<2:raise ValueError('Component scalability needs multiple scales')
    if len({r['region_definition'] for r in runs})!=1:raise ValueError('Mixed component measurement regions')
    if len({r['mpi_wall_definition'] for r in runs})!=1:raise ValueError('Mixed component MPI wall definitions')
    if any(r['local_edge'] is None or r['iterations'] is None for r in runs) or len({(r['local_edge'],r['iterations']) for r in runs})!=1:
        raise ValueError('Component weak scaling requires equal verified local size and iterations')
    base=runs[0];base_components={c['phase']:c for c in base['components']};points=[];issues=[]
    for run in runs:
        components=[]
        for current in run['components']:
            prior=base_components.get(current['phase']);c=statistics.fmean(current['compute_s']);m=statistics.fmean(current['mpi_s'])
            instructions=statistics.fmean(current['instructions']);misses=statistics.fmean(current['cache_misses'])
            previous_c=statistics.fmean(prior['compute_s']) if prior else 0
            previous_m=statistics.fmean(prior['mpi_s']) if prior else 0
            previous_i=statistics.fmean(prior['instructions']) if prior else 0
            work_ratio=instructions/previous_i if previous_i else None
            cost_increase=c-previous_c*work_ratio if work_ratio is not None else None
            components.append(dict(phase=current['phase'],source_frames=current['source_frames'],
                mean_compute_s=c,mean_mpi_s=m,mean_instructions=instructions,mean_cache_misses=misses,
                instruction_ratio=work_ratio,compute_increase_s=c-previous_c,mpi_increase_s=m-previous_m,
                work_adjusted_compute_increase_s=cost_increase,
                measured_unit_cost_ns=1e9*c/instructions if instructions else None,
                explanation='Positive work-adjusted compute growth is execution-cost evidence; MPI growth includes dependency waiting'))
        components.sort(key=lambda c:c['compute_increase_s']+c['mpi_increase_s'],reverse=True)
        efficiency=base['baseline_s']/run['baseline_s']
        previous=points[-1] if points else None
        interval_efficiency=previous['baseline_s']/run['baseline_s'] if previous else 1.0
        points.append(dict(processes=run['processes'],baseline_s=run['baseline_s'],efficiency=efficiency,
            interval_efficiency=interval_efficiency,components=components))
        if run is not base and efficiency<efficiency_threshold:
            issues.append(dict(scale_interval=[base['processes'],run['processes']],efficiency=efficiency,
                previous_scale_interval=[previous['processes'],run['processes']],interval_efficiency=interval_efficiency,
                interval_extra_wall_s=run['baseline_s']-previous['baseline_s'],
                extra_wall_s=run['baseline_s']-base['baseline_s'],components=components))
    return dict(kind='native_component_weak_scalability',exists=bool(issues),points=points,issues=issues,
        statistic='arithmetic mean across repetitions; per-rank component means',
        references=dict(total='unprofiled native loop',components='same native loop under low-overhead instrumentation, observer excluded'),
        limitation='Component increases are measured attribution evidence, not an exact decomposition of the baseline critical path; no hardware cause is asserted')


def validate_details(prediction,runs):
    forecasts={component['phase']:component for component in prediction.get('components',[])}
    if not forecasts:raise ValueError('Prediction has no component detail')
    reports=[]
    for run in runs:
        if run['processes']!=prediction['processes']:raise ValueError('Component validation process count differs')
        if run['region_definition']!=prediction['region_definition']:raise ValueError('Component validation region differs')
        if run.get('mpi_wall_definition','work_snapshot_span')!=prediction.get('mpi_wall_definition','work_snapshot_span'):
            raise ValueError('Component validation MPI wall definition differs')
        entries=[]
        for component in run['components']:
            expected=forecasts.get(component['phase'])
            if expected is None:raise ValueError('Unpredicted component: '+component['phase'])
            actual_c=statistics.fmean(component['compute_s']);actual_m=statistics.fmean(component['mpi_s'])
            relative=lambda estimate,actual:100*(estimate/actual-1) if actual else None
            actual_rank_compute=component['compute_s'];actual_rank_mpi=component['mpi_s']
            predicted_rank_compute=expected['rank_compute_s'];predicted_rank_mpi=expected['rank_communication_s']
            entries.append(dict(phase=component['phase'],source_frames=component['source_frames'],
                predicted_compute_s=expected['mean_compute_s'],actual_compute_s=actual_c,
                compute_error_pct=relative(expected['mean_compute_s'],actual_c),
                predicted_mpi_s=expected['mean_communication_s'],actual_mpi_s=actual_m,
                mpi_error_pct=relative(expected['mean_communication_s'],actual_m),
                rank_actual_compute_s=component['compute_s'],rank_actual_mpi_s=component['mpi_s'],
                rank_predicted_compute_s=expected['rank_compute_s'],rank_predicted_mpi_s=expected['rank_communication_s'],
                rank_compute_error_pct=[relative(a,b) for a,b in zip(predicted_rank_compute,actual_rank_compute)],
                rank_mpi_error_pct=[relative(a,b) for a,b in zip(predicted_rank_mpi,actual_rank_mpi)],
                actual_max_compute_s=max(actual_rank_compute),predicted_max_compute_s=max(predicted_rank_compute),
                actual_max_compute_rank=max(range(run['processes']),key=actual_rank_compute.__getitem__),
                predicted_max_compute_rank=max(range(run['processes']),key=predicted_rank_compute.__getitem__),
                actual_max_mpi_s=max(actual_rank_mpi),predicted_max_mpi_s=max(predicted_rank_mpi),
                actual_max_mpi_rank=max(range(run['processes']),key=actual_rank_mpi.__getitem__),
                predicted_max_mpi_rank=max(range(run['processes']),key=predicted_rank_mpi.__getitem__),
                rank_actual_instructions=component['instructions']))
        reports.append(dict(directory=run['directory'],components=entries))
    return dict(kind='per_component_prediction_validation',runs=reports,
                scope='Details are disclosed per component; aggregate 5% acceptance does not assert every small component meets 5%')
