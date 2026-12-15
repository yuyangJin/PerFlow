#!/bin/bash
#SBATCH --job-name=pf-trace-analysis
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=32G
#SBATCH --time=00:30:00
#SBATCH --output=sampling-analysis-%j.out
#SBATCH --error=sampling-analysis-%j.err
set -euo pipefail
repo="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
source "$repo/examples/adaptive/case_common.sh"
python3 "$repo/examples/adaptive/compare_traces.py" "${1:?Pass a comparison result directory}"
