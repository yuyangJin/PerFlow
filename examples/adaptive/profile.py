import sys,subprocess,os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2] / "python"))
from acceptance_cli import ROOT,run
sys.path.insert(0,str(ROOT/"python"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/adaptive"))
from npb_trace import CLASSES
def worker(case,out,job):
    env=dict(os.environ,PERFLOW_REPO_ROOT=str(ROOT),SLURM_SUBMIT_DIR=str(ROOT))
    if case in CLASSES:
        subprocess.run(['bash','scripts/adaptive/npb_trace.sbatch',case,str(ROOT/'results/adaptive/npb/build-8457/NPB3.4/NPB3.4-MPI/bin')],cwd=ROOT,env=env,check=True)
        folder=ROOT/'results/adaptive/npb'/case/job
    else:
        subprocess.run(['bash','scripts/adaptive/trace_demo.sbatch','--app',case,'--output-root',str(out)],cwd=ROOT,env=env,check=True)
        folder=next(out.glob('*/'+job))
        from trace_pies import report
        (folder/'sampling-pies.html').write_text(report(folder))
    import shutil
    shutil.copy2(folder/'sampling-pies.html',out/(case+'-'+job+'.html'))
run(worker,['amss','lulesh',*CLASSES],lambda a:16 if a in CLASSES else 8)
