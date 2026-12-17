"""Trace dependency waits to the computation that makes their data ready."""
import pathlib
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


def analyze(directory,executable,top_n=20):
    run=directory if isinstance(directory,dict) else load_run(directory)
    directory=run['directory'];locations={}
    for rank,events in enumerate(run['traces']):
        contexts=context_locations(directory,rank,executable)
        for event in events:
            frames=contexts.get(event['context'],[]) if event['function']!='COMPUTE_TAIL' else []
            phase=event['function']+'@'+';'.join('%s:%s:%d'%(f['function'],f['file'],f['line']) for f in frames)
            event['phase']=phase; locations[phase]=frames
    graph,result=build_mpi_graph(run['traces'],lambda r,e:e['compute_s'],lambda r,e:0,
                                 lambda s,r,p:0,lambda e,p:0,diagnostics=True)
    causes=result['waiting_causes'][:top_n]
    for cause in causes:
        cause['wait_location']=locations.get(cause['phase'],[])
        cause['upstream_location']=locations.get(cause['origin_phase'],[])
    return dict(kind='measured_dependency_diagnosis_not_prediction',ranks=run['ranks'],messages=result['messages'],
                dependency_only_critical_path_s=result['program_s'],causes=causes,
                limitation='Zero service costs isolate dependency waiting; unexplained MPI time is not assigned a hardware cause')
