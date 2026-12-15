#!/bin/bash
#SBATCH --job-name=pf-lulesh-single
#SBATCH --partition=LONG
#SBATCH --nodelist=kp101
#SBATCH --nodes=1
#SBATCH --ntasks=8
#SBATCH --exclusive
#SBATCH --mem=32G
#SBATCH --time=00:15:00
#SBATCH --output=sampling-%j.out
#SBATCH --error=sampling-%j.err
set -euo pipefail
root="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
source "$root/examples/adaptive/case_common.sh"
run_sampling_case lulesh-single
