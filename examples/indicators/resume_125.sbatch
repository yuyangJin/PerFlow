#!/bin/bash
#SBATCH --job-name=perflow-125-analysis
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=16
#SBATCH --exclusive
#SBATCH --mem=128G
#SBATCH --time=00:30:00
#SBATCH --output=large-resume-%j.out
#SBATCH --error=large-resume-%j.err
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
source ./common.sh
export PERFLOW_RANKS=125
export PERFLOW_INDICATOR_RESULTS="$PLATFORM/indicator-results/${1:?Original result job ID required}"
out="$PERFLOW_INDICATOR_RESULTS"
if [[ -f "$out/04_dataflow/run.log" ]]; then cp "$out/04_dataflow/run.log" "$out/04_dataflow/run-before-resume-$SLURM_JOB_ID.log"; fi
bash "$HERE/04_dataflow.sh"
python3 "$HERE/check_125.py" "$out" "${PERFLOW_PREVIOUS_RESULTS:-$PLATFORM/indicator-results/7258}"
echo ALL_125_RANK_INDICATORS_PASS
