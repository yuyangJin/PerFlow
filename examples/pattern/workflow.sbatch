#!/bin/bash
#SBATCH --job-name=pf-pattern-workflow
#SBATCH --partition=LONG
#SBATCH --time=00:30:00
#SBATCH --hint=nomultithread
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
if [[ -f sampling.env ]]; then source sampling.env; fi
unset LD_PRELOAD
export LD_LIBRARY_PATH="${PERFLOW_DEPS_DIR:?}/lib:${LD_LIBRARY_PATH:-}"
export PYTHONPATH="$PWD/python:${PYTHONPATH:-}"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python3 -u "$@"
