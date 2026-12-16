#!/bin/bash
#SBATCH --job-name=trace-entry-check
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=16
#SBATCH --mem=32G
#SBATCH --time=00:20:00
#SBATCH --output=results/analysis/logs/trace-entry-check-%j.out
#SBATCH --error=results/analysis/logs/trace-entry-check-%j.err
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
if [[ -f analysis.env ]]; then source analysis.env; fi
deps=${PERFLOW_DEPS_DIR:?set PERFLOW_DEPS_DIR}
export LD_LIBRARY_PATH="$deps/lib:${LD_LIBRARY_PATH:-}"
export CPATH="$deps/include:${CPATH:-}"
export LIBRARY_PATH="$deps/lib:${LIBRARY_PATH:-}"
cmake -S . -B build/analysis-demo/perflow -DPERFLOW_BUILD_TESTS=ON \
  -DPERFLOW_BUILD_EXAMPLES=OFF -DPERFLOW_BUILD_PYTHON=OFF \
  -DFETCHCONTENT_SOURCE_DIR_GOOGLETEST=/A/u/shuixr/perflow-platform-20261213/deps/googletest \
  -DCMAKE_PREFIX_PATH="$deps" -DCMAKE_BUILD_RPATH="$deps/lib" \
  > "results/analysis/logs/trace-configure-$SLURM_JOB_ID.log" 2>&1
cmake --build build/analysis-demo/perflow --target perflow_post_analysis perflow_tests -j8 \
  > "results/analysis/logs/trace-build-$SLURM_JOB_ID.log" 2>&1
ctest --test-dir build/analysis-demo/perflow -R SymbolResolverConcurrencyTest --output-on-failure
python3 tests/test_bottleneck_report.py
python3 examples/analysis/check_trace_entry.py
