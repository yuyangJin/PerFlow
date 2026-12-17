#!/usr/bin/env bash
#SBATCH --job-name=pf-demo-build
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=8G
#SBATCH --time=00:10:00
#SBATCH --output=trace-demo-build-%j.out
#SBATCH --error=trace-demo-build-%j.err
set -euo pipefail
root="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
source "$root/scripts/adaptive/case_common.sh"
unset LD_PRELOAD
cmake -S "$root/src/sampler/demo_runtime" -B "$root/build/adaptive-demo" -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build "$root/build/adaptive-demo" -j "${SLURM_CPUS_PER_TASK:-4}"
echo "DEMO_RUNTIME_READY=$root/build/adaptive-demo"
