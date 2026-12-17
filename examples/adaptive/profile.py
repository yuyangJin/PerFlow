"""Third-party sampling acceptance entry point."""
import argparse, subprocess, sys
from pathlib import Path
def main():
 p=argparse.ArgumentParser();p.add_argument('--case',required=True);p.add_argument('--nodes',type=int,default=1);p.add_argument('--processes',type=int,default=8);p.add_argument('--size',type=int,default=30);p.add_argument('--steps',type=int,default=300);a=p.parse_args()
 out=Path(__file__).parent/'outputs'/a.case;out.mkdir(parents=True,exist_ok=True)
 argv=[sys.executable,str(Path(__file__).with_name('trace_demo.py')),'--app',a.case,'--nodes',str(a.nodes),'--processes',str(a.processes),'--size',str(a.size),'--steps',str(a.steps),'--output',str(out)]
 raise SystemExit(subprocess.call(argv))
if __name__=='__main__':main()
