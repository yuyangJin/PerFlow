"""Plain AMSS analysis backends shared by CLI examples and typed workflow."""
import collections
import json
import pathlib
import statistics
from collect import read_run
from predict import digest, evaluate, instantiate
from perflow.analysis.acceptance import sampling_stats
from perflow.analysis.profile import read_samples, library_map, Symbolizer


def read(path):return json.loads(pathlib.Path(path).read_text())


def sampling(target,pilot=None):
    target=pathlib.Path(target);directory=target/'adaptive/measurement';rows=[]
    for suffix in ('pflw','libmap','sampling.txt'):
        expected={f'perflow_mpi_rank_{r}.{suffix}' for r in range(8)}
        if {p.name for p in directory.glob('*.'+suffix)}!=expected:raise ValueError('Missing/extra adaptive rank files')
    for rank in range(8):
        values=read_samples(directory/f'perflow_mpi_rank_{rank}.pflw')
        mappings=library_map(directory/f'perflow_mpi_rank_{rank}.libmap')
        stats=sampling_stats(directory/f'perflow_mpi_rank_{rank}.sampling.txt')
        settings=stats['values'];weighted=sum(w for _,w in values)
        if weighted!=int(settings['weighted_samples']) or not mappings:raise ValueError('Sample accounting mismatch')
        levels={int(k.removeprefix('samples_at_level_')):int(v) for k,v in settings.items() if k.startswith('samples_at_level_')}
        changes=[dict(time_s=w['time_s'],decision=w['decision'],level=w['level']) for w in stats['windows']]
        rows.append(dict(rank=rank,records=len(values),weighted_samples=weighted,
            raw_samples=int(settings['samples']),samples_at_levels=levels,
            controller_windows=changes,phase_resets=int(settings['resets']),stable_halvings=int(settings['halvings']),
            budget_level_changed=any(int(w['level'])>0 for w in stats['windows']),
            estimated_handler_overhead_pct=float(settings['estimated_overhead_pct'])))
    overhead=read(target/'measurement-overhead.json')['adaptive']
    checks=dict(complete_rank_files=True,nonempty_samples=all(r['raw_samples']>0 for r in rows),
        dynamic_rate_observed=all(r['budget_level_changed'] or r['stable_halvings']>0 for r in rows),
        paired_overhead_le_5pct=overhead<=5)
    return dict(kind='AMSS_adaptive_sampling',checks=checks,passed=all(checks.values()),
        application_overhead_pct=overhead,processes=8,steps=36,paired_repetitions=1,ranks=rows,
        initial_pilot=read(pathlib.Path(pilot)/'pilot-checks.json') if pilot else None,
        limitations=['One pair per input; no statistical overhead guarantee',
                    'AMSS has no marked A/B/A phases; budget rate control is checked here, not phase-response latency',
                    'The initial 12-step pilot exceeded 5%; retained without discarding its result'])


def frozen(model):
    model=pathlib.Path(model);record=read(model/'freeze.json')
    assert digest(model/'model.json')==record['model_sha256']
    assert digest(model/'prediction.json')==record['prediction_sha256']
    parameters=read(model/'model.json')
    for item in parameters['training_inputs']:assert digest(item['path'])==item['sha256']
    for item in record.get('algorithm_sources',[]):assert digest(item['path'])==item['sha256']
    return parameters,read(model/'prediction.json'),record


def error(predicted,actual):
    if actual==0:return 0 if predicted==0 else None
    return 100*(predicted/actual-1)


def validate(prediction,target,model_directory):
    target=pathlib.Path(target);reference=read_run(target/'reference');trace=read_run(target/'trace',True)
    parameters,saved,freeze=frozen(model_directory)
    if prediction!=saved:raise ValueError('Recomputed prediction differs from frozen prospective prediction')
    prospective=read(target/'prospective-record.json')
    if prospective['freeze']!=freeze:raise ValueError('Holdout used a different frozen model')
    if prospective['started_utc']<=freeze['created_utc']:raise ValueError('Target predates freeze')
    if reference['metadata']['steps']!=freeze['target_steps'] or trace['metadata']['steps']!=freeze['target_steps']:
        raise ValueError('Target step count differs from prospective prediction')
    p=prediction;rows=reference['ranks']
    values={
        'compute':(statistics.fmean(p['compute_s']),statistics.fmean(r['compute_s'] for r in rows)),
        'communication':(statistics.fmean(p['communication_s']),statistics.fmean(r['mpi_s'] for r in rows)),
        'end_to_end_region':(p['region_s'],max(r['region_s'] for r in rows)),
        'instructions':(statistics.fmean(p['instructions']),statistics.fmean(sum(e['instructions'] for e in r['events']) for r in trace['ranks']))}
    metrics={key:dict(predicted=a,observed=b,error_pct=error(a,b)) for key,(a,b) in values.items()}
    details=[]
    for rank,row in enumerate(rows):
        trace_row=trace['ranks'][rank]
        actual_calls=dict(collections.Counter(e['function'] for e in trace_row['events'] if e['function']!='TAIL'))
        actual_bytes=sum(e['bytes'] for e in trace_row['events'])
        details.append(dict(rank=rank,compute_error_pct=error(p['compute_s'][rank],row['compute_s']),
            communication_error_pct=error(p['communication_s'][rank],row['mpi_s']),
            instruction_error_pct=error(p['instructions'][rank],sum(e['instructions'] for e in trace_row['events'])),
            predicted_calls=p['calls'][rank],observed_calls=actual_calls,
            predicted_bytes=p['bytes'][rank],observed_bytes=actual_bytes,
            calls_exact=p['calls'][rank]==actual_calls,bytes_exact=p['bytes'][rank]==actual_bytes))
    checks={key+'_within_5pct':abs(metrics[key]['error_pct'])<=5 for key in ('compute','communication','end_to_end_region')}
    checks.update(prospective_freeze=True,exact_call_counts=all(r['calls_exact'] for r in details),exact_bytes=all(r['bytes_exact'] for r in details))
    return dict(kind='AMSS_prospective_prediction_validation',passed=all(checks.values()),checks=checks,metrics=metrics,
        per_rank=details,observer_overhead_pct=read(target/'measurement-overhead.json'),
        model_sha256=freeze['model_sha256'],prediction_sha256=freeze['prediction_sha256'],
        target_steps=freeze['target_steps'],training_steps=[12,24],processes=8,cells=32,
        acceptance_definition='Mean rank compute and inclusive MPI time; maximum rank application-region time. Per-rank errors also disclosed.',
        limitations=parameters['limitations'])


def scaling(training,target):
    training,target=pathlib.Path(training),pathlib.Path(target);data=[]
    for p in (1,2,4,8):
        directory=training/'reference_12' if p==8 else target/f'scale_P{p}'
        baseline=training/'baseline_12' if p==8 else target/f'scale_P{p}_baseline'
        measured=read_run(directory);time=read(baseline/'run.json')['application_s'];probe=measured['metadata']['application_s']
        data.append(dict(processes=p,baseline_s=time,reference_overhead_pct=100*(probe/time-1),
            compute_mean_s=statistics.fmean(r['compute_s'] for r in measured['ranks']),
            communication_mean_s=statistics.fmean(r['mpi_s'] for r in measured['ranks'])))
    for row in data:
        row['speedup']=data[0]['baseline_s']/row['baseline_s'];row['parallel_efficiency']=row['speedup']/row['processes']
        row['degraded']=row['parallel_efficiency']<.9
    return dict(kind='AMSS_strong_scalability',mode='strong',cells=32,steps=12,threshold_efficiency=.9,
        exists=any(row['degraded'] for row in data[1:]),runs=data,
        scope='Fixed global mesh, one level, single node, P1/P2/P4/P8; not weak scaling or multi-node')


def diagnosis(parameters,trace,executable):
    rows=trace['ranks'];events=[r['events'] for r in rows]
    replay=evaluate(parameters,events,observed_work=True)
    sites=sorted({e['site'] for row in events for e in row if e['site']})
    resolved=Symbolizer().resolve(str(executable),[site-1 for site in sites])
    locations={site:resolved[site-1] for site in sites}
    grouped=collections.defaultdict(lambda:dict(instructions=[0]*8,compute_s=[0.0]*8,mpi_s=[0.0]*8,calls=[0]*8))
    for rank,row in enumerate(events):
        for e in row:
            entry=grouped[e['site']];entry['instructions'][rank]+=e['instructions'];entry['compute_s'][rank]+=e['compute_s']
            entry['mpi_s'][rank]+=e['wall_s'];entry['calls'][rank]+=e['function']!='TAIL'
    components=[]
    for site,entry in grouped.items():
        mean=statistics.fmean(entry['compute_s']);work=statistics.fmean(entry['instructions'])
        entry.update(site=site,location=locations.get(site),compute_cv_pct=100*statistics.pstdev(entry['compute_s'])/mean if mean else 0,
            work_cv_pct=100*statistics.pstdev(entry['instructions'])/work if work else 0,
            slowest_rank=max(range(8),key=lambda r:entry['compute_s'][r]))
        entry['significant']=sum(entry['compute_s'])>=.01*sum(r['compute_s'] for r in rows)
        entry['imbalanced']=entry['significant'] and entry['compute_cv_pct']>10
        components.append(entry)
    for cause in replay['waiting_causes']:
        cause.update(location=locations.get(cause['site']),origin_location=locations.get(cause['origin_site']))
    return dict(kind='AMSS_component_balance_and_dependencies',threshold_cv_pct=10,
        exists=any(c['imbalanced'] for c in components),components=sorted(components,key=lambda e:sum(e['compute_s']),reverse=True),
        waiting_causes=replay['waiting_causes'],graph_nodes=replay['graph_nodes'],messages=replay['messages'],collectives=replay['collectives'],
        instruction_totals=[sum(e['instructions'] for e in row) for row in events],
        limitation='Dependency replay uses observed outside-MPI gaps with calibrated transport. Upstream source locations are inferred causes, not controlled causal validation.')
