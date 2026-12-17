#!/bin/bash
set -eu
cd ~/PerFlow
source modelling.env
export LD_LIBRARY_PATH="$PERFLOW_DEPS_DIR/lib:${LD_LIBRARY_PATH:-}"
python3 -u src/modelling/variability_check.py "$@"
