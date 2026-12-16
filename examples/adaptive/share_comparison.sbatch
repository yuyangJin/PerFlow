#!/bin/bash
#SBATCH --job-name=pf-share-pies
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=2
#SBATCH --mem=8G
#SBATCH --time=00:20:00
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
export PYTHONPATH="$PWD/python:${PYTHONPATH:-}"
unset LD_PRELOAD
python3 -u examples/adaptive/build_share_comparison.py --output "${1:?Pass a new output directory}"
