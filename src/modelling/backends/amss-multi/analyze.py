import argparse,pathlib,subprocess,sys
from backend import read,save
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for key in ('root','collection','output'):p.add_argument('--'+key,required=True)
    a=p.parse_args();scripts=pathlib.Path(__file__).parent;out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=True)
    for name in ('01_sampling.py','02_modelling.py','03_bottlenecks.py'):
        command=[sys.executable,str(scripts/name),'--collection',a.collection,'--output',a.output]
        if name!='01_sampling.py':command+=['--root',a.root]
        subprocess.run(command,check=True,timeout=1800)
    result=dict(sampling=read(out/'01-sampling.json'),applications={})
    for app in ('lulesh','amss'):
        result['applications'][app]=dict(**read(out/f'02-{app}-models.json'),**read(out/f'03-{app}-bottlenecks.json'))
    save(out/'direct-report.json',result);print('BOTH_APPLICATIONS_MULTINODE_DIRECT_ANALYSES_COMPLETE',flush=True)
