"""Fraction of 1-ms rank-time cells reconstructed with a different function.

Both reconstructions use the same fixed-rate execution, avoiding independent
MPI run phase drift. The comparison cannot measure activity missed by the
1000-Hz reference itself and does not claim to be an online adaptive run.
"""
import bisect
import collections
import csv
import json
import os
import pathlib
import statistics
import struct
import subprocess
import sys

from perflow.analysis.profile import Symbolizer,library_map,read_samples
from compare_traces import relative_addresses
from run_case import save


def stack_hash(frames):
    mask = (1<<64)-1
    value = ((14695981039346656037 ^ len(frames))*1099511628211)&mask
    for byte in struct.pack('<'+'Q'*len(frames),*frames):
        value = ((value^byte)*1099511628211)&mask
    return value


def read_timeline(path):
    with path.open() as file:
        metadata = dict(item.split('=') for item in next(file).strip('# \n').split())
        data = [{key:int(value) for key,value in row.items()} for row in csv.DictReader(file)]
    if int(metadata['dropped']) or len(data)!=int(metadata['recorded']) or not data:
        raise ValueError('Incomplete timeline')
    if any(b['time_ns']<=a['time_ns'] for a,b in zip(data,data[1:])):
        raise ValueError('Timeline timestamps must increase')
    return metadata,data


def main():
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Run analysis through Slurm')
    out = pathlib.Path(sys.argv[1])
    protocol = json.loads((out/'protocol.json').read_text())
    binary = protocol['binary']
    symbolizer = Symbolizer()
    rows = []
    confusion = collections.Counter()
    compared = functions_diff = components_diff = states_diff = 0
    all_grid = unknown = ref_raw = kept_raw = 0
    actual_raw = 0
    for rank in range(8):
        prefix = out/'fixed/samples'/f'perflow_mpi_rank_{rank}'
        entries = read_samples(prefix.with_suffix('.pflw'))
        mappings = library_map(prefix.with_suffix('.libmap'))
        addresses = {address for frames,_ in entries for address in relative_addresses(frames,mappings,binary)}
        symbols = symbolizer.resolve(binary,addresses)
        labels = {}
        for frames,weight in entries:
            app = relative_addresses(frames,mappings,binary)
            functions = [symbols[a]['function'] for a in app if symbols[a]['function']!='??']
            in_mpi = any('libmpi' in pathlib.Path(m['name']).name and m['base']<=pc<m['end'] for pc in frames for m in mappings)
            label = (functions[0] if functions else '[unresolved]', 'MPI' if in_mpi else 'compute')
            key = stack_hash(frames)
            if key in labels and labels[key]!=label:
                raise ValueError('Stack hash collision')
            labels[key] = label
        metadata,reference = read_timeline(prefix.with_suffix('.timeline.csv'))
        if len(reference)!=sum(weight for _,weight in entries):
            raise ValueError('Fixed histogram and timestamp count disagree')
        if any(item['stack_hash'] not in labels for item in reference):
            raise ValueError('Timestamped stack missing from histogram')
        replay_path = out/f'replayed-rank-{rank}.csv'
        with (out/f'replay-rank-{rank}.log').open('w') as log:
            subprocess.run([str(out/'replay-timer'),str(prefix.with_suffix('.timeline.csv')),str(replay_path),str(rank)],stdout=log,check=True)
        with replay_path.open() as file:
            replay = [{key:int(value) for key,value in item.items()} for item in csv.DictReader(file)]
        reference_pairs = {(item['time_ns'],item['stack_hash']) for item in reference}
        if any((item['time_ns'],item['stack_hash']) not in reference_pairs for item in replay):
            raise ValueError('Replayed observations must be a strict subset of the reference')
        if any(item['weight']!=1<<item['level'] for item in replay):
            raise ValueError('Invalid adaptive weight')
        _,actual = read_timeline(out/'adaptive/samples'/f'perflow_mpi_rank_{rank}.timeline.csv')
        actual_raw += len(actual)
        rt = [item['time_ns'] for item in reference]
        at = [item['time_ns'] for item in replay]
        start = ((max(rt[0],at[0])+999999)//1000000)*1000000
        stop = rt[-1]
        rank_compared = rank_fd = rank_cd = rank_sd = rank_unknown = rank_all = 0
        ages = []
        grid_path = out/f'grid-rank-{rank}.csv'
        with grid_path.open('w',newline='') as file:
            writer = csv.writer(file)
            writer.writerow(['time_ns','fixed_function','replayed_function','fixed_component','replayed_component','function_mismatch','state_mismatch','replayed_age_ns'])
            for t in range(start,stop+1,1000000):
                r = reference[bisect.bisect_right(rt,t)-1]
                a = replay[bisect.bisect_right(at,t)-1]
                rf,rc = labels[r['stack_hash']]
                af,ac = labels[a['stack_hash']]
                rank_all += 1
                if '[unresolved]' in (rf,af):
                    rank_unknown += 1
                    continue
                fd = rf!=af
                cd = rc!=ac
                rank_fd += int(fd)
                rank_cd += int(cd)
                rank_sd += int(fd or cd)
                rank_compared += 1
                ages.append(t-a['time_ns'])
                if fd:
                    confusion[(rf,af)] += 1
                writer.writerow([t,rf,af,rc,ac,int(fd),int(fd or cd),t-a['time_ns']])
        if not rank_compared:
            raise ValueError('No comparable rank-time cells')
        levels = collections.Counter(item['level'] for item in replay)
        rows.append(dict(rank=rank,reference_samples=len(reference),replayed_samples=len(replay),actual_adaptive_samples=len(actual),
            grid_cells=rank_all,comparable_cells=rank_compared,unknown_cells=rank_unknown,
            function_mismatch_cells=rank_fd,function_mismatch_pct=100*rank_fd/rank_compared,
            component_mismatch_cells=rank_cd,component_mismatch_pct=100*rank_cd/rank_compared,
            joint_state_mismatch_cells=rank_sd,joint_state_mismatch_pct=100*rank_sd/rank_compared,
            mean_reconstruction_age_ms=statistics.fmean(ages)/1e6,max_reconstruction_age_ms=max(ages)/1e6,
            level_samples=dict(levels),max_deadline_quantization_ms=max(item['deadline_lateness_ns'] for item in replay)/1e6,
            covered_start_s=start/1e9,covered_stop_s=stop/1e9))
        ref_raw += len(reference)
        kept_raw += len(replay)
        all_grid += rank_all
        unknown += rank_unknown
        compared += rank_compared
        functions_diff += rank_fd
        components_diff += rank_cd
        states_diff += rank_sd
    result = dict(case='LULESH 8 ranks, -s 30 -i 300',grid_ms=1,ranks=rows,
        reference_samples=ref_raw,replayed_samples=kept_raw,actual_separate_run_adaptive_samples=actual_raw,
        replay_sample_reduction_pct=100*(1-kept_raw/ref_raw),all_grid_cells=all_grid,unknown_cells=unknown,
        comparable_rank_time_cells=compared,function_mismatch_cells=functions_diff,
        function_mismatch_pct=100*functions_diff/compared,component_mismatch_pct=100*components_diff/compared,
        joint_function_component_mismatch_pct=100*states_diff/compared,
        top_function_mismatches=[dict(fixed_function=rf,replayed_function=af,rank_time_cells=n) for (rf,af),n in confusion.most_common(15)],
        definition='1ms grid per rank; compare the innermost resolved application function using previous-sample hold for the full reference and its adaptively replayed subset. Pool all eligible rank-time cells.',
        controller='Production adaptive_timer.h; 1000Hz base, jitter .1, window64, stable1, .35/.65, min125Hz, novel4, budget2%, signalcost2000ns, seed17+rank.',
        actual_online_adaptive_timeline_compared_pointwise=False,
        limitations=['Offline controller replay on one shared reference execution, not an online adaptive-vs-fixed ground-truth accuracy percentage.',
            'Replay deadlines snap to observed reference points; quantization is reported per rank.',
            '1000Hz sampling misses sub-millisecond execution and can itself perturb MPI/application behavior.',
            'Diagnostic timestamps add overhead. This run does not replace the four production-entry overhead measurements.',
            'A held sample is a reconstruction convention; the original aggregate PFLW format has no such per-millisecond guarantee.',
            'Actual independent adaptive timestamps are preserved; they are not compared at equal wall times because program progress differs.'])
    save(out/'timeline-comparison.json',result)
    print(json.dumps({key:value for key,value in result.items() if key not in ('ranks','top_function_mismatches')},indent=2),flush=True)


if __name__=='__main__':
    main()
