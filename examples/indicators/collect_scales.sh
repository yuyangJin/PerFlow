#!/bin/bash
source "$(dirname "$0")/common.sh"
out="$RESULTS/scales"; mkdir -p "$out"
for p in 1 8 27 64; do
    run="$out/P$p"; mkdir -p "$run/timer" "$run/comm"
    timed_run "$run/baseline.log" "${MPI[@]}" -n "$p" "$LULESH" -s 30 -i 300
    timed_run "$run/timer.log" "${MPI[@]}" -n "$p" \
        -x LD_PRELOAD="$PLATFORM/build/perflow/lib/libperflow_mpi_sampler_timer.so" \
        -x PERFLOW_OUTPUT_DIR="$run/timer" -x PERFLOW_SAMPLING_FREQ=1000 "$LULESH" -s 30 -i 300
    python3 "$HERE/check.py" overhead "$run" timer "$p"
    timed_run "$run/comm.log" "${MPI[@]}" -n "$p" \
        -x LD_PRELOAD="$PLATFORM/build/perflow/lib/libperflow_mpi_comm_sampler.so" \
        -x PERFLOW_OUTPUT_DIR="$run/comm" -x PERFLOW_COMM_ADAPTIVE=0 \
        -x PERFLOW_COMM_INIT_PROB=1 -x PERFLOW_COMM_CONTEXT=full \
        -x PERFLOW_COMM_MAX_SAMPLES=2000000 "$LULESH" -s 30 -i 300
    python3 "$HERE/check.py" overhead "$run" comm "$p"
done
