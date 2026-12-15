"""Verify the corrected adapter in the existing two-application typed workflow."""
import argparse,copy,pathlib,subprocess,sys,os
import backend
from workflow import generate
def main():
    p=argparse.ArgumentParser()
    for key in ('root','model-job','output'):p.add_argument('--'+key,required=True)
    a=p.parse_args();root=pathlib.Path(a.root);out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=True)
    config=dict(root=str(root),collection=str(root/'multinode-results/7500'),output=str(out),
        native_cache_root=str(root/'multinode-results/7501'),amss_volume_model=str(root/f'multinode-results/{a.model_job}'))
    data=backend.load(config);result=copy.deepcopy(backend.read(root/'multinode-results/7501/direct-report.json'))
    result['applications']['amss']['volume_model']=backend.volume(data,config,'amss',reuse=True)
    backend.save(out/'02-amss-models.json',{key:result['applications']['amss'][key] for key in ('time_model','volume_model')})
    backend.save(out/'direct-report.json',result)
    path=generate(config,out);env=os.environ.copy();env['PYTHONPATH']=str(pathlib.Path(__file__).parent)+os.pathsep+env.get('PYTHONPATH','')
    with (out/'generated-analysis.log').open('w') as log:subprocess.run([sys.executable,str(path)],env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=900)
    checks=backend.read(out/'04-workflow-checks.json')
    if not checks['passed']:raise ValueError('Corrected model integration differs from direct analysis')
    print('AMSS_CORRECTED_VOLUME_IN_FULL_WORKFLOW_PASSED',checks['nodes'],checks['edges'],flush=True)
if __name__=='__main__':main()
