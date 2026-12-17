"""Run one original application smoke test and save its log under outputs."""
from pathlib import Path
import argparse,subprocess
def main():
 p=argparse.ArgumentParser();p.add_argument('--case',choices=['lammps','amss','lulesh'],required=True);p.add_argument('--processes',type=int,default=8);p.add_argument('--size',type=int,default=30);p.add_argument('--steps',type=int,default=300);a=p.parse_args()
 out=Path(__file__).parent/'outputs'/a.case;out.mkdir(parents=True,exist_ok=True)
 raise SystemExit('Use the platform-specific application launcher configured in examples/application/README.md')
if __name__=='__main__':main()
