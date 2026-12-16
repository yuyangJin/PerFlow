"""Correlate actual application phase changes with sampled rate decisions."""
import pathlib,re
from . import profile,acceptance


def verify(root,protocol,executables):
    root=pathlib.Path(root);executable=executables['phases'];symbolizer=profile.Symbolizer();results=[]
    for repetition in range(1,protocol['paired_repetitions']+1):
        directory=root/'phases'/('rep%d'%repetition);marks={}
        for match in re.finditer(r'PHASE_MARK rank=(\d+) cpu=(\d+) phase=(\w+) start=([\d.]+) end=([\d.]+)',(directory/'adaptive.log').read_text()):
            rank,cpu,name,start,end=match.groups();marks.setdefault(int(rank),{})[name]=dict(start=float(start),end=float(end),cpu=int(cpu))
        assert set(marks)==set(range(8)) and len({m['A1']['cpu'] for m in marks.values()})==8
        for rank,phases in sorted(marks.items()):
            stats=directory/'adaptive'/('perflow_mpi_rank_%d.sampling.txt'%rank);text=stats.read_text()
            epoch=int(re.search(r'^timer_start_monotonic_ns=(\d+)$',text,re.M)[1])/1e9
            base_hz=int(re.search(r'^base_freq_hz=(\d+)$',text,re.M)[1]);assert base_hz==protocol['adaptive_base_hz']
            windows=[];previous_level=0
            mappings=profile.library_map(stats.with_name('perflow_mpi_rank_%d.libmap'%rank))
            for line in text.splitlines():
                if not line.startswith('W '):continue
                columns=line.split();pc=int(columns[8],16)
                mapping=next((m for m in mappings if m['executable'] and pathlib.Path(m['name']).name=='phase_workload' and m['base']<=pc<m['end']),None)
                address=(pc if mapping['base']<0x10000000 else pc-mapping['base']) if mapping else None
                level=int(columns[4])
                windows.append(dict(time=epoch+float(columns[1]),decision=columns[3],adaptive_level=int(columns[5]),pc=address,
                    level=level,previous_level=previous_level,before_hz=base_hz/(1<<previous_level),after_hz=base_hz/(1<<level)))
                previous_level=level
            symbols=symbolizer.resolve(executable,[w['pc'] for w in windows if w['pc'] is not None])
            checks={};delays={};rate_changes={}
            for name,phase in phases.items():
                expected='phase_b' if name=='B' else 'phase_a'
                inside=[w for w in windows if phase['start']<=w['time']<=phase['end'] and w['pc'] is not None and expected in symbols[w['pc']]['function']]
                checks[name+'_stable_halving']=any(w['decision']=='halved' and w['adaptive_level']>0 for w in inside)
                halvings=[w for w in inside if w['decision']=='halved' and w['level']>w['previous_level']]
                checks[name+'_actual_rate_decreased']=bool(halvings)
                rate_changes[name]=dict(halvings=[dict(before_hz=w['before_hz'],after_hz=w['after_hz']) for w in halvings])
                if name!='A1':
                    resets=[w for w in inside if w['decision']=='new_phase' and w['adaptive_level']==0]
                    delays[name]=min((w['time']-phase['start'] for w in resets),default=None)
                    checks[name+'_transition_reset']=delays[name] is not None and delays[name]<=protocol['phase_response_deadline_s']
                    increases=[w for w in resets if w['level']<w['previous_level'] and w['time']-phase['start']<=protocol['phase_response_deadline_s']]
                    checks[name+'_actual_rate_increased']=bool(increases)
                    rate_changes[name]['resets']=[dict(before_hz=w['before_hz'],after_hz=w['after_hz']) for w in increases]
            results.append(dict(repetition=repetition,rank=rank,passed=all(checks.values()),checks=checks,reset_delay_s=delays,actual_rate_changes=rate_changes))
    per_rank_coverage=[]
    for case in ('phases','lulesh'):
        binary=executables[case]
        for repetition in range(1,protocol['paired_repetitions']+1):
            directory=root/case/('rep%d'%repetition)
            fixed=profile.load_profile(directory/'fixed',binary);adaptive=profile.load_profile(directory/'adaptive',binary)
            for rank in range(8):
                row=fixed['rows'][rank];total=row['weighted_samples']
                top=[name for name in sorted(row['exclusive'],key=row['exclusive'].get,reverse=True)
                     if row['exclusive'][name]>=total*protocol['per_rank_major_hotspot_fraction']][:protocol['lulesh_major_hotspot_top_n']]
                if not top:raise ValueError('No significant reference hotspot for rank')
                recall=sum(name in adaptive['rows'][rank]['exclusive'] for name in top)/len(top)
                per_rank_coverage.append(dict(case=case,repetition=repetition,rank=rank,recall=recall,
                    passed=recall>=protocol['lulesh_major_hotspot_recall_min']))
    sampling=acceptance.verify_sampling(root,protocol,executables)
    result=dict(passed=all(r['passed'] for r in results+per_rank_coverage) and sampling['passed'],
        phase_response=results,per_rank_hotspot_coverage=per_rank_coverage,sampling=sampling,
        scope='Real marked A/B/A boundaries and interrupted application PCs; each rank and repetition checked')
    return result
