#!/bin/bash
#SBATCH --job-name=perflow-pattern-replay
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=128G
#SBATCH --time=00:20:00
#SBATCH --output=pattern-replay-%j.out
#SBATCH --error=pattern-replay-%j.err
set -euo pipefail
root="${PERFLOW_CASE_ROOT:?Set PERFLOW_CASE_ROOT to the preserved case-data root}"
source_root="${PERFLOW_PATTERN_SOURCE:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)}"
out="${PERFLOW_REPLAY_OUTPUT:-$root/replays/$SLURM_JOB_ID}"
mkdir -p "$out"
export PYTHONPATH="$source_root/python"
export LD_LIBRARY_PATH="$root/deps-install/lib:${LD_LIBRARY_PATH:-}"
examples="$source_root/examples/pattern"
# These commands read existing data only. No collection or training is started.
python3 "$examples/frozen_prediction_workflow.py" --model "$root/goal-results/7344/model.json" \
    --reference "$root/goal-results/7344/prediction-P125.json" --processes 125 --output "$out/prediction"
python3 "$examples/acceptance_workflow.py" --root "$root" --model-job 7344 --training-job 7342 \
    --target-job 7345 --validation-job 7347 --sampling-job 7319 --output "$out/integrated"
python3 "$examples/calibrated_wait_workflow.py" --model "$root/goal-results/7344/model.json" \
    --directory "$root/goal-results/7342/P8/rep1" --executable "$root/goal-results/7344/bin/lulesh2.0" \
    --output "$out/waits"
python3 "$examples/validate_native_holdout.py" --model "$root/goal-results/7344" \
    --collection "$root/goal-results/7345" --output "$out/validation"
python3 "$examples/native_bottleneck_workflow.py" --root "$root" --model-job 7344 \
    --training-job 7342 --target-job 7345 --sampling-job 7284 --output "$out/diagnosis"
echo PATTERN_REAL_CASE_REPLAY_FINISHED
