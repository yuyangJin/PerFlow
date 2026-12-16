"""Compile declarative analysis graphs into inspectable standalone Python programs."""
import inspect
import json
import keyword
from pathlib import Path
import re
from . import analysis_nodes as ops
from .graph import DataflowGraph

OPERATIONS = {
    'load_work_runs': ops.WorkRunsNode,
    'load_sample_profile': ops.SampleProfileNode,
    'find_profile_hotspots': ops.ProfileHotspotsNode,
    'analyze_profile_balance': ops.ProfileBalanceNode,
    'analyze_work_scalability': ops.WorkScalabilityNode,
    'model_components': ops.TrainComponentsNode,
    'calibrate_mpi_progress': ops.CalibrateMPIProgressNode,
    'apply_mpi_progress': ops.ApplyMPIProgressNode,
    'load_frozen_model': ops.FrozenModelNode,
    'predict_components': ops.PredictComponentsNode,
    'validate_predictions': ops.ValidatePredictionNode,
    'load_sampling_results': ops.SamplingCollectionNode,
    'verify_sampling': ops.AdaptiveAcceptanceNode,
    'verify_phase_response': ops.PhaseResponseNode,
    'report_analysis': ops.AnalysisReportNode,
    'load_control_runs': ops.ControlRunsNode,
    'analyze_control_balance': ops.ControlBalanceNode,
    'analyze_control_scalability': ops.ControlScalabilityNode,
    'load_dependency_trace': ops.DependencyTraceNode,
    'diagnose_waits': ops.WaitCauseNode,
    'load_frozen_prediction': ops.FrozenPredictionNode,
    'extract_work_components': ops.ExtractComponentsNode,
    'analyze_component_balance': ops.ComponentBalanceNode,
    'analyze_component_scalability': ops.ComponentScalabilityNode,
    'validate_component_details': ops.ComponentValidationNode,
    'read_trace_evidence': ops.TraceEvidenceNode,
    'read_archive_evidence': ops.ArchiveEvidenceNode,
    'function_vertices': ops.FunctionVerticesNode,
    'filter_vertices': ops.FilterVerticesNode,
    'hotspot_vertices': ops.HotspotVerticesNode,
    'imbalance_vertices': ops.ImbalanceVerticesNode,
    'breakdown_vertices': ops.BreakdownVerticesNode,
    'analyze_hardware': ops.HardwareEvidenceNode,
    'analyze_evidence_scalability': ops.ScalingEvidenceNode,
    'compare_run_evidence': ops.MergeEvidenceNode,
}
WRITE_PARAMETERS = {
    'model_components': ('freeze_path',),
    'apply_mpi_progress': ('freeze_path',),
    'report_analysis': ('output_path',),
    'read_trace_evidence': ('output_path',),
    'read_archive_evidence': ('output_path',),
    'compare_run_evidence': ('output_path',),
}


def identifier(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',value) or keyword.iskeyword(value):
        raise ValueError('Invalid workflow identifier: '+str(value))
    return value


def artifact_path(root,relative):
    if not isinstance(relative,str) or not relative:raise ValueError('Output artifact requires a relative filename')
    path=Path(relative)
    if not path.parts or path.is_absolute() or '..' in path.parts:raise ValueError('Output artifact must remain inside the analysis output directory')
    target=(Path(root)/path).resolve()
    if not target.is_relative_to(Path(root).resolve()):raise ValueError('Output artifact escapes output directory')
    if path.parts[0] in ('execution.json','results.json','failure.json') or path.parts[0].startswith('output-'):
        raise ValueError('Output artifact collides with a runtime report')
    return str(target)


def resolve_outputs(value,root):
    if isinstance(value,dict):
        if set(value)=={'$output'}:return artifact_path(root,value['$output'])
        return {key:resolve_outputs(item,root) for key,item in value.items()}
    if isinstance(value,list):return [resolve_outputs(item,root) for item in value]
    return value


def bind_inputs(value,bindings):
    if isinstance(value,dict):
        if set(value)=={'$input'}:
            key=value['$input']
            if key not in bindings:raise ValueError('Missing input binding: '+str(key))
            result=bindings[key]
            if isinstance(result,dict) and any(k.startswith('$') for k in result):
                raise ValueError('Input values cannot supply output or code-generation directives')
            return result
        return {key:bind_inputs(item,bindings) for key,item in value.items()}
    if isinstance(value,list):return [bind_inputs(item,bindings) for item in value]
    return value


def endpoint(value):
    if not isinstance(value,str) or value.count('.')!=1:raise ValueError('Endpoint must be node.port')
    name,port=value.split('.')
    return identifier(name),identifier(port)


def normalize(spec,bindings):
    # Round-trip rejects non-JSON values and NaN, before invoking any node constructors.
    spec=json.loads(json.dumps(spec,allow_nan=False));bindings=json.loads(json.dumps(bindings,allow_nan=False))
    if not isinstance(spec,dict) or not isinstance(bindings,dict):raise ValueError('Workflow and bindings must be JSON objects')
    if spec.get('schema')!=1 or not isinstance(spec.get('name'),str) or not spec['name']:raise ValueError('Workflow schema=1 and a name are required')
    if set(spec)-{'schema','name','inputs','nodes','edges','outputs'}:raise ValueError('Unknown workflow fields')
    declared=spec.get('inputs',{})
    if not isinstance(declared,dict) or not isinstance(spec.get('nodes'),list) or not isinstance(spec.get('edges',[]),list) or not isinstance(spec.get('outputs'),dict):
        raise ValueError('Invalid workflow inputs, nodes, edges or outputs structure')
    if set(bindings)!=set(declared):raise ValueError('Input bindings must exactly match the workflow inputs')
    kinds={'path':str,'string':str,'int':int,'number':(int,float),'bool':bool,'list':list,'dict':dict}
    for key,kind in declared.items():
        identifier(key)
        if not isinstance(kind,str) or kind not in kinds or not isinstance(bindings[key],kinds[kind]) or (kind in ('int','number') and isinstance(bindings[key],bool)):
            raise ValueError('Invalid input type: '+key)
    graph=DataflowGraph(spec['name']);nodes={};definitions=[]
    for row in spec.get('nodes',[]):
        if not isinstance(row,dict) or not {'id','operation'}<=set(row):raise ValueError('Each node requires an id and an operation')
        if set(row)-{'id','operation','parameters'}:raise ValueError('Unknown node fields')
        name=identifier(row['id']);operation=row['operation']
        if name in nodes:raise ValueError('Duplicate node identifier: '+name)
        if not isinstance(operation,str) or operation not in OPERATIONS:raise ValueError('Unsupported analysis operation: '+str(operation))
        params=bind_inputs(row.get('parameters',{}),bindings)
        if not isinstance(params,dict) or 'name' in params:raise ValueError('Node name is determined by its identifier')
        for key in WRITE_PARAMETERS.get(operation,()):
            value=params.get(key)
            if value is not None and not (isinstance(value,dict) and set(value)=={'$output'}):
                raise ValueError('Writable parameter must use an explicit $output artifact: '+key)
        cls=OPERATIONS[operation];resolved=resolve_outputs(params,Path('/generated-analysis-output'))
        try:inspect.signature(cls).bind(**resolved,name=name)
        except TypeError as error:raise ValueError('Invalid parameters for '+operation+': '+str(error)) from error
        node=cls(**resolved,name=name);nodes[name]=node;graph.add_node(node)
        definitions.append(dict(id=name,operation=operation,parameters=params))
    if not nodes:raise ValueError('Workflow requires at least one analysis node')
    edges=[]
    for row in spec.get('edges',[]):
        if not isinstance(row,dict) or set(row)!={'from','to'}:raise ValueError('An edge requires from/to endpoints')
        source,source_port=endpoint(row['from']);target,target_port=endpoint(row['to'])
        if source not in nodes or target not in nodes:raise ValueError('Edge references an unknown node')
        graph.connect(nodes[source],nodes[target],source_port,source_port=source_port,target_port=target_port)
        edges.append(dict(row))
    graph.validate()
    outputs=spec.get('outputs',{})
    if not outputs:raise ValueError('At least one named result is required')
    for alias,target in outputs.items():
        identifier(alias);name,port=endpoint(target)
        if name not in nodes or port not in nodes[name].outputs:raise ValueError('Unknown workflow result: '+target)
    return dict(schema=1,name=spec['name'],nodes=definitions,edges=edges,outputs=outputs,
        topological_order=[node.name for node in graph.topological_sort()])


def compile_workflow(spec,bindings,directory):
    """Validate and emit concrete node construction, wiring and execution code."""
    from .generated_runtime import digest,save
    plan=normalize(spec,bindings);directory=Path(directory).resolve()
    if directory.exists():raise ValueError('Refuse to overwrite generated analysis code')
    lines=[
        '# Generated by PerFlow. Application source is not edited or embedded.',
        'import json',
        'from perflow.dataflow import DataflowGraph',
        'from perflow.dataflow import analysis_nodes as ops',
        'from perflow.dataflow.codegen import resolve_outputs',
        'from perflow.dataflow.generated_runtime import execute_generated',
        '',
        'def build_graph(output_root):',
        '    graph = DataflowGraph('+repr(plan['name'])+')',
    ]
    for row in plan['nodes']:
        cls=OPERATIONS[row['operation']]
        params=repr(json.dumps(row['parameters'],ensure_ascii=True,allow_nan=False))
        lines+=['    node_'+row['id']+' = ops.'+cls.__name__+'(**resolve_outputs(json.loads('+params+'), output_root), name='+repr(row['id'])+')',
                '    graph.add_node(node_'+row['id']+')']
    for edge in plan['edges']:
        source,src=endpoint(edge['from']);target,dst=endpoint(edge['to'])
        lines+=['    graph.connect(node_'+source+', node_'+target+', '+repr(src)+', source_port='+repr(src)+', target_port='+repr(dst)+')']
    lines+=['    return graph, {'+', '.join(repr(row['id'])+': node_'+row['id'] for row in plan['nodes'])+'}',
            '',"if __name__ == '__main__':",'    execute_generated(build_graph, json.loads('+repr(json.dumps(plan['outputs']))+'), __file__)', '']
    code='\n'.join(lines)
    compile(code,'generated_analysis.py','exec')
    directory.mkdir(parents=True)
    save(directory/'workflow.json',spec);save(directory/'bindings.json',bindings);save(directory/'plan.json',plan)
    path=directory/'generated_analysis.py';path.write_text(code,encoding='utf-8')
    manifest=dict(schema=1,generated_file=path.name,generated_sha256=digest(path),
        workflow_sha256=digest(directory/'workflow.json'),bindings_sha256=digest(directory/'bindings.json'),
        plan_sha256=digest(directory/'plan.json'),nodes=len(plan['nodes']),edges=len(plan['edges']))
    package=Path(__file__).resolve().parents[1]
    manifest['backend_sources']=[dict(path=str(p.relative_to(package)),sha256=digest(p)) for p in sorted(package.rglob('*.py'))]
    save(directory/'manifest.json',manifest)
    return manifest
