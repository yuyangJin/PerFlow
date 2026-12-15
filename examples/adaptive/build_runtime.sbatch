#!/bin/bash
#SBATCH --job-name=pf-runtime-build
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=16G
#SBATCH --time=00:10:00
#SBATCH --output=sampling-build-%j.out
#SBATCH --error=sampling-build-%j.err
set -euo pipefail
repo="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}"
source "$repo/examples/adaptive/case_common.sh"
flags=()
if [[ -n "${PERFLOW_DEPS_DIR:-}" ]];then
  flags+=("-DCMAKE_CXX_FLAGS=-I$PERFLOW_DEPS_DIR/include")
  flags+=("-DCMAKE_SHARED_LINKER_FLAGS=-L$PERFLOW_DEPS_DIR/lib -Wl,-rpath,$PERFLOW_DEPS_DIR/lib")
fi
cmake -S "$repo" -B "$repo/build/adaptive" -DPERFLOW_BUILD_TESTS=OFF \
  -DPERFLOW_BUILD_EXAMPLES=OFF -DPERFLOW_BUILD_PYTHON=OFF "${flags[@]}"
cmake --build "$repo/build/adaptive" --target perflow_mpi_adaptive_sampler perflow_mpi_comm_sampler -j4
