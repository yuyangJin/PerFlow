"""Independent incast unit services from the original AMSS geometry."""
import argparse,os,pathlib,statistics as st,subprocess
from collect import read,save
from time_collect import app_launch
from time_model import digest
p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--output',required=True);a=p.parse_args();root=pathlib.Path(a.root);out=pathlib.Path(a.output)
geometry=root/'multinode-results/7506/geometry/P256.json';g=read(geometry)
sizes=out/'sizes.txt';sizes.write_text(str(g['processes'])+'\n'+'\n'.join(str(r['block_cells']*8) for r in g['ranks'])+'\n')
env=os.environ.copy();env.update(UCX_MEM_EVENTS='n',UCX_MEM_MMAP_HOOK_MODE='none');runs=[]
for rep in (1,2,3):
    path=out/f'incast-rep{rep}.json'
    with path.open('w') as log,(out/f'incast-rep{rep}.err').open('w') as err:
        subprocess.run(app_launch(g['processes'],out/'hostfile','amss')+[str(out/'incast'),str(sizes)],env=env,stdout=log,stderr=err,check=True,timeout=120)
    runs.append(read(path));print('INCAST',rep,runs[-1]['root_elapsed_s'],flush=True)
messages=[]
for index,message in enumerate(runs[0]['messages']):
    if any((r['messages'][index]['peer'],r['messages'][index]['field'],r['messages'][index]['bytes'])!=(message['peer'],message['field'],message['bytes']) for r in runs):raise ValueError('Incast geometry/order changed')
    messages.append(dict(message,service_s=st.median(r['messages'][index]['service_s'] for r in runs)))
save(out/'incast.json',dict(processes=g['processes'],transport=os.environ.get('TIME_AMSS_TRANSPORT','default'),
    messages=messages,root_elapsed_s=[r['root_elapsed_s'] for r in runs],geometry=dict(path=str(geometry),sha256=digest(geometry)),
    definition='Independent all-ready 24-field root collection, original block byte counts; no application measured waits',
    repetitions=[dict(path=str(out/f'incast-rep{r}.json'),sha256=digest(out/f'incast-rep{r}.json')) for r in (1,2,3)]))
