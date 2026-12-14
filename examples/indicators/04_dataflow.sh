#!/bin/bash
source "$(dirname "$0")/common.sh"
out="$RESULTS/04_dataflow"; mkdir -p "$out"
export PYTHONPATH="$PLATFORM/branches/main/python${PYTHONPATH:+:$PYTHONPATH}"
ranks=${PERFLOW_RANKS:-8}
python3 "$HERE/dataflow_demo.py" "$RESULTS/scales/P$ranks/timer" "$out" "$ranks" > "$out/run.log" 2>&1
