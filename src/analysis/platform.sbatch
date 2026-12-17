#!/bin/bash
#SBATCH --job-name=analysis-platform
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --time=00:05:00
#SBATCH --output=results/analysis/platform-%j.out
#SBATCH --error=results/analysis/platform-%j.err
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
date -Is
hostname
lscpu
mpicxx --version | head -1
mpifort --version | head -1
cmake --version | head -1
cat /proc/sys/kernel/perf_event_paranoid
ls /sys/bus/event_source/devices
find /sys/bus/event_source/devices -path '*/events/*' -maxdepth 4 -type f | head -50 || true
find /A/u/shuixr/perflow-platform-20261213/amss-results -path '*/bin/ABE' -type f | head -10
