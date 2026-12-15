#!/usr/bin/env bash
#SBATCH --job-name=pf-multi-schedule
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=4G
#SBATCH --time=00:05:00
#SBATCH --output=multi-schedule-%j.out
#SBATCH --error=multi-schedule-%j.err
set -euo pipefail
unset LD_PRELOAD
root="${PERFLOW_MODELLING_REPO:-$SLURM_SUBMIT_DIR}"
python3 -m py_compile "$root/examples/modelling/01_model.py" "$root/examples/modelling/accelerator/multi_training.py" "$root/examples/modelling/accelerator/compiled_schedule_native.py"
python3 -u "$root/examples/modelling/test_multi_schedule.py" -v
