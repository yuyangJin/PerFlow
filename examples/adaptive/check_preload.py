"""Validate fresh LD_PRELOAD exports and disclose both timing scopes."""
import argparse,hashlib,json,pathlib,re,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.analysis.profile import read_samples,library_map

def exports(directory,ranks,check_defaults=False):
    directory=pathlib.Path(directory);rows=[]
    for suffix in ('pflw','libmap','sampling.txt'):
        expected={f'perflow_mpi_rank_{rank}.{suffix}' for rank in range(ranks)}
        if {p.name for p in directory.glob(f'*.{suffix}')}!=expected:raise ValueError('Missing or extra rank files: '+str(directory)+' '+suffix)
    for rank in range(ranks):
        prefix=directory/f'perflow_mpi_rank_{rank}';entries=read_samples(prefix.with_suffix('.pflw'));mappings=library_map(prefix.with_suffix('.libmap'))
        values={}
        for line in prefix.with_suffix('.sampling.txt').read_text().splitlines():
            if '=' in line and not line.startswith('#'):key,value=line.split('=',1);values[key]=value
        if sum(w for frames,w in entries)!=int(values['weighted_samples']):raise ValueError('Weighted samples disagree')
        if not mappings or int(values['samples'])<=0:raise ValueError('Empty rank data')
        if check_defaults and (values['adaptive']!='1' or float(values['jitter'])!=.1):raise ValueError('Default adaptive/jitter settings missing')
        levels={k:int(v) for k,v in values.items() if k.startswith('samples_at_level_') and int(v)>0}
        rows.append(dict(rank=rank,raw_samples=int(values['samples']),weighted_samples=int(values['weighted_samples']),levels=levels,dynamic_rate=len(levels)>1))
    return rows

def native_time(log):
    match=re.search(r'Grind time[^\n]*\(\s*([\deE.+-]+)\s+overall\)',pathlib.Path(log).read_text())
    if not match:raise ValueError('High-precision LULESH overall time missing')
    return float(match[1])

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--result',required=True);args=parser.parse_args();out=pathlib.Path(args.result)
    lulesh=exports(out/'samples',8,True)
    probes={mode:exports(out/mode,2,True) for mode in ('probe-init','probe-thread','probe-fortran') if (out/mode).exists()}
    base=native_time(out/'baseline.log');sample=native_time(out/'sampled.log')
    basewall=float((out/'baseline.wall').read_text());samplewall=float((out/'sampled.wall').read_text())
    dependencies=(out/'probe-needed.txt').read_text()
    if 'libperflow' in dependencies:raise ValueError('Probe executable linked to PerFlow; not an online-injection test')
    result=dict(passed=all(r['dynamic_rate'] for r in lulesh),ranks=lulesh,probes=probes,
        application_baseline_s=base,application_sampled_s=sample,application_overhead_pct=100*(sample/base-1),
        launch_baseline_s=basewall,launch_sampled_s=samplewall,launch_overhead_pct=100*(samplewall/basewall-1),
        overhead_definition='Separate application evolution interval and launch-to-exit wall time including export; one pair only',
        application_source_modified=False,probe_linked_to_perflow=False,
        sampler_library_sha256=hashlib.sha256((out/'build/lib/libperflow_mpi_adaptive_sampler.so').read_bytes()).hexdigest())
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2),flush=True)
    if not result['passed']:raise ValueError('Adaptive rate change not observed in every LULESH rank')
if __name__=='__main__':main()
