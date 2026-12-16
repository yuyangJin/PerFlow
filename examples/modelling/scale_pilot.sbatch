#!/bin/bash
set -eu
cd ~/PerFlow
source modelling.env
export LD_LIBRARY_PATH="$PERFLOW_DEPS_DIR/lib:${LD_LIBRARY_PATH:-}"
export PILOT_AMSS_ASSETS="$PWD/results/modelling/amss-single/model-8490/inputs/assets"
export PILOT_MG_BINARY="$PWD/results/adaptive/npb/build-8457/NPB3.4/NPB3.4-MPI/bin/mg.C.x"
python3 -u examples/modelling/scale_pilot.py "$1"
