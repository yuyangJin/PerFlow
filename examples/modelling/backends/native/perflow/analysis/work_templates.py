"""Explicit LULESH cubic-grid work descriptors and dependency templates.

This adapter assumes unchanged LULESH defaults (-s 30 -i 300, 11 regions,
balance=1, cost=1) and the same libc PRNG as the executable. It generates
target work/topology without reading a target trace or target timings.
It is an application adapter, not an automatic source-code analyzer.
"""
import collections
import ctypes
import pathlib
import struct

from .work_quantity_model import nnls, locality_load


def coordinates(rank, side):
    return rank % side, rank // side % side, rank // (side*side)


def boundary_class(rank, side):
    if side == 1: return (3,3,3)
    return tuple(0 if x == 0 else 2 if x == side-1 else 1 for x in coordinates(rank,side))


def material_work(rank, edge=30, regions=11, balance=1, cost=1):
    """Reproduce CreateRegionIndexSets work counts, without running LULESH."""
    libc=ctypes.CDLL(None)
    libc.srand.argtypes=[ctypes.c_uint]; libc.rand.restype=ctypes.c_int
    libc.srand(rank)
    bins=[]; total=0
    for i in range(regions):
        total+=int((i+1)**balance); bins.append(total)
    sizes=[0]*regions; remaining=edge**3; last=-1
    while remaining:
        while True:
            value=libc.rand()%total
            index=next(i for i,end in enumerate(bins) if value<end)
            region=(index+rank)%regions
            if region!=last: break
        size=libc.rand()%1000
        width,offset=next((w,o) for end,w,o in
            ((773,15,1),(937,16,16),(970,32,32),(974,64,64),
             (978,128,128),(981,256,256),(1000,1537,512)) if size<end)
        count=min(remaining,libc.rand()%width+offset)
        sizes[region]+=count; remaining-=count; last=region
    reps=[1 if r<regions//2 else 1+cost if r<regions-(regions+15)//20
          else 10*(1+cost) for r in range(regions)]
    return dict(elements=sum(sizes),weighted_elements=sum(n*w for n,w in zip(sizes,reps)),
                region_elements=sizes)


def descriptors(rank, processes, material):
    side=round(processes**(1/3)); xyz=coordinates(rank,side)
    neighbors=[int(x>0)+int(x<side-1) for x in xyz]
    return [1.0,material['weighted_elements']/material['elements'],
            float(sum(neighbors)),float(neighbors[0]*neighbors[1]+neighbors[0]*neighbors[2]+neighbors[1]*neighbors[2]),
            float(neighbors[0]*neighbors[1]*neighbors[2]),float(rank==0)]


def phase_keys(directory, rank):
    prefix=pathlib.Path(directory)/'samples'/('perflow_comm_rank_%d'%rank)
    raw=prefix.with_suffix('.libmap').read_bytes()
    count=struct.unpack_from('<I',raw,12)[0]; offset=64; mappings=[]
    for _ in range(count):
        base,end,executable,length,reserved=struct.unpack_from('<QQB7xII',raw,offset)
        offset+=32; name=raw[offset:offset+length].decode(); offset+=length
        if executable and pathlib.Path(name).name in ('lulesh2.0','application'): mappings.append((base,end))
    if not mappings: raise ValueError('LULESH executable mapping missing')
    keys={}
    for line in prefix.with_suffix('.ctx.txt').read_text().splitlines():
        if line.startswith('#'): continue
        cols=line.split(); frames=[]
        for value in cols[14:]:
            address=int(value,16)
            for base,end in mappings:
                if base<=address<end:
                    frames.append(address if base<0x10000000 else address-base); break
        # Group alternative neighbor callsites inside CommSend/CommRecv, but
        # retain their application caller. Direct MPI calls remain distinct.
        if len(frames)>=3: frames=frames[1:]
        keys[int(cols[0])]=cols[1]+':'+','.join(hex(x) for x in frames)
    return keys


def annotate(run):
    for rank,events in enumerate(run['traces']):
        keys=phase_keys(run['directory'],rank)
        for event in events:
            event['phase']='COMPUTE_TAIL' if event['function']=='COMPUTE_TAIL' else keys[event['context']]
    return run


def aggregate(events):
    phases={}
    for event in events:
        row=phases.setdefault(event['phase'],dict(instructions=0,cache_misses=0,seconds=0.0,cpu_seconds=0.0))
        row['instructions']+=event['compute_instructions']; row['cache_misses']+=event['compute_cache_misses']
        row['seconds']+=event['compute_s']; row['cpu_seconds']+=event['compute_cpu_s']
    return phases


def fit_phase_work(samples):
    unit=max(max(s['value'] for s in samples),1)
    # All descriptors count application work. Nonnegative coefficients forbid
    # negative work when extending the process grid.
    xs=[s['features'] for s in samples]; ys=[s['value']/unit for s in samples]
    scales=collections.Counter(s['p'] for s in samples)
    coefficients=nnls(xs,ys,[1/scales[s['p']] for s in samples])
    result=dict(coefficients=coefficients,unit=unit)
    if all('load' in s for s in samples):
        result['locality_anchors']=[]
        for load in sorted({s['load'] for s in samples}):
            indices=[i for i,s in enumerate(samples) if s['load']==load]
            result['locality_anchors'].append(dict(load=load,
                coefficients=nnls([xs[i] for i in indices],[ys[i] for i in indices])))
    return result


def phase_work(model,features,load=None):
    anchors=model.get('locality_anchors')
    if anchors and load is not None:
        lower=max((a for a in anchors if a['load']<=load),key=lambda a:a['load'],default=anchors[0])
        upper=min((a for a in anchors if a['load']>=load),key=lambda a:a['load'],default=anchors[-1])
        fraction=(load-lower['load'])/(upper['load']-lower['load']) if upper['load']!=lower['load'] else 0.0
        coefficients=[a+(b-a)*fraction for a,b in zip(lower['coefficients'],upper['coefficients'])]
        return max(0.0,model['unit']*sum(x*c for x,c in zip(features,coefficients)))
    return max(0.0,model['unit']*sum(x*c for x,c in zip(features,model['coefficients'])))


def generate(prototypes, source_processes, processes, work_models, cores_per_domain,rank_loads=None):
    side=round(processes**(1/3)); old_side=round(source_processes**(1/3))
    if side**3!=processes: raise ValueError('Cubic process count required')
    by_class=collections.defaultdict(list)
    for rank,events in enumerate(prototypes): by_class[boundary_class(rank,old_side)].append((rank,events))
    traces=[]; predicted=[]
    for rank in range(processes):
        candidates=by_class[boundary_class(rank,side)]
        if not candidates: raise ValueError('No template for boundary class')
        # Prefer the same rank's material work where geometry permits it;
        # otherwise use the first matching boundary template deterministically.
        source,template=next(((r,e) for r,e in candidates if r==rank),candidates[0])
        totals=aggregate(template); features=descriptors(rank,processes,material_work(rank))
        target={phase:dict(instructions=phase_work(work_models[phase]['instructions'],features),
                           cache_misses=phase_work(work_models[phase]['cache_misses'],features,
                               rank_loads[rank] if rank_loads is not None else locality_load(processes,cores_per_domain,rank))) for phase in totals}
        xyz=coordinates(rank,side); source_xyz=coordinates(source,old_side); events=[]
        for original in template:
            event={k:v for k,v in original.items() if k not in ('start_s','duration_s','compute_s','compute_cpu_s','compute_cycles')}
            if event['peer']>=0 and event['function'] in ('MPI_Isend','MPI_Irecv'):
                peer_xyz=coordinates(event['peer'],old_side)
                new=tuple(x+p-s for x,p,s in zip(xyz,peer_xyz,source_xyz))
                if any(x<0 or x>=side for x in new): raise ValueError('Invalid translated neighbor')
                event['peer']=new[0]+side*new[1]+side*side*new[2]
            for key,field in (('instructions','compute_instructions'),('cache_misses','compute_cache_misses')):
                denom=totals[event['phase']][key]
                event[field]=original[field]*target[event['phase']][key]/denom if denom else 0.0
            events.append(event)
        traces.append(events); predicted.append(target)
    return traces,predicted
