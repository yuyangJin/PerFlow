"""New 192-rank four-node run, after the source-volume prediction was frozen."""
import argparse,datetime,pathlib,subprocess,os
from collect import run,launch
from amss_volume_model import read,save,digest
from amss_volume_validate import frozen,check
def main():
    p=argparse.ArgumentParser()
    for key in ('root','model-job','output','hostfile'):p.add_argument('--'+key,required=True)
    a=p.parse_args();root=pathlib.Path(a.root);out=pathlib.Path(a.output);scripts=pathlib.Path(__file__).parent
    model_dir=root/f'multinode-results/{a.model_job}';model,record,module=frozen(model_dir)
    start=datetime.datetime.now(datetime.timezone.utc).isoformat()
    if start<=record['created_utc']:raise ValueError('Target must follow prediction freeze')
    save(out/'prospective-record.json',dict(started_utc=start,model_job=a.model_job,freeze=record,processes=192,nodes=4,
        cells=128,steps=12,order=['baseline','comm'],prediction_limit_pct=10))
    env=os.environ.copy();env.update(UCX_MEM_EVENTS='n',UCX_MEM_MMAP_HOOK_MODE='none')
    with (out/'placement.json').open('w') as log,(out/'placement.log').open('w') as err:
        subprocess.run(launch(192,a.hostfile)+[str(out/'bin/hello')],env=env,stdout=log,stderr=err,check=True,timeout=120)
    if not read(out/'placement.json')['passed']:raise ValueError('192 rank physical placement/payload check failed')
    baseline=run(root,out,scripts,pathlib.Path(a.hostfile),'amss',192,128,'baseline')
    measured=run(root,out,scripts,pathlib.Path(a.hostfile),'amss',192,128,'comm')
    result=check(model_dir,192,out/'amss/P192/comm/measurement')
    result.update(paired_overhead_pct=measured['overhead_pct'],baseline_s=baseline['application_s'],comm_s=measured['application_s'],
        note='Full communication collector time is not an independent timing reference')
    save(out/'prospective-validation.json',result);print('NEW_192_RANK_VOLUME_VALIDATION',result['largest_absolute_error_pct'],result['all_ranks_exact'],result['all_contexts_exact'],flush=True)
    frozen(model_dir)
if __name__=='__main__':main()
