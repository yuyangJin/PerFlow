"""Time-share sensitivity on already acquired LULESH profiles; no new run.

Compare actual fixed/adaptive weighted histograms, and separately compare
the fixed reference to its offline replay. Per-millisecond grid occupancy
is another reconstruction convention, reported separately from PFLW shares.
"""
import collections
import csv
import json
import os
import pathlib
import shutil
import subprocess
import sys

from analyze_timeline import stack_hash
from compare_traces import relative_addresses, timer_profile
from perflow.analysis.profile import Symbolizer, library_map, read_samples
from run_case import digest, save


def compare(reference, observed):
    total_ref = sum(reference.values())
    total_observed = sum(observed.values())
    if not total_ref or not total_observed:
        raise ValueError('Empty time-share distribution')
    rows = []
    for key in sorted(set(reference)|set(observed), key=lambda k:reference[k], reverse=True):
        reference_pct = 100*reference[key]/total_ref
        observed_pct = 100*observed[key]/total_observed
        rows.append(dict(name=key,fixed_share_pct=reference_pct,compared_share_pct=observed_pct,
            difference_pp=observed_pct-reference_pct,
            relative_difference_pct=100*(observed_pct/reference_pct-1) if reference_pct else None))
    major = [row for row in rows if row['fixed_share_pct']>=1]
    top = [key for key,_ in reference.most_common(10)]
    observed_top = [key for key,_ in observed.most_common(len(top))]
    return dict(fixed_total_weight=total_ref,compared_total_weight=total_observed,
        distribution_tv_pct=.5*sum(abs(row['difference_pp']) for row in rows),
        max_major_function_absolute_difference_pp=max((abs(row['difference_pp']) for row in major),default=0),
        major_function_count=len(major),top10_overlap=len(set(top)&set(observed_top)),
        reference_top10_count=len(top),rows=rows)


def summarize_four(manifest_path, out):
    """Reuse validated weighted-profile analyses; do not rerun MPI programs."""
    manifest_path = pathlib.Path(manifest_path).resolve()
    manifest = json.loads(manifest_path.read_text())
    expected = {'lulesh-single','amss-single','lulesh-multi','amss-multi'}
    if set(manifest)!=expected:
        raise ValueError('Provide exactly the four application configurations')
    out.mkdir(parents=True,exist_ok=False)
    cases = []
    for case_name, source_name in manifest.items():
        source = pathlib.Path(source_name).resolve()
        source_result = json.loads((source/'comparison.json').read_text())
        source_protocol = json.loads((source/'protocol.json').read_text())
        if source_result['case']!=case_name or source_result['paired_repetitions']!=1:
            raise ValueError('Wrong source analysis')
        timer = source_result['timer']
        components = timer['components']
        if any(abs(sum(row[key] for row in components)-100)>1e-7
               for key in ('fixed_share_pct','adaptive_share_pct')):
            raise ValueError('Component shares must sum to 100%')
        functions = []
        for row in timer['major_functions']:
            functions.append(dict(function=row['function'],fixed_share_pct=row['fixed_share_pct'],
                adaptive_share_pct=row['adaptive_share_pct'],difference_pp=row['share_difference_pp'],
                relative_difference_pct=100*row['share_difference_pp']/row['fixed_share_pct']))
        largest = max(functions,key=lambda row:abs(row['difference_pp']))
        cases.append(dict(case=case_name,configuration=source_result['configuration'],source_directory=str(source),
            source_analysis_sha256=digest(source/'comparison.json'),
            source_protocol_sha256=digest(source/'protocol.json'),
            transport_environment=source_protocol.get('transport_environment',{}),
            fixed_settings=source_result['sampling_settings']['timer-fixed'],
            adaptive_settings=source_result['sampling_settings']['timer-adaptive'],
            components=components,major_functions=functions,largest_major_function_difference=largest,
            function_distribution_tv_pct=timer['function_distribution_tv_pct'],
            fixed_raw_samples=timer['fixed_raw_samples'],adaptive_raw_samples=timer['adaptive_raw_samples'],
            major_function_count=len(functions),top10_overlap=timer['top10_overlap'],
            timings={mode:data for mode,data in source_result['timings'].items() if mode.startswith('timer-')}))
        with (out/(case_name+'-functions.csv')).open('w',newline='') as file:
            writer = csv.DictWriter(file,fieldnames=['function','fixed_share_pct','adaptive_share_pct','difference_pp','relative_difference_pct'])
            writer.writeheader()
            writer.writerows(functions)
    result = dict(comparison='Actual online fixed1000Hz vs actual online adaptive weighted occupancy, four unchanged configurations.',
        definition='Function time share = attributed inverse-rate sample weights / total weights. MPI-stack occupancy includes waiting. Difference unit is percentage points.',
        cases=cases,paired_repetitions=1,new_workloads_executed=False,
        offline_replay_used=False,
        limitations=['Existing validated profile analyses are reused with their exact parameters and provenance.',
            'Independent executions and fixed sampler perturbation both affect observed distributions; differences do not isolate intrinsic adaptive sampling loss.',
            'One run per measured mode; no uncertainty bounds or guarantee of statistical representativeness.',
            'MPI-stack occupancy includes wait and local MPI work, not pure network transfer.',
            'Function TV compares the full distribution; exported function tables cover reference share>=1%.',
            'Single- and multi-node inputs differ and do not define a controlled scalability curve.'])
    save(out/'four-configurations.json',result)
    shutil.copy2(manifest_path,out/'inputs.json')
    shutil.copy2(__file__,out/'analysis-source.py')
    subprocess.run(['scontrol','write','batch_script',os.environ['SLURM_JOB_ID'],str(out/'submitted.sbatch')],check=True)
    print(json.dumps([dict(case=row['case'],components=row['components'],function_tv_pct=row['function_distribution_tv_pct'],
        largest_function_difference=row['largest_major_function_difference']) for row in cases],indent=2),flush=True)


def main():
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Run analysis through Slurm')
    if sys.argv[1]=='--four-configurations':
        summarize_four(sys.argv[2],pathlib.Path(sys.argv[3]).resolve())
        return
    source = pathlib.Path(sys.argv[1]).resolve()
    out = pathlib.Path(sys.argv[2]).resolve()
    out.mkdir(parents=True,exist_ok=False)
    protocol = json.loads((source/'protocol.json').read_text())
    runs = json.loads((source/'runs.json').read_text())
    binary = protocol['binary']
    ranks = protocol['configuration']['processes']
    fixed = timer_profile(source/'fixed/samples',binary,ranks)
    actual = timer_profile(source/'adaptive/samples',binary,ranks)
    replay_functions = collections.Counter()
    replay_components = collections.Counter()
    grid_fixed = collections.Counter()
    grid_replay = collections.Counter()
    symbolizer = Symbolizer()
    replay_raw = 0
    evidence = []
    for rank in range(ranks):
        prefix = source/'fixed/samples'/f'perflow_mpi_rank_{rank}'
        entries = read_samples(prefix.with_suffix('.pflw'))
        mappings = library_map(prefix.with_suffix('.libmap'))
        addresses = {address for frames,_ in entries for address in relative_addresses(frames,mappings,binary)}
        symbols = symbolizer.resolve(binary,addresses)
        labels = {}
        for frames,_ in entries:
            functions = [symbols[a]['function'] for a in relative_addresses(frames,mappings,binary) if symbols[a]['function']!='??']
            in_mpi = any('libmpi' in pathlib.Path(m['name']).name and m['base']<=pc<m['end'] for pc in frames for m in mappings)
            function = functions[0] if functions else '[unresolved application]'
            component = 'mpi_stack' if in_mpi else ('compute_stack' if functions else 'unresolved')
            key = stack_hash(frames)
            if key in labels and labels[key]!=(function,component):
                raise ValueError('Hash collision')
            labels[key] = function,component
        replay_path = source/f'replayed-rank-{rank}.csv'
        with replay_path.open() as file:
            for row in csv.DictReader(file):
                function,component = labels[int(row['stack_hash'])]
                weight = int(row['weight'])
                if weight != 1<<int(row['level']):
                    raise ValueError('Invalid inverse-rate weight')
                replay_functions[function] += weight
                replay_components[component] += weight
                replay_raw += 1
        with (source/f'grid-rank-{rank}.csv').open() as file:
            for row in csv.DictReader(file):
                grid_fixed[row['fixed_function']] += 1
                grid_replay[row['replayed_function']] += 1
        for path in (prefix.with_suffix('.pflw'),source/'adaptive/samples'/f'perflow_mpi_rank_{rank}.pflw',replay_path):
            evidence.append(dict(path=str(path),sha256=digest(path)))
    for profile in (fixed,actual):
        if sum(profile['components'].values())!=sum(profile['functions'].values()):
            raise ValueError('Component totals do not conserve sample weight')
    if sum(replay_components.values())!=sum(replay_functions.values()):
        raise ValueError('Replay component totals disagree')
    result = dict(case=protocol['case'],configuration=protocol['configuration'],source_directory=str(source),
        definition='Time share = sum of inverse-rate sample weights attributed to a function / sum of all weights. Changes are percentage points. These are statistical occupancy estimates, not instrumented exact function durations.',
        actual_online=dict(functions=compare(fixed['functions'],actual['functions']),components=compare(fixed['components'],actual['components']),
            fixed_raw_samples=fixed['raw'],adaptive_raw_samples=actual['raw']),
        same_trace_offline_replay=dict(functions=compare(fixed['functions'],replay_functions),components=compare(fixed['components'],replay_components),
            fixed_raw_samples=fixed['raw'],replayed_raw_samples=replay_raw),
        previous_value_hold_grid_occupancy=dict(functions=compare(grid_fixed,grid_replay),
            interpretation='Time shares counted from the same comparable 1ms cells used in the prior 66.06% pointwise comparison; no inverse-rate reweighting is applied to these already uniform grid cells.'),
        timings={mode:{key:value for key,value in data.items() if key in ('application_s','application_overhead_pct','launch_wall_s')} for mode,data in runs.items()},
        input_evidence=evidence,
        limitations=['One measured execution per mode, with diagnostic timestamps enabled.',
            'Independent actual executions contain sampler-induced slowdown and natural MPI behavior variation. Fixed1000Hz is a reference, not ground truth.',
            'Offline replay has a different sample density from actual online adaptive sampling and is a separate comparison.',
            'Aggregate similarity does not validate per-rank balance, rare transient detection, dependency order or prediction holdout accuracy.',
            'MPI-stack occupancy includes waiting and local MPI work; it is not isolated network transfer time.'])
    save(out/'time-shares.json',result)
    for name,comparison in (('actual_online',result['actual_online']),('same_trace_offline_replay',result['same_trace_offline_replay']),('previous_value_hold_grid_occupancy',result['previous_value_hold_grid_occupancy'])):
        with (out/(name+'-functions.csv')).open('w',newline='') as file:
            writer = csv.DictWriter(file,fieldnames=['name','fixed_share_pct','compared_share_pct','difference_pp','relative_difference_pct'])
            writer.writeheader()
            writer.writerows(comparison['functions']['rows'])
    shutil.copy2(__file__,out/'analysis-source.py')
    subprocess.run(['scontrol','write','batch_script',os.environ['SLURM_JOB_ID'],str(out/'submitted.sbatch')],check=True)
    print(json.dumps(dict(result_directory=str(out),
        actual_function_tv_pct=result['actual_online']['functions']['distribution_tv_pct'],
        actual_max_major_function_difference_pp=result['actual_online']['functions']['max_major_function_absolute_difference_pp'],
        actual_components=result['actual_online']['components']['rows'],
        same_trace_replay_function_tv_pct=result['same_trace_offline_replay']['functions']['distribution_tv_pct'],
        grid_occupancy_function_tv_pct=result['previous_value_hold_grid_occupancy']['functions']['distribution_tv_pct']),indent=2),flush=True)


if __name__=='__main__':
    main()
