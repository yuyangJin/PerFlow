#!/usr/bin/env bash
#SBATCH --job-name=pf-model-archive
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=2
#SBATCH --mem=8G
#SBATCH --time=00:30:00
#SBATCH --output=modelling-archive-%j.out
#SBATCH --error=modelling-archive-%j.err
set -euo pipefail
unset LD_PRELOAD
root="${PERFLOW_MODELLING_REPO:-$SLURM_SUBMIT_DIR}"
python3 -u "$root/examples/modelling/prepare_training.py" "$@"
