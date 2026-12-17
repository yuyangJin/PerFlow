import sys,json,shutil,subprocess
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2] / "python"))
from acceptance_cli import ROOT,run
def worker(case,out,job):
    src=ROOT/'results/analysis/acceptance-inputs/v1'/case/'collections/strong/P8/rep1/baseline-timer'
    dest=out/(case+'-'+job);dest.mkdir()
    for name in ('case.input','in.lj'):
        if (src/name).exists():shutil.copy2(src/name,dest)
    (dest/'output').mkdir()
    cmd=json.loads((src/'command.json').read_text())['argv']
    with (dest/'run.log').open('w') as log:r=subprocess.run(cmd,cwd=dest,stdout=log,stderr=subprocess.STDOUT)
    text=(dest/'run.log').read_text();print(text[-2000:]);print('EXIT_CODE=',r.returncode)
    if r.returncode or {'lulesh':'Iteration count','amss':'Simulation is successfully done','lammps':'Loop time of'}[case] not in text:raise RuntimeError('Application completion check failed')
run(worker,['lulesh','amss','lammps'],8)
