#!/bin/bash
#SBATCH --job-name=pf-trace-compare
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=8
#SBATCH --exclusive
#SBATCH --mem=96G
#SBATCH --time=00:30:00
#SBATCH --output=sampling-compare-%j.out
#SBATCH --error=sampling-compare-%j.err
set -euo pipefail
repo="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
source "$repo/examples/adaptive/case_common.sh"
python3 "$repo/examples/adaptive/compare_sampling.py" --root "$repo" --case "${1:?Pass a case name}"
