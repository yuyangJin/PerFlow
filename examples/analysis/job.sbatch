#!/bin/bash
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=16
#SBATCH --time=01:00:00
#SBATCH --exclusive
#SBATCH --hint=nomultithread
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 UCX_MEM_EVENTS=n UCX_MEM_MMAP_HOOK_MODE=none
if [[ -f analysis.env ]]; then source analysis.env; fi
export LD_LIBRARY_PATH="${PERFLOW_DEPS_DIR:?set PERFLOW_DEPS_DIR in analysis.env}/lib:${LD_LIBRARY_PATH:-}"
python3 -u "$@"
