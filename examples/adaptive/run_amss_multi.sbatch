#!/bin/bash
#SBATCH --job-name=pf-amss-multi
#SBATCH --partition=LONG
#SBATCH --nodelist=kp[101-104]
#SBATCH --nodes=4
#SBATCH --ntasks=256
#SBATCH --ntasks-per-node=64
#SBATCH --exclusive
#SBATCH --mem=96G
#SBATCH --time=00:15:00
#SBATCH --output=sampling-%j.out
#SBATCH --error=sampling-%j.err
set -euo pipefail
root="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
source "$root/examples/adaptive/case_common.sh"
run_sampling_case amss-multi
