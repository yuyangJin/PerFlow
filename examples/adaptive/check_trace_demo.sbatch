#!/usr/bin/env bash
#SBATCH --job-name=pf-demo-syntax
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --mem=1G
#SBATCH --time=00:01:00
#SBATCH --output=trace-demo-syntax-%j.out
#SBATCH --error=trace-demo-syntax-%j.err
set -euo pipefail
root="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
python3 -m py_compile "$root/examples/adaptive/trace_demo.py"
bash -n "$root/examples/adaptive/trace_demo.sbatch"
bash -n "$root/examples/adaptive/build_demo_runtime.sbatch"
echo TRACE_DEMO_SYNTAX_OK
