"""Run original dataflow API checks and generated-program regressions under Slurm."""
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Submit framework tests through Slurm')
for name in ('test_dataflow.py','test_dataflow_analysis.py','test_dataflow_codegen.py','test_highlevel.py'):
    print('TEST_SUITE='+name,flush=True)
    subprocess.run([sys.executable,str(ROOT/'tests'/name)],cwd=ROOT,check=True)
print('CODEGEN_REGRESSIONS_PASS',flush=True)
