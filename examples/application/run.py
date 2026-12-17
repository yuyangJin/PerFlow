import sys,json,subprocess
import os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2] / "python"))
from acceptance_cli import ROOT,run
def worker(case,out,job):
    src=ROOT/'results/analysis/acceptance-inputs/v1'/case/'collections/strong/P8/rep1/baseline-timer'
    dest=out/(case+'-'+job)
    cmd = json.loads((src / 'command.json').read_text())['argv']
    if case == 'amss':
        input_path = ROOT / 'scripts/application/amss.input'
        cmd[cmd.index('case.input')] = os.path.relpath(input_path, dest)
        (dest / 'output').mkdir()
    elif case == 'lammps':
        (dest / 'output').mkdir()
        cmd[cmd.index('-in') + 1] = str(src / 'in.lj')
        cmd.extend(['-log', 'output/log.lammps'])
    workdir = dest
    if case == 'lulesh':
        workdir = dest / 'output'
        workdir.mkdir()
        executable = next(i for i, arg in enumerate(cmd) if Path(arg).name == 'lulesh2.0')
        cmd[executable] = str(ROOT / 'build/application/lulesh-viz/lulesh2.0')
        cmd.append('-v')
    r=subprocess.run(cmd,cwd=workdir)
    if case == 'lulesh' and r.returncode == 0:
        if not any(p.stat().st_size for p in workdir.glob('lulesh_plot_c*')):
            raise RuntimeError('LULESH visualization output is missing')
    text=(dest/'run.log').read_text();print('EXIT_CODE=',r.returncode)
    if r.returncode or {'lulesh':'Iteration count','amss':'Simulation is successfully done','lammps':'Loop time of'}[case] not in text:raise RuntimeError('Application completion check failed')
run(worker,['lulesh','amss','lammps'],8,application_log=True)
