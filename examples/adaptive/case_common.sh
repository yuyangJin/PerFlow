#!/bin/bash
set -euo pipefail
if [[ -z "${SLURM_JOB_ID:-}" ]];then echo 'Submit this entry through Slurm.' >&2;exit 2;fi
repo="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
config="${PERFLOW_SAMPLING_CONFIG:-$repo/sampling.env}"
if [[ -f "$config" ]];then source "$config";fi
export PYTHONPATH="$repo/python${PYTHONPATH:+:$PYTHONPATH}"
if [[ -n "${PERFLOW_DEPS_DIR:-}" ]];then
    export LD_LIBRARY_PATH="$PERFLOW_DEPS_DIR/lib:${LD_LIBRARY_PATH:-}"
fi
run_sampling_case() {
    unset LD_PRELOAD
    python3 "$repo/examples/adaptive/run_case.py" --root "$repo" --case "$1"
}
