#!/usr/bin/env bash
#SBATCH -p LONG
#SBATCH -N 1
#SBATCH -n 16
#SBATCH --ntasks-per-node=16
#SBATCH --exclusive
#SBATCH --hint=nomultithread
#SBATCH --mem=180G
#SBATCH -t 00:20:00
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
source sampling.env
unset LD_PRELOAD
export PYTHONPATH="$PWD/python${PYTHONPATH:+:$PYTHONPATH}"
export LD_LIBRARY_PATH="$PERFLOW_DEPS_DIR/lib:${LD_LIBRARY_PATH:-}"
python3 -u examples/adaptive/npb_trace.py "$@"
