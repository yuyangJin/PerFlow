#!/usr/bin/env bash
#SBATCH --job-name=pf-prepare-native
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=96G
#SBATCH --time=00:15:00
#SBATCH --output=native-prepare-%j.out
#SBATCH --error=native-prepare-%j.err
set -euo pipefail
unset LD_PRELOAD
root="${PERFLOW_MODELLING_REPO:-$SLURM_SUBMIT_DIR}"
python3 -u "$root/examples/modelling/prepare_native_training.py" "$@"
