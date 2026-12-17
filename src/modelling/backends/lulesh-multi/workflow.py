"""Generate and execute a typed two-application analysis program."""
import argparse,json,os,pathlib,subprocess,sys
from backend import save

def generate(config,output):
    nodes=[('collection','Collection',None),('sampling','Sampling',None)]
    edges=[('collection','sampling','runs','runs')]
    for app in ('lulesh','amss'):
        nodes.extend((app+'_'+name,operation,app) for name,operation in [('profile','Profile'),('time_model','TimeModel'),('volume_model','VolumeModel'),('scalability','Scalability'),('hotspots','ProfileHotspotsNode'),('balance','ProfileBalanceNode')])
        for name in ('profile','time_model','volume_model','scalability'):edges.append(('collection',app+'_'+name,'runs','runs'))
        for name in ('hotspots','balance'):edges.append((app+'_profile',app+'_'+name,'profile','profile'))
    nodes.append(('report','Report',None));edges.append(('sampling','report','report','sampling'))
    for app in ('lulesh','amss'):
        for name in ('time_model','volume_model','scalability','hotspots','balance'):
            edges.append((app+'_'+name,'report','summary' if name in ('hotspots','balance') else 'report',app+'_'+name))
    save(output/'workflow-spec.json',dict(nodes=[dict(name=n,operation=o,application=a) for n,o,a in nodes],edges=edges,config=config))
    code=['# Generated analysis program; no numerical application code.',
        'from workflow_nodes import *','from perflow.dataflow.analysis_nodes import ProfileHotspotsNode,ProfileBalanceNode',
        'from perflow.dataflow.graph import DataflowGraph','from backend import read',
        f'config=read({str(output/"workflow-spec.json")!r})["config"]','graph=DataflowGraph("TwoApplicationsFourNodes")']
    for name,operation,app in nodes:
        args=f'name={name!r}' if operation.startswith('Profile') and operation!='Profile' else f'{name!r},config'+(f',{app!r}' if app else '')
        code += [f'{name}={operation}({args})',f'graph.add_node({name})']
    for source,target,sp,tp in edges:code.append(f'graph.connect({source},{target},{sp!r},source_port={sp!r},target_port={tp!r})')
    code.append('finish(graph,config)');path=output/'generated_analysis.py';path.write_text('\n'.join(code)+'\n');return path

def main():
    p=argparse.ArgumentParser()
    for key in ('root','collection','output'):p.add_argument('--'+key,required=True)
    p.add_argument('--amss-volume-model');p.add_argument('--native-cache-root')
    a=p.parse_args();config=vars(a);out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=True);path=generate(config,out)
    env=os.environ.copy();env['PYTHONPATH']=str(pathlib.Path(__file__).parent)+os.pathsep+env.get('PYTHONPATH','')
    with (out/'generated-analysis.log').open('w') as log:subprocess.run([sys.executable,str(path)],env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=1500)

if __name__=='__main__':main()
