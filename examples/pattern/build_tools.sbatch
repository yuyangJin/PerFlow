#!/bin/bash
#SBATCH --job-name=pf-pattern-build
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8
#SBATCH --time=00:15:00
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
if [[ -f sampling.env ]]; then source sampling.env; fi
unset LD_PRELOAD
export LD_LIBRARY_PATH="${PERFLOW_DEPS_DIR:?}/lib:${LD_LIBRARY_PATH:-}"
export CPATH="$PERFLOW_DEPS_DIR/include:${CPATH:-}"
export LIBRARY_PATH="$PERFLOW_DEPS_DIR/lib:${LIBRARY_PATH:-}"
cmake -S . -B build/pattern-tools/native -DCMAKE_BUILD_TYPE=RelWithDebInfo -DPERFLOW_BUILD_TESTS=OFF -DPERFLOW_BUILD_PYTHON=OFF -DPERFLOW_BUILD_EXAMPLES=ON
cmake --build build/pattern-tools/native --target perflow_mpi_sampler_timer -j "${SLURM_CPUS_PER_TASK:-8}"
cmake -S examples/pattern/post_runtime -B build/pattern-tools/post -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build build/pattern-tools/post -j "${SLURM_CPUS_PER_TASK:-8}"
cmake -S examples/pattern/sampling_runtime -B build/pattern-tools/sampling -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build build/pattern-tools/sampling -j "${SLURM_CPUS_PER_TASK:-8}"
mpicxx -std=c++17 -O2 -g -fPIC -shared -I examples/pattern/sampling_runtime/include examples/pattern/mpi_probe.cpp -o build/pattern-tools/probe.so
echo PATTERN_TOOLS_READY="$PWD/build/pattern-tools"
