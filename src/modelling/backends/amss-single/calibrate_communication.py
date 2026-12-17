"""Independent MPI calibration, preceded by an uninstrumented AMSS check."""
import argparse,os,pathlib,subprocess
from collect import mpi,run,read_run
from predict import save
def main():
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--output',required=True)
    a=p.parse_args();root=pathlib.Path(a.root);out=pathlib.Path(a.output)
    baseline=run(root/'amss-results/7480/bin/ABE',out/'baseline',8,12)
    sizes=sorted({e['bytes'] for steps in (12,24) for r in read_run(root/f'amss-results/7482/trace_{steps}',True)['ranks']
        for e in r['events'] if e['function'] in ('Send','Recv','Isend','Irecv')})
    env=os.environ.copy();env.pop('LD_PRELOAD',None);env.update(UCX_MEM_EVENTS='n',UCX_MEM_MMAP_HOOK_MODE='none')
    with (out/'communication-calibration.json').open('w') as log,(out/'calibration.err').open('w') as err:
        subprocess.run(mpi(8)+[str(out/'bin/comm_calibration')]+list(map(str,sizes)),env=env,stdout=log,stderr=err,check=True,timeout=180)
    save(out/'calibration-protocol.json',dict(training_job=7482,application_baseline=baseline,
        application_target_data_used=False,purpose='Progress and batch costs; no application wait-time fit'))
    print('AMSS_INDEPENDENT_COMMUNICATION_CALIBRATION_COMPLETE',flush=True)
if __name__=='__main__':main()
