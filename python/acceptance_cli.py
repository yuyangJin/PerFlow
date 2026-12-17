import argparse,os,shlex,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def run(worker,cases,tasks):
    p=argparse.ArgumentParser();p.add_argument('--case',choices=cases,required=True);p.add_argument('--worker',action='store_true',help=argparse.SUPPRESS);a=p.parse_args()
    script=Path(sys.argv[0]).resolve();out=script.parent/'outputs';out.mkdir(exist_ok=True)
    if a.worker:
        job=os.environ['SLURM_JOB_ID'];worker(a.case,out,job);return
    cmd=shlex.join([sys.executable,'-u',str(script),'--case',a.case,'--worker'])
    setup='set -eu; source analysis.env; export LD_LIBRARY_PATH="$PERFLOW_DEPS_DIR/lib:${LD_LIBRARY_PATH:-}" OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 UCX_MEM_EVENTS=n UCX_MEM_MMAP_HOOK_MODE=none PYTHONPATH="$PWD/python"; unset LD_PRELOAD; '
    label=a.case+'-'+script.stem
    subprocess.run(['sbatch','--wait','--exclusive','-p','LONG','-N1','-n',str(tasks(a.case) if callable(tasks) else tasks),'--hint=nomultithread','-t','02:00:00','-J',label,'-o',str(out/(label+'-%j.log')),'--wrap','bash -c '+shlex.quote(setup+cmd)],cwd=ROOT,check=True)
