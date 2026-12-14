#!/bin/bash
set -euo pipefail
if [[ -z "${SLURM_JOB_ID:-}" ]]; then echo 'Submit through Slurm; do not run on a login node.' >&2; exit 2; fi
HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
PLATFORM=${PERFLOW_PLATFORM_ROOT:-/A/u/shuixr/perflow-platform-20261213}
RESULTS=${PERFLOW_INDICATOR_RESULTS:-$PLATFORM/indicator-results/$SLURM_JOB_ID}
export RESULTS PLATFORM
mkdir -p "$RESULTS"
export LD_LIBRARY_PATH="$PLATFORM/deps-install/lib:${LD_LIBRARY_PATH:-}"
export UCX_MEM_EVENTS=n UCX_MEM_MMAP_HOOK_MODE=none OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
unset LD_PRELOAD
MPI=(mpirun --mca memory '^patcher' -x UCX_MEM_EVENTS -x UCX_MEM_MMAP_HOOK_MODE -x LD_LIBRARY_PATH --map-by core --bind-to core)
LULESH="$PLATFORM/build/lulesh/lulesh2.0"
POST="$PLATFORM/build/perflow/bin/perflow_post_analysis"
ANALYSIS_POST="$PLATFORM/build/analysis/bin/perflow_post_analysis"
timed_run() {
    local log=$1; shift
    /usr/bin/time -f '%e' -o "$log.wall" timeout -k 10s 240s "$@" > "$log" 2>&1
}
build_phase_workload() {
    mpicxx -O2 -g -fno-omit-frame-pointer "$HERE/phase_workload.cpp" -o "$RESULTS/phase_workload"
}
