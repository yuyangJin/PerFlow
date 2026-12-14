#!/bin/bash
#SBATCH --job-name=perflow-indicators
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=64
#SBATCH --cpus-per-task=1
#SBATCH --exclusive
#SBATCH --mem=128G
#SBATCH --time=00:45:00
#SBATCH --output=indicators-%j.out
#SBATCH --error=indicators-%j.err
set -euo pipefail
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
# sbatch copies this file; resolve the scripts using the submission directory.
HERE="$SLURM_SUBMIT_DIR"
export PERFLOW_INDICATOR_RESULTS="${PERFLOW_INDICATOR_RESULTS:-${PERFLOW_PLATFORM_ROOT:-/A/u/shuixr/perflow-platform-20261213}/indicator-results/$SLURM_JOB_ID}"
mkdir -p "$PERFLOW_INDICATOR_RESULTS"
for script in 01_adaptive.sh collect_scales.sh 02_modelling.sh 03_bottlenecks.sh 04_dataflow.sh; do
    echo "START $script $(date -Is)"
    bash "$HERE/$script"
    echo "PASS $script $(date -Is)"
done
