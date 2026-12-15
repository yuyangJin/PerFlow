"""Compile an AMSS analysis recipe into Python and execute its typed DAG."""
import argparse
import json
import pathlib
import subprocess
import sys
from predict import save,digest
from reports import read


def recipe(config):
    nodes=[('model','FrozenModel'),('work','EstimateWork'),('prediction','PredictComponents'),('target','LoadTarget'),
        ('validation','ValidateComponents'),('profile','SampleProfileNode'),('hotspots','ProfileHotspotsNode'),
        ('balance','ProfileBalanceNode'),('sampling','CheckSampling'),('scaling','StrongScaling'),
        ('dependencies','DependencyDiagnosis'),('report','FinalReport')]
    edges=[('model','work','model','model'),('model','prediction','model','model'),('work','prediction','events','events'),
        ('prediction','target','prediction','prediction'),('prediction','validation','prediction','prediction'),
        ('target','validation','runs','runs'),('profile','hotspots','profile','profile'),('profile','balance','profile','profile'),
        ('model','dependencies','model','model'),('target','dependencies','runs','runs'),
        ('sampling','report','sampling','sampling'),('validation','report','validation','validation'),
        ('scaling','report','scaling','scaling'),('dependencies','report','diagnosis','diagnosis'),
        ('hotspots','report','summary','hotspots'),('balance','report','summary','balance')]
    return dict(version=1,application='AMSS-NCKU',config=config,nodes=[dict(name=n,operation=o) for n,o in nodes],edges=edges)


def compile_recipe(spec,output):
    allowed={'FrozenModel','EstimateWork','PredictComponents','LoadTarget','ValidateComponents',
        'SampleProfileNode','ProfileHotspotsNode','ProfileBalanceNode','CheckSampling','StrongScaling','DependencyDiagnosis','FinalReport'}
    code=['# Generated from analysis-recipe.json; AMSS numerical code is not embedded.',
        'from workflow_nodes import *',
        'from perflow.dataflow.analysis_nodes import SampleProfileNode, ProfileHotspotsNode, ProfileBalanceNode',
        'from perflow.dataflow.graph import DataflowGraph',
        'import json, pathlib',f'config = json.loads({json.dumps(json.dumps(spec["config"]))})',
        'graph = DataflowGraph("AMSSFourIndicators")']
    names={item['name'] for item in spec['nodes']}
    if len(names)!=len(spec['nodes']) or any(not n.isidentifier() for n in names):raise ValueError('Invalid recipe node names')
    for item in spec['nodes']:
        name,op=item['name'],item['operation']
        if op not in allowed:raise ValueError('Unknown analysis primitive')
        if op=='SampleProfileNode':args='str(pathlib.Path(config["target"])/"adaptive/measurement"),config["executable"],name='+repr(name)
        elif op in ('ProfileHotspotsNode','ProfileBalanceNode'):args='name='+repr(name)
        else:args=repr(name)+',config'
        code += [f'{name} = {op}({args})',f'graph.add_node({name})']
    for source,target,source_port,target_port in spec['edges']:
        if source not in names or target not in names:raise ValueError('Unknown recipe edge endpoint')
        code.append(f'graph.connect({source},{target},{source_port!r},source_port={source_port!r},target_port={target_port!r})')
    code += [f'finish(graph,{str(output)!r})']
    return '\n'.join(code)+'\n'


def main():
    p=argparse.ArgumentParser()
    for key in ('training','target','model','executable','pilot','output'):p.add_argument('--'+key,required=True)
    a=p.parse_args();out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=True)
    spec=recipe(vars(a));save(out/'analysis-recipe.json',spec)
    generated=out/'generated_analysis.py';generated.write_text(compile_recipe(spec,out))
    # Script lives alongside the backends in the immutable job snapshot.
    import os
    env=os.environ.copy();env['PYTHONPATH']=str(pathlib.Path(__file__).parent)+os.pathsep+env.get('PYTHONPATH','')
    with (out/'generated-analysis.log').open('w') as log:
        subprocess.run([sys.executable,str(generated)],env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=180)
    report=read(out/'workflow-report.json')
    checks=dict(sampling=report['sampling']==read(out/'01-sampling.json'),
        prediction=report['prediction']==read(out/'02-prediction.json'),
        bottlenecks=report['bottlenecks']==read(out/'03-bottlenecks.json'),
        all_nodes_completed=read(out/'workflow-graph.json')['all_completed'])
    save(out/'04-workflow-checks.json',dict(passed=all(checks.values()),checks=checks,
        generated_code_sha256=digest(generated),nodes=len(spec['nodes']),edges=len(spec['edges']),
        scope='AMSS-specific analysis recipe emits and executes Python with PerFlow typed nodes; backend equality verified'))
    if not all(checks.values()):raise ValueError('Generated workflow differs from direct analysis')
    print('AMSS_GENERATED_HIGH_LEVEL_WORKFLOW_COMPLETE',checks)


if __name__=='__main__':main()
