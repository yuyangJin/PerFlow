#!/bin/bash
source "$(dirname "$0")/common.sh"
out="$RESULTS/02_modelling"; mkdir -p "$out/time" "$out/comm"
timer=(); comm=()
for p in 1 8 27 64; do timer+=("$RESULTS/scales/P$p/timer"); comm+=("$RESULTS/scales/P$p/comm"); done
timeout 600s "$POST" --model "${timer[@]}" --weak --holdout 1 --predict 125 --json "$out/time" > "$out/time.log" 2>&1
timeout 600s "$POST" --comm-model "${comm[@]}" --holdout 1 --predict 125 --call-sites --top 20 --json "$out/comm" > "$out/comm.log" 2>&1
python3 "$HERE/check.py" modelling "$out"
