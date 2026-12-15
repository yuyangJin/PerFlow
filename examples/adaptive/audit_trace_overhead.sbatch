#!/usr/bin/env bash
#SBATCH --job-name=pf-trace-audit
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=2G
#SBATCH --time=00:03:00
#SBATCH --output=trace-audit-%j.out
#SBATCH --error=trace-audit-%j.err
set -euo pipefail
root="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
unset LD_PRELOAD
mkdir -p "$root/results/adaptive/audit"
python3 "$root/examples/adaptive/audit_trace_overhead.py" "$@" --output "$root/results/adaptive/audit/$SLURM_JOB_ID.json"
