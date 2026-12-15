"""Collection integrity, native-region summaries and full-context identity."""
import csv
import json
import pathlib
import re
import statistics
from .acceptance import elapsed
from .profile import library_map
from .work_model import load_run


def context_signatures(directory,rank):
    prefix=pathlib.Path(directory)/'samples'/('perflow_comm_rank_%d'%rank)
    mappings=library_map(prefix.with_suffix('.libmap'));result={}
    for line in prefix.with_suffix('.ctx.txt').read_text().splitlines():
        if not line or line.startswith('#'):continue
        columns=line.split();frames=[]
        for value in columns[14:]:
            pc=int(value,16);mapping=next((m for m in mappings if m['executable'] and m['base']<=pc<m['end']),None)
            if mapping is None:raise ValueError('Unmapped frame in context verification')
            frames.append((pathlib.Path(mapping['name']).name,pc if mapping['base']<0x10000000 else pc-mapping['base']))
        key=(columns[1],tuple(frames))
        if key in result:raise ValueError('Duplicate full calling context')
        result[key]=(int(columns[2]),int(float(columns[12])))
    return result


def verify_context_identity(reference,candidate,ranks):
    counts=[]
    for rank in range(ranks):
        left,right=context_signatures(reference,rank),context_signatures(candidate,rank)
        if left!=right:raise ValueError('Full calling contexts/calls/bytes changed at rank %d'%rank)
        counts.append(len(left))
    result=dict(passed=True,ranks=ranks,contexts_per_rank=counts,comparison='normalized full stack, MPI function, exact calls and bytes')
    (pathlib.Path(candidate)/'context-equivalence.json').write_text(json.dumps(result,indent=2)+'\n')
    return result


def summarize(directory,ranks):
    directory=pathlib.Path(directory);run=load_run(directory);rows=run['rows']
    if run['ranks']!=ranks or run['region_definition']!='mpi_wtime_pair':raise ValueError('Unexpected collection scope')
    if run['placement'] is None:raise ValueError('Missing process placement evidence')
    baseline,profile=elapsed(directory/'baseline.log'),elapsed(directory/'profile.log')
    if abs(max(r['application_region_s'] for r in rows)-profile)>1e-5:raise ValueError('Native and traced regions differ')
    for row in rows:
        if row['fp_mismatches'] or row['observer_s']<0:raise ValueError('Invalid context cache or observer accounting')
        if abs(row['compute']['wall_s']+row['communication']['wall_s']+row['observer_s']-row['region_s'])>1e-6:
            raise ValueError('Region partition does not conserve time')
    text=(directory/'baseline.log').read_text()
    if int(re.search(r'Iteration count\s*=\s*(\d+)',text)[1])!=300:raise ValueError('Unexpected iteration count')
    if int(re.search(r'Problem size\s*=\s*(\d+)',text)[1])!=30:raise ValueError('Unexpected problem size')
    result=dict(ranks=ranks,baseline_s=baseline,profile_s=profile,overhead_pct=100*(profile/baseline-1),
                region_definition=run['region_definition'],local_edge=30,iterations=300,
                mean_compute_s=statistics.fmean(r['compute']['wall_s'] for r in rows),
                mean_communication_s=statistics.fmean(r['communication']['wall_s'] for r in rows),
                mean_observer_s=statistics.fmean(r['observer_s'] for r in rows),
                mean_instructions=statistics.fmean(r['compute']['instructions'] for r in rows),
                max_instructions=max(r['compute']['instructions'] for r in rows),placement=run['placement'])
    (directory/'summary.json').write_text(json.dumps(result,indent=2)+'\n')
    return result
