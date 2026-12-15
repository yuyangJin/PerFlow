"""Baseline scaling diagnostics and explicitly separate component evidence."""
import hashlib
import json
import pathlib
import re
import statistics


def load_runs(directories,allow_repetitions=False):
    runs=[]; seen=set();timing_definition=None
    for directory in directories:
        directory=pathlib.Path(directory); summary=json.loads((directory/'summary.json').read_text())
        paths=list((directory/'samples').glob('perflow_comm_rank_*.work.json'))
        rows=[json.loads(p.read_text()) for p in paths]; p=summary['ranks']
        if p in seen and not allow_repetitions: raise ValueError('Duplicate scaling process count')
        seen.add(p)
        if len(rows)!=p or {r['rank'] for r in rows}!=set(range(p)): raise ValueError('Incomplete scaling rank set')
        if not all(r['valid'] and r['coverage']>=0.99 for r in rows): raise ValueError('Invalid scaling hardware counters')
        definitions={(r.get('region_definition','mpi_init_finalize'),r.get('mpi_wall_definition','work_snapshot_span')) for r in rows}
        if len(definitions)!=1:raise ValueError('Mixed scaling measurement definitions across ranks')
        definition=next(iter(definitions))
        if timing_definition is None:timing_definition=definition
        if timing_definition!=definition:raise ValueError('Mixed scaling measurement definitions across runs')
        log=(directory/'baseline.log').read_text()
        edge=re.search(r'Problem size\s*=\s*(\d+)',log); iterations=re.search(r'Iteration count\s*=\s*(\d+)',log)
        runs.append(dict(directory=str(directory.resolve()),processes=p,baseline_s=summary['baseline_s'],
            region_definition=definition[0],mpi_wall_definition=definition[1],
            sample_overhead_pct=summary['overhead_pct'],local_edge=int(edge[1]) if edge else None,
            iterations=int(iterations[1]) if iterations else None,
            mean_compute_s=statistics.fmean(r['compute']['wall_s'] for r in rows),
            mean_mpi_s=statistics.fmean(r['communication']['wall_s'] for r in rows),
            mean_instructions=statistics.fmean(r['compute']['instructions'] for r in rows),
            max_instructions=max(r['compute']['instructions'] for r in rows),rows=sorted(rows,key=lambda r:r['rank']),
            provenance=[dict(path=str(path.resolve()),sha256=hashlib.sha256(path.read_bytes()).hexdigest()) for path in paths]))
    return sorted(runs,key=lambda r:r['processes'])


def analyze(runs,weak=True,efficiency_threshold=0.9):
    if len(runs)<2: raise ValueError('Scalability needs at least two distinct scales')
    if len({r['processes'] for r in runs})!=len(runs):raise ValueError('Scalability requires distinct scales; aggregate repetitions explicitly')
    if weak and (None in {r['local_edge'] for r in runs} or len({(r['local_edge'],r['iterations']) for r in runs})!=1):
        raise ValueError('Weak scaling requires equal verified local problem size and iterations')
    if not weak:
        volumes=[r['processes']*r['local_edge']**3 if r['local_edge'] else None for r in runs]
        if None in volumes or len(set(volumes))!=1: raise ValueError('Strong scaling requires verified equal total problem size')
    base=runs[0]; points=[]; issues=[]
    for run in runs:
        ratio=1 if weak else base['processes']/run['processes']
        ideal=base['baseline_s']*ratio; efficiency=ideal/run['baseline_s']
        point=dict(processes=run['processes'],baseline_s=run['baseline_s'],ideal_s=ideal,efficiency=efficiency,
                   excess_wall_s=run['baseline_s']-ideal,
                   extra_core_s=(run['baseline_s']-ideal)*run['processes'],
                   component_evidence=dict(compute_delta_s=run['mean_compute_s']-base['mean_compute_s']*ratio,
                                           mpi_delta_s=run['mean_mpi_s']-base['mean_mpi_s']*ratio,
                                           instruction_ratio=run['mean_instructions']/base['mean_instructions']))
        points.append(point)
        if run is not base and efficiency<efficiency_threshold:
            issues.append(dict(exists=True,scale_interval=[points[-2]['processes'],run['processes']],
                efficiency=efficiency,excess_wall_s=point['excess_wall_s'],extra_core_s=point['extra_core_s'],
                location='program baseline region',component_evidence=point['component_evidence'],
                explanation='Measured scaling loss; component changes are evidence, hardware causes require independent confirmation'))
    return dict(kind='weak_scalability' if weak else 'strong_scalability',exists=bool(issues),
                efficiency_threshold=efficiency_threshold,points=points,issues=issues,
                references=dict(total='unmodified baseline workload region',components='instrumented partitions excluding observer; different region'),
                limitation='Component deltas are not an exact additive decomposition of baseline scaling loss')
