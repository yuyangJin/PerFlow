#!/usr/bin/env bash
#SBATCH --job-name=pf-native-check
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=4G
#SBATCH --time=00:05:00
#SBATCH --output=native-check-%j.out
#SBATCH --error=native-check-%j.err
set -euo pipefail
unset LD_PRELOAD
root="${PERFLOW_MODELLING_REPO:-$SLURM_SUBMIT_DIR}"
python3 -m py_compile "$root/examples/modelling/01_model.py" "$root/examples/modelling/prepare_native_training.py" "$root/examples/modelling/accelerator/native_training.py"
bash -n "$root/examples/modelling/prepare_native_training.sbatch"
python3 -u "$root/examples/modelling/test_native_acceleration.py" -v
