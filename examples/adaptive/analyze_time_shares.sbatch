#!/bin/bash
#SBATCH --job-name=pf-time-shares
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --mem=16G
#SBATCH --time=00:05:00
#SBATCH --output=sampling-shares-%j.out
#SBATCH --error=sampling-shares-%j.err
set -euo pipefail
repo="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
source "$repo/examples/adaptive/case_common.sh"
python3 "$repo/examples/adaptive/analyze_time_shares.py" "${1:?Pass an existing timeline result directory}" \
  "$repo/results/adaptive/time-shares/lulesh-single/$SLURM_JOB_ID"
