"""Compare acquired profiles on a Slurm compute node, without refitting models.

The fixed-rate run is a reference, not ground truth. PFLW is an aggregated
stack histogram, not a timestamped execution trace. PMPI comparisons cover
the intercepted functions only and logical buffer bytes, not wire traffic.
"""
import argparse
import collections
import csv
import json
import math
import os
import pathlib
import statistics
import time

from perflow.analysis.profile import Symbolizer, library_map, read_samples
from run_case import save


def percent_difference(value, reference):
    return 100*(value/reference-1) if reference else None


def cv(values):
    mean = statistics.fmean(values)
    return 100*statistics.pstdev(values)/mean if mean else 0.0


def relative_addresses(frames, mappings, binary):
    result = []
    for pc in frames:
        mapping = next((m for m in mappings if m['executable'] and m['base']<=pc<m['end']
                        and pathlib.Path(m['name']).name==pathlib.Path(binary).name), None)
        if mapping:
            result.append(pc if mapping['base']<0x10000000 else pc-mapping['base'])
    return result


def timer_profile(directory, binary, ranks, first_rank=0, symbolizer=None):
    ranks_data = []
    addresses = set()
    raw = 0
    for rank in range(first_rank, first_rank + ranks):
        prefix = directory/f'perflow_mpi_rank_{rank}'
        entries = read_samples(prefix.with_suffix('.pflw'))
        mappings = library_map(prefix.with_suffix('.libmap'))
        if not mappings:
            raise ValueError('Empty library map')
        total = sum(weight for _,weight in entries)
        stats_path = prefix.with_suffix('.sampling.txt')
        if stats_path.exists():
            stats = dict(line.split('=',1) for line in stats_path.read_text().splitlines()
                         if '=' in line and not line.startswith('#'))
            if int(stats['weighted_samples'])!=total:
                raise ValueError('Timer sample weight mismatch')
            raw += int(stats['samples'])
        else:
            # Periodic mode records one count per delivered signal.
            raw += total
        converted = []
        mpi_mappings = [m for m in mappings if 'libmpi' in pathlib.Path(m['name']).name]
        for frames, weight in entries:
            app = relative_addresses(frames,mappings,binary)
            addresses.update(app)
            in_mpi = any(m['base']<=pc<m['end'] for pc in frames for m in mpi_mappings)
            converted.append((app,weight,in_mpi))
        ranks_data.append(converted)
    if symbolizer is None:
        symbolizer = Symbolizer()
    symbols = symbolizer.resolve(binary,addresses)
    functions = collections.Counter()
    contexts = collections.Counter()
    components = collections.Counter()
    rows = []
    for converted in ranks_data:
        per_rank = collections.Counter()
        for app,weight,in_mpi in converted:
            stack = [symbols[a]['function'] for a in app if symbols[a]['function']!='??']
            function = stack[0] if stack else '[unresolved application]'
            component = 'mpi_stack' if in_mpi else ('compute_stack' if stack else 'unresolved')
            functions[function] += weight
            per_rank[function] += weight
            components[component] += weight
            contexts[(component,tuple(stack))] += weight
        rows.append(per_rank)
    return dict(raw=raw,weighted=sum(functions.values()),functions=functions,contexts=contexts,
                components=components,rows=rows,
                pflw_bytes=sum(p.stat().st_size for p in directory.glob('*.pflw')),
                exported_bytes=sum(p.stat().st_size for p in directory.iterdir() if p.is_file()))


def timer_comparison(fixed, adaptive, fixed_run, adaptive_run):
    ft = fixed['weighted']
    at = adaptive['weighted']
    functions = set(fixed['functions'])|set(adaptive['functions'])
    major = [f for f,n in fixed['functions'].items() if n/ft>=.01]
    top = [f for f,_ in fixed['functions'].most_common(10)]
    atop = [f for f,_ in adaptive['functions'].most_common(len(top))]
    reference_contexts = set(fixed['contexts'])
    missing = reference_contexts-set(adaptive['contexts'])
    major_rows = []
    for function in sorted(major,key=lambda f:fixed['functions'][f],reverse=True):
        reference_share = fixed['functions'][function]/ft
        adaptive_share = adaptive['functions'][function]/at
        reference_cv = cv([row.get(function,0) for row in fixed['rows']])
        adaptive_cv = cv([row.get(function,0) for row in adaptive['rows']])
        major_rows.append(dict(function=function,fixed_share_pct=100*reference_share,
            adaptive_share_pct=100*adaptive_share,share_difference_pp=100*(adaptive_share-reference_share),
            fixed_rank_occupancy_cv_pct=reference_cv,adaptive_rank_occupancy_cv_pct=adaptive_cv,
            balance_label_changed_at_cv10=(reference_cv>10)!=(adaptive_cv>10)))
    components = []
    for component in ('compute_stack','mpi_stack','unresolved'):
        fs = fixed['components'][component]/ft
        ads = adaptive['components'][component]/at
        fs_time = fs*fixed_run['application_s']
        ad_time = ads*adaptive_run['application_s']
        components.append(dict(component=component,fixed_share_pct=100*fs,adaptive_share_pct=100*ads,
            share_difference_pp=100*(ads-fs),fixed_native_scaled_mean_rank_s=fs_time,
            adaptive_native_scaled_mean_rank_s=ad_time,estimate_difference_pct=percent_difference(ad_time,fs_time)))
    return dict(fixed_raw_samples=fixed['raw'],adaptive_raw_samples=adaptive['raw'],
        raw_sample_reduction_pct=100*(1-adaptive['raw']/fixed['raw']),
        raw_sample_rate_reduction_pct=100*(1-(adaptive['raw']/adaptive_run['application_s'])/(fixed['raw']/fixed_run['application_s'])),
        fixed_weighted_samples=ft,adaptive_weighted_samples=at,
        pflw_size_reduction_pct=100*(1-adaptive['pflw_bytes']/fixed['pflw_bytes']),
        function_distribution_tv_pct=50*sum(abs(fixed['functions'][f]/ft-adaptive['functions'][f]/at) for f in functions),
        top10_overlap=len(set(top)&set(atop)),top10_reference_count=len(top),
        fixed_top10=top,adaptive_top10=atop,
        reference_function_contexts=len(reference_contexts),adaptive_function_contexts=len(adaptive['contexts']),
        absent_reference_contexts=len(missing),
        absent_reference_context_weight_pct=100*sum(fixed['contexts'][c] for c in missing)/ft,
        major_functions=major_rows,components=components,
        fixed_total_rank_weight_cv_pct=cv([sum(row.values()) for row in fixed['rows']]),
        adaptive_total_rank_weight_cv_pct=cv([sum(row.values()) for row in adaptive['rows']]),
        chronology_available=False,
        interpretation='Independent executions; differences include runtime variability, finite sampling and periodic aliasing. Contexts use symbolized application functions, not instruction addresses. Native-scaled component occupancy is a sensitivity estimate, not a rerun of the accepted prediction model.')


def comm_profile(directory, binary, ranks):
    functions = {}
    contexts = {}
    edges = collections.Counter()
    total_records = 0
    dropped = 0
    sampled = 0
    halvings = 0
    adaptive_flags = set()
    for rank in range(ranks):
        prefix = directory/f'perflow_comm_rank_{rank}'
        path = prefix.with_suffix('.ctx.txt')
        mappings = library_map(prefix.with_suffix('.libmap'))
        text = path.read_text()
        rank_sampled = 0
        rank_contexts = {}
        for line in text.splitlines():
            if line.startswith('# contexts:'):
                dropped += int(line.split('dropped_records:')[1].strip())
            if line.startswith('# config:'):
                if 'context=full' not in line:
                    raise ValueError('Use full context consistently for this comparison')
                adaptive_flags.add(line.split('adaptive=')[1].split()[0])
            if not line or line.startswith('#'):
                continue
            fields = line.split()
            ident = int(fields[0])
            function = fields[1]
            calls = int(fields[2])
            nsampled = int(fields[3])
            est_calls = float(fields[4])
            est_time = float(fields[9])
            est_bytes = float(fields[12])
            depth = int(fields[13])
            if len(fields)!=14+depth:
                raise ValueError('Invalid context record depth')
            stack = relative_addresses([int(a,16) for a in fields[14:]],mappings,binary)
            key = (rank,function,tuple(stack))
            if key in contexts:
                raise ValueError('Normalized contexts collided')
            contexts[key] = dict(calls=calls,sampled=nsampled,bytes=est_bytes,time=est_time)
            rank_contexts[ident] = dict(function=function,sampled=nsampled)
            values = functions.setdefault(function,dict(calls=0,sampled=0,est_calls=0.,bytes=0.,time=0.))
            for name,value in (('calls',calls),('sampled',nsampled),('est_calls',est_calls),('bytes',est_bytes),('time',est_time)):
                values[name] += value
            sampled += nsampled
            rank_sampled += nsampled
            halvings += int(fields[6])
        csv_path = prefix.with_suffix('.samples.csv')
        rank_records = 0
        context_records = collections.Counter()
        if csv_path.exists():
            with csv_path.open(newline='') as file:
                for entry in csv.DictReader(file):
                    ident = int(entry['ctx'])
                    if ident not in rank_contexts or entry['func']!=rank_contexts[ident]['function']:
                        raise ValueError('CSV context mismatch')
                    probability = float(entry['prob'])
                    if not 0<probability<=1:
                        raise ValueError('Invalid sample probability')
                    context_records[ident] += 1
                    rank_records += 1
                    if entry['func'] in ('MPI_Send','MPI_Recv','MPI_Isend','MPI_Irecv','MPI_Sendrecv') and int(entry['peer'])>=0:
                        edges[(rank,entry['func'],int(entry['peer']))] += int(entry['bytes'])
        if rank_records!=rank_sampled:
            raise ValueError('Recorded samples were dropped; compare summaries separately')
        if any(context_records[ident]!=context['sampled'] for ident,context in rank_contexts.items()):
            raise ValueError('Context sampled count mismatch')
        total_records += rank_records
    totals = {field:sum(v[field] for v in functions.values()) for field in ('calls','sampled','est_calls','bytes','time')}
    return dict(functions=functions,contexts=contexts,edges=edges,totals=totals,
        records=total_records,dropped=dropped,halvings=halvings,adaptive_flags=sorted(adaptive_flags),
        csv_bytes=sum(p.stat().st_size for p in directory.glob('*.samples.csv')))


def comm_comparison(fixed, adaptive):
    if fixed['records']!=fixed['totals']['calls'] or fixed['dropped'] or fixed['adaptive_flags']!=['0']:
        raise ValueError('The PMPI reference is not full recording')
    if adaptive['adaptive_flags']!=['1']:
        raise ValueError('PMPI adaptation disabled')
    functions = []
    for function,reference in sorted(fixed['functions'].items()):
        observed = adaptive['functions'].get(function,dict(calls=0,sampled=0,est_calls=0,bytes=0,time=0))
        functions.append(dict(function=function,reference=reference,adaptive=observed,
            exact_calls_difference_pct=percent_difference(observed['calls'],reference['calls']),
            weighted_calls_difference_pct=percent_difference(observed['est_calls'],reference['calls']),
            weighted_bytes_difference_pct=percent_difference(observed['bytes'],reference['bytes']),
            estimated_mpi_time_difference_pct=percent_difference(observed['time'],reference['time']),
            recorded_call_reduction_pct=100*(1-observed['sampled']/reference['calls'])))
    ref_contexts = set(fixed['contexts'])
    recorded_contexts = {key for key,value in adaptive['contexts'].items() if value['sampled']}
    missing = ref_contexts-recorded_contexts
    missing_edges = set(fixed['edges'])-set(adaptive['edges'])
    reference_bytes = fixed['totals']['bytes']
    ref_calls = fixed['totals']['calls']
    return dict(fixed_totals=fixed['totals'],adaptive_totals=adaptive['totals'],
        raw_record_reduction_pct=100*(1-adaptive['records']/fixed['records']),
        csv_size_reduction_pct=100*(1-adaptive['csv_bytes']/fixed['csv_bytes']),
        exact_calls_difference_pct=percent_difference(adaptive['totals']['calls'],ref_calls),
        weighted_calls_difference_pct=percent_difference(adaptive['totals']['est_calls'],ref_calls),
        weighted_bytes_difference_pct=percent_difference(adaptive['totals']['bytes'],reference_bytes),
        estimated_mpi_time_difference_pct=percent_difference(adaptive['totals']['time'],fixed['totals']['time']),
        fixed_rank_contexts=len(ref_contexts),adaptive_rank_contexts=len(adaptive['contexts']),
        absent_recorded_rank_contexts=len(missing),
        absent_context_reference_call_mass_pct=100*sum(fixed['contexts'][c]['calls'] for c in missing)/ref_calls,
        absent_context_reference_byte_mass_pct=100*sum(fixed['contexts'][c]['bytes'] for c in missing)/reference_bytes if reference_bytes else 0,
        fixed_rank_peer_function_edges=len(fixed['edges']),missing_rank_peer_function_edges=len(missing_edges),
        absent_edge_reference_byte_mass_pct=100*sum(fixed['edges'][e] for e in missing_edges)/sum(fixed['edges'].values()) if fixed['edges'] else 0,
        probability_halvings=adaptive['halvings'],dropped_records=adaptive['dropped'],functions=functions,
        complete_intercepted_event_sequence_preserved=adaptive['records']==adaptive['totals']['calls'] and not adaptive['dropped'],
        interpretation='Exact calls remain counted on unsampled invocations. Bytes and sampled-call durations are inverse-probability estimates. Independent-run MPI timings include waiting, workload variation and sampler interference; their difference is not a prediction error. CSV lacks request IDs, so even full recording is not a complete causal ground truth. Missing events prevent exact reconstruction of the full intercepted sequence.')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('result_directory')
    args = parser.parse_args()
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Run trace analysis through Slurm')
    directory = pathlib.Path(args.result_directory).resolve()
    if (directory/'comparison.json').exists():
        raise ValueError('Refusing to replace an existing comparison')
    protocol = json.loads((directory/'protocol.json').read_text())
    runs = json.loads((directory/'runs.json').read_text())['runs']
    binary = protocol['binary']
    ranks = protocol['configuration']['processes']
    started = time.perf_counter()
    fixed = timer_profile(directory/'timer-fixed/samples',binary,ranks)
    adaptive = timer_profile(directory/'timer-adaptive/samples',binary,ranks)
    timer = timer_comparison(fixed,adaptive,runs['timer-fixed'],runs['timer-adaptive'])
    del fixed,adaptive
    fixed = comm_profile(directory/'comm-fixed/samples',binary,ranks)
    adaptive = comm_profile(directory/'comm-adaptive/samples',binary,ranks)
    comm = comm_comparison(fixed,adaptive)
    result = dict(case=protocol['case'],configuration=protocol['configuration'],directory=str(directory),
        sampling_settings={mode:runs[mode]['settings'] for mode in ('timer-fixed','timer-adaptive','comm-fixed','comm-adaptive')},
        timings={mode:{key:value for key,value in data.items() if key in
            ('application_s','launch_wall_s','application_overhead_pct','launch_overhead_pct')} for mode,data in runs.items()},
        timer=timer,communication=comm,analysis_wall_s=time.perf_counter()-started,paired_repetitions=1,
        prediction_holdout_revalidated=False,scalability_curve_revalidated=False,
        limitations=['One execution per measured mode; this is an exploratory comparison, not a statistical guarantee.',
          'No new prediction fitting or accepted-model modification.',
          'These single/multinode configurations change problem sizes and cannot form a controlled strong/weak scalability curve.',
          'PFLW contains aggregate weighted stacks, so phase order, event timing and instruction work are not validated here.',
          'Sparse sampling cannot preserve every transient anomaly or full communication dependency chain.'])
    save(directory/'comparison.json',result)
    print(json.dumps(dict(case=result['case'],timer_sample_reduction_pct=timer['raw_sample_reduction_pct'],
        timer_function_tv_pct=timer['function_distribution_tv_pct'],timer_top10_overlap=timer['top10_overlap'],
        comm_record_reduction_pct=comm['raw_record_reduction_pct'],comm_bytes_difference_pct=comm['weighted_bytes_difference_pct'],
        comm_sequence_complete=comm['complete_intercepted_event_sequence_preserved'])),flush=True)


if __name__ == '__main__':
    main()
