#!/bin/bash
#SBATCH --job-name=pf-trace-pies
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --mem=16G
#SBATCH --time=00:45:00
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
unset LD_PRELOAD
export PYTHONPATH="$PWD/python${PYTHONPATH:+:$PYTHONPATH}"
python3 examples/adaptive/trace_pies.py "${1:?请指定采集作业号或结果目录}"
