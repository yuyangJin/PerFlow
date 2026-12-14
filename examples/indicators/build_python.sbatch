#!/bin/bash
#SBATCH --job-name=indicator-python
#SBATCH --partition=ALL
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8
#SBATCH --exclusive
#SBATCH --mem=16G
#SBATCH --time=00:15:00
#SBATCH --output=indicator-python-%j.out
#SBATCH --error=indicator-python-%j.err
set -euo pipefail
cd "${PERFLOW_PLATFORM_ROOT:-/A/u/shuixr/perflow-platform-20261213}"
headers="$PWD/deps/python-include/python3.11"
library="$PWD/deps/libpython3.11.so.1.0"
test -f "$headers/Python.h"
test -f "$library"
test -f branches/main/third_party/pybind11/CMakeLists.txt
export LD_LIBRARY_PATH="$PWD/deps-install/lib:${LD_LIBRARY_PATH:-}"
cmake -S branches/main -B build/main-python \
  -DCMAKE_BUILD_TYPE=RelWithDebInfo -DPERFLOW_BUILD_TESTS=OFF \
  -DPERFLOW_BUILD_EXAMPLES=OFF -DPERFLOW_BUILD_PYTHON=ON -DPYBIND11_FINDPYTHON=ON \
  -DPython_EXECUTABLE=/usr/bin/python3 -DPython_INCLUDE_DIR="$headers" -DPython_LIBRARY="$library" \
  -DPython3_EXECUTABLE=/usr/bin/python3 -DPython3_INCLUDE_DIR="$headers" -DPython3_LIBRARY="$library"
cmake --build build/main-python --target _perflow -j4
PYTHONPATH="$PWD/branches/main/python" python3 -c 'import perflow; print(perflow.__version__)'
