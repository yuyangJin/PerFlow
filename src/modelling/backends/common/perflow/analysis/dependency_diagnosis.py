"""Trace dependency waits to the computation that makes their data ready."""
import collections,math,pathlib,statistics
from .profile import Symbolizer,library_map
from .dependency_model import build_mpi_graph
from .work_model import load_run


def context_locations(directory,rank,executable):
    prefix=pathlib.Path(directory)/'samples'/('perflow_comm_rank_%d'%rank)
    mappings=[m for m in library_map(prefix.with_suffix('.libmap'))
              if m['executable'] and pathlib.Path(m['name']).name==pathlib.Path(executable).name]
    frames_by_context={}
    for line in prefix.with_suffix('.ctx.txt').read_text().splitlines():
        if not line or line.startswith('#'): continue
        columns=line.split(); frames=[]
        for value in columns[14:]:
            pc=int(value,16); mapping=next((m for m in mappings if m['base']<=pc<m['end']),None)
            if mapping: frames.append(pc if mapping['base']<0x10000000 else pc-mapping['base'])
        frames_by_context[int(columns[0])]=frames
    symbols=Symbolizer().resolve(executable,[pc for frames in frames_by_context.values() for pc in frames])
    return {context:[symbols[pc] for pc in frames] for context,frames in frames_by_context.items()}


def analyze(directory,executable,top_n=20,model=None):
    run=directory if isinstance(directory,dict) else load_run(directory)
    if model is not None:
        if run['region_definition']!=model.get('region_definition','mpi_init_finalize'):
            raise ValueError('Dependency diagnosis model region differs from trace')
        if run.get('mpi_wall_definition','work_snapshot_span')!=model.get('mpi_wall_definition','work_snapshot_span'):
            raise ValueError('Dependency diagnosis MPI wall definition differs from model')
        if model.get('placements') and model['placements'].get(str(run['ranks']))!=run['placement']:
            raise ValueError('Dependency diagnosis model placement differs from trace')
    directory=run['directory'];locations={}
    for rank,events in enumerate(run['traces']):
        contexts=context_locations(directory,rank,executable)
        for event in events:
            frames=contexts.get(event['context'],[]) if event['function']!='COMPUTE_TAIL' else []
            phase=event['function']+'@'+';'.join('%s:%s:%d'%(f['function'],f['file'],f['line']) for f in frames)
            event['phase']=phase; locations[phase]=frames
    api=lambda r,e:0;transfer=lambda s,r,p:0;collective=lambda e,p:0;progress=None;eager=0
    if model is not None:
        from .platform_costs import transfer_time
        api=lambda r,e:model['local_api_s'].get(e['function'],0)
        transfer=lambda s,r,p:transfer_time(model,p,r['peer'],s['peer'],s['bytes'])
        collective=lambda e,p:model['collective_per_log2_s'].get(e['function'],0)*max(math.log2(p),1)
        if model.get('transport_progress'):
            from .mpi_progress import progress_required
            policy=model['transport_progress'];eager=max(policy['eager_send_sizes'])
            progress=lambda s,r,p:progress_required(policy,s,r,p)
    graph,result=build_mpi_graph(run['traces'],lambda r,e:e['compute_s'],api,
                                 transfer,collective,eager_bytes=eager,diagnostics=True,receiver_progress=progress)
    causes=result['waiting_causes'][:top_n]
    for cause in causes:
        cause['wait_location']=locations.get(cause['phase'],[])
        cause['upstream_location']=locations.get(cause['origin_phase'],[])
    report=dict(kind='measured_dependency_diagnosis_not_prediction',ranks=run['ranks'],messages=result['messages'],
                dependency_only_critical_path_s=result['program_s'],causes=causes,
                limitation='Zero service costs isolate dependency waiting; unexplained MPI time is not assigned a hardware cause')
    if model is not None:
        functions=collections.defaultdict(list)
        for cause in result['waiting_causes']:functions[cause['function']].append(cause)
        summaries=[]
        for function,rows in sorted(functions.items()):
            worst=max(rows,key=lambda row:row['dependency_wait_s']);detail=dict(worst)
            detail['wait_location']=locations.get(worst['phase'],[])
            detail['upstream_location']=locations.get(worst['origin_phase'],[])
            summaries.append(dict(function=function,blocked_calls=len(rows),
                mean_rank_blocked_s=sum(r['dependency_wait_s'] for r in rows)/run['ranks'],worst=detail))
        report.update(is_prediction=False,calibrated_services=True,
            progress_policy=model.get('transport_progress',{}).get('kind','asynchronous'),
            receiver_progress_messages=result.get('receiver_progress_gated_messages',0),by_function=summaries,
            limitation='Observed compute plus frozen service/progress policy is a diagnostic reconstruction; blocked readiness includes service and upstream waits, not a fitted waiting curve')
        report['measured_mean_mpi_s']=statistics.fmean(row['communication']['wall_s'] for row in run['rows'])
        report['reconstructed_mean_mpi_s']=statistics.fmean(result['communication_s'])
        report['unexplained_mpi_delta_s']=report['measured_mean_mpi_s']-report['reconstructed_mean_mpi_s']
    return report
