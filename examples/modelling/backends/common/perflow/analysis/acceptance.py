"""Paired overhead, adaptive-control and measured hotspot acceptance checks."""
import hashlib
import json
import pathlib
import re
import statistics
from .profile import load_profile,hotspots


def elapsed(log):
    text=pathlib.Path(log).read_text()
    phase=re.search(r'PHASE_ELAPSED=([\deE.+-]+)',text)
    if phase: return float(phase[1])
    grind=re.search(r'Grind time \(us/z/c\)\s*=\s*([\deE.+-]+)',text)
    size=re.search(r'Problem size\s*=\s*(\d+)',text)
    iterations=re.search(r'Iteration count\s*=\s*(\d+)',text)
    if not(grind and size and iterations): raise ValueError('Recognized runtime region missing: '+str(log))
    return float(grind[1])*int(size[1])**3*int(iterations[1])/1e6


def sampling_stats(path):
    text=pathlib.Path(path).read_text(); values={}; windows=[]
    for line in text.splitlines():
        if '=' in line and not line.startswith('#'):
            key,value=line.split('=',1); values[key]=value
        if line.startswith('W '):
            fields=line.split()
            windows.append(dict(time_s=float(fields[1]),distance=float(fields[2]),decision=fields[3],level=int(fields[4])))
    return dict(values=values,windows=windows)


def verify_sampling(root,protocol,executables):
    root=pathlib.Path(root)
    frozen=json.loads((root/'protocol.json').read_text())
    if protocol!=frozen: raise ValueError('Acceptance protocol differs from frozen collection protocol')
    cases={}
    for case,executable in executables.items():
        repetitions=[]
        for repetition in range(1,protocol['paired_repetitions']+1):
            directory=root/case/('rep%d'%repetition)
            reference=load_profile(directory/'fixed',executable)
            adaptive=load_profile(directory/'adaptive',executable)
            if reference['ranks']!=adaptive['ranks']: raise ValueError('Profile rank mismatch')
            fixed_top=hotspots(reference,protocol['lulesh_major_hotspot_top_n'])['hotspots']
            adaptive_functions={f for row in adaptive['rows'] for f in row['exclusive']}
            recall=sum(h['function'] in adaptive_functions for h in fixed_top)/len(fixed_top)
            controls=[]; sufficient=[]; phases=[]
            for row in adaptive['rows']:
                stats=sampling_stats(directory/'adaptive'/('perflow_mpi_rank_%d.sampling.txt'%row['rank']))
                values=stats['values']
                if int(values['weighted_samples'])!=row['weighted_samples']: raise ValueError('Adaptive sample accounting mismatch')
                controls.append(dict(rank=row['rank'],halvings=int(values['halvings']),resets=int(values['resets']),
                                     raw_samples=int(values['samples']),levels=[key for key in values if key.startswith('samples_at_level_')],
                                     window_decisions=[w['decision'] for w in stats['windows']]))
                sufficient.append(int(values['samples'])>=protocol['minimum_raw_samples_per_rank'])
                phases.append(all(any(required in f and n>0 for f,n in row['exclusive'].items())
                                  for required in protocol['phase_case_required_functions']))
            control_ok=all(c['halvings']>0 and c['resets']>0 and len(c['levels'])>=2 for c in controls) if case=='phases' else True
            phase_ok=all(phases) if case=='phases' else True
            base=elapsed(directory/'baseline_adaptive.log'); measured=elapsed(directory/'adaptive.log')
            fixed_base=elapsed(directory/'baseline_fixed.log'); fixed_measured=elapsed(directory/'fixed.log')
            repetitions.append(dict(repetition=repetition,baseline_s=base,adaptive_s=measured,
                adaptive_overhead_pct=100*(measured/base-1),fixed_baseline_s=fixed_base,fixed_s=fixed_measured,
                fixed_overhead_pct=100*(fixed_measured/fixed_base-1),hotspot_recall=recall,fixed_top_hotspots=fixed_top,
                sufficient_samples=all(sufficient),phase_coverage=phase_ok,adaptive_control=control_ok,controls=controls))
        overheads=[r['adaptive_overhead_pct'] for r in repetitions]; limit=protocol['overhead_limit_pct']
        overhead_status='pass' if max(overheads)<=limit else 'inconclusive' if min(overheads)<=limit else 'fail'
        checks=dict(overhead=overhead_status=='pass',sample_count=all(r['sufficient_samples'] for r in repetitions),
                    phases=all(r['phase_coverage'] for r in repetitions),control=all(r['adaptive_control'] for r in repetitions),
                    hotspots=all(r['hotspot_recall']>=protocol['lulesh_major_hotspot_recall_min'] for r in repetitions))
        cases[case]=dict(passed=all(checks.values()),checks=checks,overhead_status=overhead_status,
                         median_overhead_pct=statistics.median(overheads),overhead_range_pct=[min(overheads),max(overheads)],
                         repetitions=repetitions)
    return dict(kind='adaptive_sampling_acceptance',passed=all(c['passed'] for c in cases.values()),cases=cases,
                protocol_sha256=hashlib.sha256((root/'protocol.json').read_bytes()).hexdigest(),
                repetitions=protocol['paired_repetitions'],runtime_region='native workload elapsed region; output/export not included')
