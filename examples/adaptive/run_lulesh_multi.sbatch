#!/bin/bash
#SBATCH --job-name=pf-lulesh-multi
#SBATCH --partition=LONG
#SBATCH --nodelist=kp[101-104]
#SBATCH --nodes=4
#SBATCH --ntasks=216
#SBATCH --ntasks-per-node=54
#SBATCH --exclusive
#SBATCH --mem=64G
#SBATCH --time=00:15:00
#SBATCH --output=sampling-%j.out
#SBATCH --error=sampling-%j.err
set -euo pipefail
root="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
source "$root/examples/adaptive/case_common.sh"
run_sampling_case lulesh-multi
