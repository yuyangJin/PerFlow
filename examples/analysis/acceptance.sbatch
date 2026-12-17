#!/bin/bash
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=16
#SBATCH --time=01:00:00
#SBATCH --hint=nomultithread
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
if [[ -f analysis.env ]]; then source analysis.env; fi
if [[ -n "${PERFLOW_DEPS_DIR:-}" ]]; then
  export LD_LIBRARY_PATH="$PERFLOW_DEPS_DIR/lib:${LD_LIBRARY_PATH:-}"
fi
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python3 -u "$@"
