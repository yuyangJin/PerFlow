#!/bin/bash
source "$(dirname "$0")/common.sh"
out="$RESULTS/03_bottlenecks"; mkdir -p "$out/balance" "$out/scalability" "$out/skew/samples"
if [[ ! -x "$RESULTS/phase_workload" ]]; then build_phase_workload; fi
timer=(); for p in 1 8 27 64; do timer+=("$RESULTS/scales/P$p/timer"); done
timeout 300s "$ANALYSIS_POST" "$RESULTS/scales/P8/timer" --json "$out/balance" > "$out/balance.log" 2>&1
timeout 600s "$ANALYSIS_POST" --scalability "${timer[@]}" --weak --json "$out/scalability" > "$out/scalability.log" 2>&1
timed_run "$out/skew/baseline.log" "${MPI[@]}" -n 8 "$RESULTS/phase_workload" skew
timed_run "$out/skew/sampled.log" "${MPI[@]}" -n 8 \
    -x LD_PRELOAD="$PLATFORM/build/analysis/lib/libperflow_mpi_sampler_timer.so" \
    -x PERFLOW_OUTPUT_DIR="$out/skew/samples" -x PERFLOW_SAMPLING_FREQ=1000 "$RESULTS/phase_workload" skew
mkdir -p "$out/skew/json"
python3 "$HERE/check.py" phase_overhead "$out/skew"
timeout 180s "$ANALYSIS_POST" "$out/skew/samples" --json "$out/skew/json" > "$out/skew/analysis.log" 2>&1
python3 "$HERE/check.py" bottlenecks "$out"
