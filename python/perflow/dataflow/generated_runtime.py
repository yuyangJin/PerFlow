"""Execute generated graphs and persist node-level execution evidence."""
import argparse
import hashlib
import json
from pathlib import Path
import time
import traceback
from .executor import GraphExecutor,ParallelExecutor


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def save(path,value):Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def execute_generated(build_graph,outputs,source_path):
    parser=argparse.ArgumentParser(description='Execute a generated PerFlow analysis program')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--parallel',action='store_true')
    args=parser.parse_args()
    source=Path(source_path).resolve();manifest=json.loads((source.parent/'manifest.json').read_text(encoding='utf-8'))
    if source.name!=manifest['generated_file'] or digest(source)!=manifest['generated_sha256']:
        raise ValueError('Generated analysis source differs from the compilation manifest')
    for name,key in [('workflow.json','workflow_sha256'),('bindings.json','bindings_sha256'),('plan.json','plan_sha256')]:
        if digest(source.parent/name)!=manifest[key]:raise ValueError('Compilation inputs changed: '+name)
    package=Path(__file__).resolve().parents[1]
    def verify_backends():
        for row in manifest.get('backend_sources',[]):
            if digest(package/row['path'])!=row['sha256']:raise ValueError('Analysis backend source changed: '+row['path'])
    verify_backends()
    output=args.output.resolve()
    if output.exists():raise ValueError('Generated execution output must be a new directory')
    if output==source.parent or source.parent in output.parents:raise ValueError('Execution output must be separate from generated sources')
    output.mkdir(parents=True)
    started=time.perf_counter();graph=None
    executor=ParallelExecutor(max_workers=2) if args.parallel else GraphExecutor()
    executor.set_progress_callback(lambda done,total,name:print(f'GENERATED_NODE {done}/{total} {name}',flush=True))
    try:
        graph,nodes=build_graph(output)
        results=graph.execute(executor=executor)
        verify_backends()
        exported={alias:results[nodes[target.split('.')[0]].node_id][target.split('.')[1]] for alias,target in outputs.items()}
        save(output/'results.json',dict(schema=1,workflow=graph.name,outputs=exported))
        for alias,value in exported.items():save(output/('output-'+alias+'.json'),value)
        times=executor.get_execution_times()
        record=dict(passed=True,workflow=graph.name,generated_file=str(source),generated_sha256=digest(source),
            workflow_sha256=manifest['workflow_sha256'],bindings_sha256=manifest['bindings_sha256'],
            backend_sources=manifest.get('backend_sources',[]),
            nodes=[dict(name=node.name,state=node.state.value,elapsed_s=times.get(node.node_id)) for node in graph.nodes],
            edges=len(graph.edges),elapsed_s=time.perf_counter()-started,executor=type(executor).__name__)
        save(output/'execution.json',record)
        from .reporting import export_execution_report
        export_execution_report(output,graph,record,exported,source)
        print('GENERATED_ANALYSIS_READY='+str(output/'results.json'),flush=True)
    except Exception as error:
        save(output/'failure.json',dict(passed=False,error=str(error),traceback=traceback.format_exc(),
            nodes=[dict(name=node.name,state=node.state.value) for node in graph.nodes] if graph else []))
        raise
