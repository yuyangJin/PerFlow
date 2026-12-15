"""Multi-node functional checks, native analyses and source attribution."""
import collections,hashlib,json,pathlib,re,statistics,subprocess
from perflow.analysis import profile
from perflow.analysis.acceptance import sampling_stats

def read(path):return json.loads(pathlib.Path(path).read_text())
def save(path,value):pathlib.Path(path).write_text(json.dumps(value,indent=2,sort_keys=True)+'\n')
def digest(path):return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

def load(config):
    directory=pathlib.Path(config['collection']);data=read(directory/'collection.json')
    if not data['complete']:raise ValueError('Collection has not finished')
    data['directory']=str(directory);data['protocol_sha256']=digest(directory/'protocol.json')
    return data

def points(data,app):return sorted({r['processes'] for r in data['runs'] if r['application']==app})
def run_meta(data,app,p,mode):return next(r for r in data['runs'] if r['application']==app and r['processes']==p and r['mode']==mode)
def measurement(data,app,p,mode):return pathlib.Path(data['directory'])/app/f'P{p}'/mode/'measurement'

def precise_time(data,app,p,mode):
    metadata=run_meta(data,app,p,mode);value=metadata['application_s']
    if app=='lulesh':
        text=(pathlib.Path(data['directory'])/app/f'P{p}'/mode/'run.log').read_text()
        match=re.search(r'Grind time[^\n]*\(\s*([\deE.+-]+)\s+overall\)',text)
        if not match:raise ValueError('High precision LULESH elapsed time missing')
        value=float(match[1])
    return value

def overhead(data,app,p,mode):return 100*(precise_time(data,app,p,mode)/precise_time(data,app,p,'baseline')-1)

def sampling(data):
    cases=[];volume=[]
    for app in ('lulesh','amss'):
        for p in points(data,app):
            directory=measurement(data,app,p,'adaptive');checks=[]
            for rank in range(p):
                stats=sampling_stats(directory/f'perflow_mpi_rank_{rank}.sampling.txt')['values']
                entries=profile.read_samples(directory/f'perflow_mpi_rank_{rank}.pflw')
                profile.library_map(directory/f'perflow_mpi_rank_{rank}.libmap')
                if int(stats['weighted_samples'])!=sum(w for _,w in entries):raise ValueError('Rank sample-weight mismatch')
                levels={k:int(v) for k,v in stats.items() if k.startswith('samples_at_level_') and int(v)>0}
                checks.append(dict(rank=rank,raw_samples=int(stats['samples']),weighted_samples=int(stats['weighted_samples']),
                    levels=levels,dynamic_rate=len(levels)>1))
            meta=run_meta(data,app,p,'adaptive');reference=run_meta(data,app,p,'reference')
            measured_overhead=overhead(data,app,p,'adaptive')
            cases.append(dict(application=app,processes=p,overhead_pct=measured_overhead,ranks=checks,
                baseline_s=precise_time(data,app,p,'baseline'),adaptive_s=precise_time(data,app,p,'adaptive'),
                original_collector_overhead_pct=meta['overhead_pct'],
                native_coverage=reference['exports'],functional=all(r['raw_samples']>0 for r in checks),
                dynamic_control=all(r['dynamic_rate'] for r in checks),overhead_passed=measured_overhead<=5))
            for rank in range(p):
                summary=(measurement(data,app,p,'comm')/f'perflow_comm_rank_{rank}.ctx.txt').read_text()
                match=re.search(r'contexts:\s*(\d+)\s+calls:\s*(\d+)\s+sampled:\s*(\d+)\s+dropped_records:\s*(\d+)',summary)
                if not match:raise ValueError('Missing communication completeness header')
                contexts,calls,sampled,dropped=map(int,match.groups())
                if not contexts or calls!=sampled or dropped:raise ValueError(f'Incomplete full communication records {app} P{p} rank{rank}')
            volume.append(dict(application=app,processes=p,all_rank_calls_fully_sampled=True,dropped_records=0,
                overhead_pct=overhead(data,app,p,'comm'),time_usable_as_low_overhead_reference=False))
    return dict(functional_passed=all(c['functional'] and c['dynamic_control'] for c in cases),
        overhead_5pct_passed=all(c['overhead_passed'] for c in cases),cases=cases,communication_coverage=volume,
        limitation='One pair per scale; precise LULESH time comes from the overall value on its Grind-time line; original rounded metadata retained. Full-context communication timing is not a reference.')

def native(data,config,app,operation,reuse=False):
    output=pathlib.Path(config.get('native_cache_root') or config['output'])/app/operation
    output.mkdir(parents=True,exist_ok=True)
    tool=pathlib.Path(config['root'])/'build/final-delivery-v1/bin/perflow_post_analysis'
    comm=operation=='comm_model';dirs=[str(measurement(data,app,p,'comm' if comm else 'adaptive')) for p in points(data,app)]
    filename='comm_model.json' if comm else 'model.json' if operation=='model' else 'scalability.json'
    command=[str(tool),'--comm-model' if comm else '--model' if operation=='model' else '--scalability']+dirs
    if comm:command+=['--holdout','1','--call-sites','--top','20']
    else:
        command+=['--strong','--freq','1000']
        if operation=='model':command+=['--holdout','1']
    command+=['--json',str(output)]
    manifest=output/'command.json'
    if config.get('native_cache_root') and (not reuse or not manifest.exists()):
        raise ValueError('Historical native analysis is read-only; require a verified existing cache')
    if reuse and manifest.exists():
        old=read(manifest)
        if old['command']!=command or old['protocol_sha256']!=data['protocol_sha256'] or old['result_sha256']!=digest(output/filename):
            raise ValueError('Native analysis cache provenance mismatch')
    else:
        with (output/'analysis.log').open('w') as log:
            result=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=900)
        if result.returncode:raise RuntimeError(f'{app} {operation} exit={result.returncode}; see {output}/analysis.log')
        if not (output/filename).exists():raise ValueError('Native JSON result missing')
        save(manifest,dict(command=command,protocol_sha256=data['protocol_sha256'],result_sha256=digest(output/filename),exit_code=0))
    result=read(output/filename)
    print('MULTINODE_ANALYSIS',app,operation,flush=True)
    return result

def source_profile(data,app):
    p=max(points(data,app));exe=run_meta(data,app,p,'adaptive')['binary']
    return profile.load_profile(measurement(data,app,p,'adaptive'),exe)

def model_metrics(data,app,model):
    p=max(points(data,app));rows=[read(path) for path in measurement(data,app,p,'reference').glob('rank_*.json')]
    reference=dict(computation=statistics.fmean(r['compute_s'] for r in rows),communication=statistics.fmean(r['mpi_s'] for r in rows),
        program=statistics.fmean(r['region_s'] for r in rows))
    metrics=[]
    for component in model['aggregates']:
        kind=component['category'];holdout=component['holdout'][-1];observed=reference[kind]
        error=100*(holdout['value']/observed-1) if observed else None
        metrics.append(dict(name=component['name'],category=kind,predicted_s=holdout['value'],
            sampled_holdout_s=holdout['actual'],sampled_holdout_error_pct=holdout['error_pct'],
            independent_reference_s=observed,independent_error_pct=error,
            within_10pct=error is not None and abs(error)<=10,confidence=component['confidence']))
    return dict(holdout_processes=p,training_processes=points(data,app)[:-1],metrics=metrics,
        precision_10pct_passed=all(m['within_10pct'] for m in metrics),functional_passed=bool(model['components']) and bool(model['dependency']),
        method='Existing empirical component-time model with largest scale held out; not the accepted single-node work predictor',
        reference_scope='Mean rank Init-return/Finalize-entry region; communication includes waiting; no launch/finalization/export time')

def volume_metrics(model):
    entries=[]
    for component in [model['total']]+model['functions']:
        for quantity in ('calls','bytes'):
            if quantity=='bytes' and not component['has_bytes']:continue
            for holdout in component[quantity]['holdout']:
                entries.append(dict(function=component['function'],quantity=quantity,**holdout))
    return dict(functional_passed=bool(entries),holdout_entries=entries,
        largest_absolute_error_pct=max((abs(e['error_pct']) for e in entries if e.get('actual',0)>0),default=0),
        limitation='Communication-volume model uses full records. Its optional conversion to time is not an independent timing reference.')

def volume(data,config,app,reuse=False):
    model_directory=config.get('amss_volume_model')
    registry=pathlib.Path(config['root'])/'multinode-scripts/amss-volume-model.json'
    if app=='amss' and not model_directory and registry.exists():
        entry=read(registry);model_directory=str(pathlib.Path(config['root'])/entry['relative_model_directory'])
    if app=='amss' and model_directory:
        from amss_volume_validate import check,frozen
        model,record,module=frozen(model_directory);p=max(points(data,app));directory=measurement(data,app,p,'comm')
        metadata=read(directory.parent/'case.json')
        for field in ('cells','steps','levels','moving_levels','symmetry','initial_data'):
            if metadata[field]!=model['scope'][field]:raise ValueError('AMSS geometry model scope mismatch: '+field)
        result=check(model_directory,p,directory)
        result['method']=model['method'];result['limitation']='AMSS single-level fixed 128^3/12-step source adapter; payload volume, not network wire bytes or communication time'
        return result
    return volume_metrics(native(data,config,app,'comm_model',reuse=reuse))

def direct(config):
    output=pathlib.Path(config['output']);output.mkdir(parents=True,exist_ok=True);data=load(config)
    result=dict(sampling=sampling(data),applications={})
    save(output/'01-sampling.json',result['sampling'])
    for app in ('lulesh','amss'):
        model=native(data,config,app,'model');comm=volume(data,config,app);scale=native(data,config,app,'scalability')
        prof=source_profile(data,app)
        result['applications'][app]=dict(time_model=model_metrics(data,app,model),volume_model=comm,
            hotspots=profile.hotspots(prof),balance=profile.balance(prof),scalability=scale)
        save(output/f'02-{app}-models.json',dict(time_model=result['applications'][app]['time_model'],volume_model=result['applications'][app]['volume_model']))
        save(output/f'03-{app}-bottlenecks.json',{k:result['applications'][app][k] for k in ('hotspots','balance','scalability')})
    save(output/'direct-report.json',result)
    return result
