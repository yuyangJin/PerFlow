#!/usr/bin/env bash
#SBATCH --job-name=pf-model-contracts
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=4G
#SBATCH --time=00:05:00
#SBATCH --output=modelling-contracts-%j.out
#SBATCH --error=modelling-contracts-%j.err
set -euo pipefail
unset LD_PRELOAD
root="${PERFLOW_MODELLING_REPO:-$SLURM_SUBMIT_DIR}"
python3 -m py_compile "$root/examples/modelling/01_model.py" "$root/examples/modelling/02_validate.py"
bash -n "$root/examples/modelling/demo.sbatch"
mkdir -p "$root/results/modelling/checks"
python3 "$root/examples/modelling/check_contracts.py" "$@" --output "$root/results/modelling/checks/$SLURM_JOB_ID.json"
