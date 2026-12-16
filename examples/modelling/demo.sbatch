#!/usr/bin/env bash
#SBATCH --job-name=pf-modelling-demo
#SBATCH --partition=LONG
#SBATCH --time=01:00:00
set -euo pipefail
root="${PERFLOW_MODELLING_REPO:-$SLURM_SUBMIT_DIR}"
unset LD_PRELOAD
if [[ -f "$root/modelling.env" ]];then source "$root/modelling.env";fi
export UCX_MEM_EVENTS=n UCX_MEM_MMAP_HOOK_MODE=none OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
if [[ -n "${PERFLOW_DEPS_DIR:-}" ]];then export LD_LIBRARY_PATH="$PERFLOW_DEPS_DIR/lib:${LD_LIBRARY_PATH:-}";fi
stage="${1:?Pass model or validate}";shift
if [[ "$stage" = model ]];then entry=01_model.py;elif [[ "$stage" = rounds ]];then entry=model_demo.py;elif [[ "$stage" = validate ]];then entry=02_validate.py;else exit 2;fi
python3 -u "$root/examples/modelling/$entry" --worker "$@"
