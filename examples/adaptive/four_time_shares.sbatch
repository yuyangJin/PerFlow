#!/bin/bash
#SBATCH --job-name=pf-four-shares
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --mem=4G
#SBATCH --time=00:03:00
#SBATCH --output=sampling-four-shares-%j.out
#SBATCH --error=sampling-four-shares-%j.err
set -euo pipefail
repo="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
source "$repo/examples/adaptive/case_common.sh"
python3 "$repo/examples/adaptive/analyze_time_shares.py" --four-configurations \
  "${1:?Pass a four-case input manifest}" "$repo/results/adaptive/time-shares/four-configurations/$SLURM_JOB_ID"
