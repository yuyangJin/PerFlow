"""Acceptance checks for real PerFlow outputs; failures return nonzero."""
import csv
import json
import math
import pathlib
import re
import struct
import sys

def write(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False)+'\n')
    print(json.dumps(value, indent=2, allow_nan=False), flush=True)

def counts(directory, ranks):
    result = []
    for ext in ('pflw','libmap'):
        assert {p.name for p in directory.glob('perflow_mpi_rank_*.'+ext)} == {'perflow_mpi_rank_%d.%s'%(i,ext) for i in range(ranks)}
    for rank in range(ranks):
        data = (directory/('perflow_mpi_rank_%d.pflw'%rank)).read_bytes()
        magic,version,compression,_,entries = struct.unpack_from('<IHBBQ',data)
        assert magic == 0x50464c57 and version == 1 and compression == 0 and entries > 0
        offset=64; total=0
        for _ in range(entries):
            depth,_,n=struct.unpack_from('<IIQ',data,offset)
            assert depth > 0 and n > 0
            total+=n; offset+=16+8*depth
        assert offset == len(data)
        result.append(total)
    return result

def lulesh_time(log, ranks):
    text=log.read_text()
    assert int(re.search(r'Iteration count\s*=\s*(\d+)',text)[1]) == 300
    assert int(re.search(r'MPI tasks\s*=\s*(\d+)',text)[1]) == ranks
    assert int(re.search(r'Problem size\s*=\s*(\d+)',text)[1]) == 30
    return float(re.search(r'Grind time \(us/z/c\)\s*=\s*([\deE.+-]+)',text)[1])*300*30**3/1e6

def phase_overhead(path):
    times=[float(re.search(r'PHASE_ELAPSED=([\d.]+)',(path/(k+'.log')).read_text())[1]) for k in ('baseline','sampled')]
    result=dict(baseline_s=times[0],sampled_s=times[1],overhead_pct=100*(times[1]/times[0]-1))
    write(path/'overhead.json',result)
    return result

def check_adaptive(path, ranks=8):
    result=phase_overhead(path); result['weighted_samples']=counts(path/'samples',ranks)
    stats=[]
    for rank in range(ranks):
        text=(path/'samples'/('perflow_mpi_rank_%d.sampling.txt'%rank)).read_text()
        values=dict(line.split('=',1) for line in text.splitlines() if '=' in line)
        assert values['adaptive']=='1' and int(values['halvings'])>0 and int(values['resets'])>0, (rank,values)
        assert int(values['weighted_samples'])>int(values['samples'])>0
        levels=[k for k in values if k.startswith('samples_at_level_')]
        assert len(levels)>=2
        stats.append({k:values[k] for k in ('samples','weighted_samples','halvings','resets','mean_rate_hz')})
    result.update(status='PASS',per_rank=stats)
    write(path/'result.json',result)

def check_overhead(path,kind,p):
    b=lulesh_time(path/'baseline.log',p); s=lulesh_time(path/(kind+'.log'),p)
    result=dict(baseline_s=b,sampled_s=s,overhead_pct=100*(s/b-1),ranks=p,kind=kind)
    if kind=='timer': result['samples_per_rank']=counts(path/kind,p)
    else:
        for ext in ('ctx.txt','samples.csv','libmap'):
            assert {f.name for f in (path/kind).glob('perflow_comm_rank_*.'+ext)} == {'perflow_comm_rank_%d.%s'%(i,ext) for i in range(p)}
        totals=[]
        for rank in range(p):
            prefix=path/kind/('perflow_comm_rank_%d'%rank)
            text=prefix.with_suffix('.ctx.txt').read_text()
            match=re.search(r'contexts: (\d+)\s+calls: (\d+)\s+sampled: (\d+)\s+dropped_records: (\d+)',text)
            contexts,calls,sampled,dropped=map(int,match.groups())
            assert calls==sampled and dropped==0 and calls>0
            with prefix.with_suffix('.samples.csv').open() as f:
                rows=csv.DictReader(f); n=0
                for row in rows:
                    assert float(row['prob'])==1.0
                    n+=1
                assert n==sampled
            totals.append(calls)
        result['calls_per_rank']=totals
    write(path/(kind+'-overhead.json'),result)

def check_modelling(path):
    time=json.loads((path/'time/model.json').read_text()); comm=json.loads((path/'comm/comm_model.json').read_text())
    for model in (time,comm): assert model['procs']==[1,8,27,64] and model['fit_points']==3
    groups={cat:[c for c in time['components'] if c['category']==cat] for cat in ('computation','communication')}
    assert all(groups.values()), {k:len(v) for k,v in groups.items()}
    for models in groups.values():
        assert any(max(m['measured'])>0 for m in models)
        for model in models:
            assert model['model']['formula'] and model['holdout']
            assert model['holdout'][0]['procs']==64
            assert math.isfinite(model['holdout'][0]['value'])
            assert math.isfinite(model['holdout'][0]['actual'])
    assert comm['functions'] and any('Isend' in f['function'] for f in comm['functions'])
    for metric in ('calls','bytes'):
        model=comm['total'][metric]
        assert model['model']['formula'] and model['holdout'][0]['procs']==64
        assert math.isfinite(model['holdout'][0]['value']) and model['holdout'][0]['actual']>0
    result=dict(status='PASS',computation_components=len(groups['computation']),communication_components=len(groups['communication']),
                time_aggregates=time['aggregates'],comm_total=comm['total'],comm_functions=len(comm['functions']))
    write(path/'result.json',result)

def check_bottlenecks(path):
    scale=json.loads((path/'scalability/scalability.json').read_text())
    assert [s['procs'] for s in scale['scales']]==[1,8,27,64]
    assert all(math.isfinite(s['efficiency']) and s['time_source']=='wall' for s in scale['scales'])
    balance=json.loads((path/'balance/imbalance.json').read_text())
    skew=json.loads((path/'skew/json/imbalance.json').read_text())
    rows=skew.get('entries',[]) if isinstance(skew,dict) else skew
    positive=[r for r in rows if any('phase_a' in f.get('function','') for f in r.get('frames',[])) and r.get('total_samples',0)>100 and r.get('cv_pct',0)>50]
    assert positive, 'Controlled rank-0 compute imbalance was not detected'
    write(path/'result.json',dict(status='PASS',scalability_summary=scale['summary'],scales=scale['scales'],
          controlled_imbalance=[{k:r[k] for k in ('cv_pct','total_samples','per_rank_pct')} for r in positive]))

if __name__=='__main__':
    command=sys.argv[1]; path=pathlib.Path(sys.argv[2])
    if command=='adaptive': check_adaptive(path,int(sys.argv[3]) if len(sys.argv)>3 else 8)
    elif command=='phase_overhead': phase_overhead(path)
    elif command=='overhead': check_overhead(path,sys.argv[3],int(sys.argv[4]))
    elif command=='modelling': check_modelling(path)
    elif command=='bottlenecks': check_bottlenecks(path)
    else: raise ValueError(command)
