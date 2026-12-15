#!/usr/bin/env bash
# Resources and log paths are supplied by trace_demo.py from the CLI arguments.
#SBATCH --job-name=pf-trace-demo
#SBATCH --partition=LONG
#SBATCH --exclusive
#SBATCH --cpus-per-task=1
#SBATCH --hint=nomultithread
#SBATCH --time=00:15:00
set -euo pipefail
root="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
source "$root/examples/adaptive/case_common.sh"
unset LD_PRELOAD
python3 -u "$root/examples/adaptive/trace_demo.py" --worker "$@"
