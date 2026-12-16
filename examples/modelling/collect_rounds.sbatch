#!/bin/bash
set -eu
cd "${SLURM_SUBMIT_DIR:?submit from the PerFlow repository}"
source modelling.env
export LD_LIBRARY_PATH="$PERFLOW_DEPS_DIR/lib:${LD_LIBRARY_PATH:-}"

export PILOT_MG_BINARY="${PILOT_MG_BINARY:-$PWD/results/adaptive/npb/build-8457/NPB3.4/NPB3.4-MPI/bin/mg.C.x}"
python3 -u examples/modelling/collect_rounds.py "$@"
