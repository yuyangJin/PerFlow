#!/bin/bash
#SBATCH --job-name=pf-timeline
#SBATCH --partition=LONG
#SBATCH --nodelist=kp101
#SBATCH --nodes=1
#SBATCH --ntasks=8
#SBATCH --exclusive
#SBATCH --mem=64G
#SBATCH --time=00:15:00
#SBATCH --output=sampling-timeline-%j.out
#SBATCH --error=sampling-timeline-%j.err
set -euo pipefail
repo="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
export PERFLOW_REPO_ROOT="$repo"
source "$repo/examples/adaptive/case_common.sh"
# Preserve the earlier verified artifact before building the optional diagnostic.
mkdir -p "$repo/results/adaptive/evidence-libraries"
library="$repo/build/adaptive/lib/libperflow_mpi_adaptive_sampler.so"
sha=$(sha256sum "$library");sha=${sha%% *}
cp -n "$library" "$repo/results/adaptive/evidence-libraries/$sha.so"
cmake --build "$repo/build/adaptive" --target perflow_mpi_adaptive_sampler -j4
python3 "$repo/examples/adaptive/run_timeline.py"
