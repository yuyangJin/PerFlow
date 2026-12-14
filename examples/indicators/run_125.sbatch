#!/bin/bash
#SBATCH --job-name=perflow-125
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=125
#SBATCH --cpus-per-task=1
#SBATCH --exclusive
#SBATCH --mem=192G
#SBATCH --time=00:45:00
#SBATCH --output=large-%j.out
#SBATCH --error=large-%j.err
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
export PERFLOW_RANKS=125
export PERFLOW_INDICATOR_RESULTS="${PERFLOW_INDICATOR_RESULTS:-${PERFLOW_PLATFORM_ROOT:-/A/u/shuixr/perflow-platform-20261213}/indicator-results/$SLURM_JOB_ID}"
source ./common.sh
OLD=${PERFLOW_PREVIOUS_RESULTS:-$PLATFORM/indicator-results/7258}
echo "START 125-rank adaptive $(date -Is)"
bash "$HERE/01_adaptive.sh"
run="$RESULTS/scales/P125"; mkdir -p "$run/timer" "$run/comm"
echo "START 125-rank LULESH baseline $(date -Is)"
timed_run "$run/baseline.log" "${MPI[@]}" -n 125 "$LULESH" -s 30 -i 300
timed_run "$run/timer.log" "${MPI[@]}" -n 125 \
    -x LD_PRELOAD="$PLATFORM/build/perflow/lib/libperflow_mpi_sampler_timer.so" \
    -x PERFLOW_OUTPUT_DIR="$run/timer" -x PERFLOW_SAMPLING_FREQ=1000 "$LULESH" -s 30 -i 300
python3 "$HERE/check.py" overhead "$run" timer 125
timed_run "$run/comm.log" "${MPI[@]}" -n 125 \
    -x LD_PRELOAD="$PLATFORM/build/perflow/lib/libperflow_mpi_comm_sampler.so" \
    -x PERFLOW_OUTPUT_DIR="$run/comm" -x PERFLOW_COMM_ADAPTIVE=0 \
    -x PERFLOW_COMM_INIT_PROB=1 -x PERFLOW_COMM_CONTEXT=full \
    -x PERFLOW_COMM_MAX_SAMPLES=2000000 "$LULESH" -s 30 -i 300
python3 "$HERE/check.py" overhead "$run" comm 125
timer=(); comm=()
for p in 1 8 27 64; do timer+=("$OLD/scales/P$p/timer"); comm+=("$OLD/scales/P$p/comm"); done
timer+=("$run/timer"); comm+=("$run/comm")
out="$RESULTS/02_modelling"; mkdir -p "$out/time" "$out/comm"
echo "START models $(date -Is)"
timeout 600s "$POST" --model "${timer[@]}" --weak --holdout 1 --predict 125 --json "$out/time" > "$out/time.log" 2>&1
timeout 600s "$POST" --comm-model "${comm[@]}" --holdout 1 --predict 125 --call-sites --top 20 --json "$out/comm" > "$out/comm.log" 2>&1
out="$RESULTS/03_bottlenecks"; mkdir -p "$out/balance" "$out/scalability"
echo "START bottleneck analysis $(date -Is)"
timeout 300s "$ANALYSIS_POST" "$run/timer" --json "$out/balance" > "$out/balance.log" 2>&1
timeout 600s "$ANALYSIS_POST" --scalability "${timer[@]}" --weak --json "$out/scalability" > "$out/scalability.log" 2>&1
echo "START Python dataflow $(date -Is)"
bash "$HERE/04_dataflow.sh"
python3 "$HERE/check_125.py" "$RESULTS" "$OLD"
echo "ALL_125_RANK_INDICATORS_PASS $(date -Is)"
