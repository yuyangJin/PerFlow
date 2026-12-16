"""Measured rank placement and incremental single-node link service costs.

Ping-pong service includes MPI posting/progress. Only differences between
placement classes augment a trace-calibrated service model, so the local
MPI costs are not charged a second time.
"""
import collections
import json
import pathlib


def link_class(layout,source,destination):
    left,right=layout[source],layout[destination]
    if left['host']!=right['host']: return 'cross_node'
    if left['socket']!=right['socket']: return 'cross_socket'
    if left['numa']!=right['numa']: return 'same_socket'
    return 'same_numa'


def domain_load(layout,rank):
    owner=layout[rank]
    return sum(row['host']==owner['host'] and row['numa']==owner['numa'] for row in layout)


def measured_layout(rows):
    available=['placement' in row for row in rows]
    if not any(available): return None
    if not all(available): raise ValueError('Missing placement metadata for some ranks')
    ordered=sorted(rows,key=lambda r:r['rank']);layout=[r['placement'] for r in ordered]
    if any(r['affinity_count']!=1 or r['cpu']<0 or r['numa']<0 or r['socket']<0 for r in layout):
        raise ValueError('Model calibration requires verified binding to one physical CPU per rank')
    if len({(r['host'],r['cpu']) for r in layout})!=len(layout): raise ValueError('Ranks share a CPU')
    if len({r['host'] for r in layout})!=1:raise ValueError('Single-node model cannot use cross-node placement')
    return layout


def attach_calibration(model,placement_directory,link_file):
    from .work_model import sha256_file
    result=dict(model);placements=dict(model.get('placements',{}));files=[]
    for path in sorted(pathlib.Path(placement_directory).glob('P*.jsonl')):
        records=sorted((json.loads(line) for line in path.read_text().splitlines()),key=lambda r:r['rank'])
        if not records or [r['rank'] for r in records]!=list(range(len(records))): raise ValueError('Incomplete placement metadata')
        layout=[]
        for row in records:
            if len(row['cpus'])!=1 or len(row['topology'])!=1 or len(row['topology'][0]['numa'])!=1:
                raise ValueError('Placement metadata is not bound to one NUMA-local CPU')
            topology=row['topology'][0]
            layout.append(dict(host=row['host'],cpu=row['cpus'][0],socket=topology['socket'],numa=topology['numa'][0],affinity_count=1))
        previous=placements.get(str(len(layout)))
        if previous is not None and previous!=layout: raise ValueError('Metadata placement differs from training placement')
        placements[str(len(layout))]=layout;files.append(dict(path=str(path.resolve()),sha256=sha256_file(path)))
    calibration=json.loads(pathlib.Path(link_file).read_text())
    hosts={row['host'] for layout in placements.values() for row in layout}
    if hosts!={calibration.get('host')}:raise ValueError('Link calibration and model placements must use the same node')
    if calibration.get('cross_node_validated') is not False: raise ValueError('Unexpected link calibration scope')
    required={'same_numa','same_socket','cross_socket'}
    if set(calibration['classes'])!=required: raise ValueError('Incomplete single-node link calibration')
    result['placements']=placements;result['link_calibration']=calibration
    result['platform_inputs']=files+[dict(path=str(pathlib.Path(link_file).resolve()),sha256=sha256_file(link_file))]
    result['cross_node_validated']=False
    return result


def service_time(calibration,kind,nbytes):
    rows=calibration['classes'][kind]['service_table']
    if nbytes>rows[-1]['bytes']: raise ValueError('Message exceeds calibrated payload range')
    lower=max((r for r in rows if r['bytes']<=nbytes),key=lambda r:r['bytes'],default=rows[0])
    upper=min((r for r in rows if r['bytes']>=nbytes),key=lambda r:r['bytes'],default=rows[-1])
    if lower['bytes']==upper['bytes']: return lower['median_oneway_s']
    weight=(nbytes-lower['bytes'])/(upper['bytes']-lower['bytes'])
    return lower['median_oneway_s']+weight*(upper['median_oneway_s']-lower['median_oneway_s'])


def transfer_time(model,processes,source,destination,nbytes):
    layouts=model.get('placements')
    if not layouts:
        a,b=model['transport_coefficients'];return a+b*nbytes/1e6
    if str(processes) not in layouts: raise ValueError('Target CPU/NUMA placement has not been supplied')
    kind=link_class(layouts[str(processes)],source,destination)
    if kind=='cross_node': raise ValueError('Cross-node communication has not been calibrated')
    coefficients=model.get('transport_coefficients_by_class',{})
    if kind in coefficients:
        a,b=coefficients[kind];return a+b*nbytes/1e6
    order=['same_numa','same_socket','cross_socket']
    available=[label for label in order[:order.index(kind)+1] if label in coefficients]
    if not available: raise ValueError('No matching intra-node transport calibration')
    reference=available[-1];a,b=coefficients[reference]
    if 'link_calibration' not in model: raise ValueError('Unmeasured placement class requires hardware calibration')
    delta=service_time(model['link_calibration'],kind,nbytes)-service_time(model['link_calibration'],reference,nbytes)
    return a+b*nbytes/1e6+max(0.0,delta)
