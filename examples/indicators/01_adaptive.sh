#!/bin/bash
source "$(dirname "$0")/common.sh"
out="$RESULTS/01_adaptive"; mkdir -p "$out/samples"
ranks=${PERFLOW_RANKS:-8}
build_phase_workload
timed_run "$out/baseline.log" "${MPI[@]}" -n "$ranks" "$RESULTS/phase_workload" phases
timed_run "$out/sampled.log" "${MPI[@]}" -n "$ranks" \
    -x LD_PRELOAD="$PLATFORM/build/adaptive/lib/libperflow_mpi_sampler_timer.so" \
    -x PERFLOW_OUTPUT_DIR="$out/samples" -x PERFLOW_SAMPLING_FREQ=1000 \
    -x PERFLOW_TIMER_ADAPTIVE=1 -x PERFLOW_TIMER_JITTER=0.1 \
    -x PERFLOW_TIMER_WINDOW=64 -x PERFLOW_TIMER_STABLE_N=1 \
    -x PERFLOW_TIMER_STABLE_DIST=0.35 -x PERFLOW_TIMER_CHANGE_DIST=0.65 \
    -x PERFLOW_TIMER_MIN_FREQ=125 -x PERFLOW_TIMER_NOVEL_N=4 \
    -x PERFLOW_TIMER_SEED=17 -x PERFLOW_TIMER_LOG=1 "$RESULTS/phase_workload" phases
python3 "$HERE/check.py" adaptive "$out" "$ranks"
