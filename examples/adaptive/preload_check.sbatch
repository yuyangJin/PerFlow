#!/bin/bash
#SBATCH --job-name=perflow-preload-check
#SBATCH --partition=LONG
#SBATCH --nodelist=kp101
#SBATCH --nodes=1
#SBATCH --ntasks=8
#SBATCH --exclusive
#SBATCH --mem=64G
#SBATCH --time=00:20:00
#SBATCH --output=adaptive-preload-%j.out
#SBATCH --error=adaptive-preload-%j.err
set -euo pipefail
root="$SLURM_SUBMIT_DIR";out="$root/adaptive-preload-results/$SLURM_JOB_ID"
source="$out/source";build="$out/build"
mkdir -p "$source" "$out/bin"
tar -xzf "$root/adaptive-preload-source.tar.gz" -C "$source"
scontrol write batch_script "$SLURM_JOB_ID" "$out/submitted.sbatch"
scontrol show job -dd "$SLURM_JOB_ID" > "$out/slurm-job.txt"
export LD_LIBRARY_PATH="$root/deps-install/lib:${LD_LIBRARY_PATH:-}"
export UCX_MEM_EVENTS=n UCX_MEM_MMAP_HOOK_MODE=none OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
unset LD_PRELOAD PERFLOW_OUTPUT_DIR PERFLOW_SAMPLING_FREQ PERFLOW_TIMER_ADAPTIVE PERFLOW_TIMER_JITTER
unset PERFLOW_TIMER_WINDOW PERFLOW_TIMER_STABLE_N PERFLOW_TIMER_STABLE_DIST PERFLOW_TIMER_CHANGE_DIST
unset PERFLOW_TIMER_MIN_FREQ PERFLOW_TIMER_NOVEL_N PERFLOW_TIMER_OVERHEAD_BUDGET PERFLOW_TIMER_SIGNAL_COST_NS
unset PERFLOW_TIMER_LOG PERFLOW_TIMER_SEED
build_tests="${PERFLOW_PRELOAD_BUILD_TESTS:-ON}"
cmake -S "$source" -B "$build" -DPERFLOW_BUILD_TESTS="$build_tests" -DPERFLOW_BUILD_EXAMPLES=OFF -DPERFLOW_BUILD_PYTHON=OFF \
  -DFETCHCONTENT_SOURCE_DIR_GOOGLETEST="$root/deps/googletest" -DFETCHCONTENT_FULLY_DISCONNECTED=ON \
  -DCMAKE_CXX_FLAGS="-I$root/deps-install/include" \
  -DCMAKE_SHARED_LINKER_FLAGS="-L$root/deps-install/lib -Wl,-rpath,$root/deps-install/lib" > "$out/configure.log" 2>&1
targets=(perflow_mpi_adaptive_sampler)
if [[ "$build_tests" = ON ]];then targets+=(perflow_tests);fi
cmake --build "$build" --target "${targets[@]}" -j4 > "$out/build.log" 2>&1
if [[ "$build_tests" = ON ]];then ctest --test-dir "$build" --output-on-failure > "$out/ctest.log" 2>&1;fi
cmake --install "$build" --prefix "$out/install" --component Runtime > "$out/install.log" 2>&1
bash -n "$build/bin/perflow-record"
"$build/bin/perflow-record" --help > "$out/usage.log"
mpicxx -O2 -g -fno-omit-frame-pointer "$source/examples/adaptive/preload_probe.cpp" -ldl -o "$out/bin/probe"
# This probe uses mpif.h only. Do not pull in the platform's unrelated f08
# runtime (built against an unavailable libgfortran.so.4).
mpifort -O2 -g -c "$source/examples/adaptive/preload_probe.f90" -o "$out/bin/fortran-probe.o"
mpicxx "$out/bin/fortran-probe.o" -lmpi_mpifh -lgfortran -o "$out/bin/fortran-probe"
readelf -d "$out/bin/probe" > "$out/probe-needed.txt"
mpi=(mpirun --stdin none --mca memory '^patcher' --map-by core --bind-to core --report-bindings
     -x UCX_MEM_EVENTS -x UCX_MEM_MMAP_HOOK_MODE -x LD_LIBRARY_PATH -x OMP_NUM_THREADS -x OPENBLAS_NUM_THREADS)
for mode in init thread;do
  "${mpi[@]}" -n 2 "$out/bin/probe" "$mode" baseline > "$out/probe-$mode-baseline.log" 2>&1
  "${mpi[@]}" -n 2 -x LD_BIND_NOW=1 "$build/bin/perflow-record" --output "$out/probe-$mode" \
      -- "$out/bin/probe" "$mode" preload > "$out/probe-$mode.log" 2>&1
done
"${mpi[@]}" -n 2 "$out/bin/fortran-probe" > "$out/probe-fortran-baseline.log" 2>&1
"${mpi[@]}" -n 2 "$out/install/bin/perflow-record" --output "$out/probe-fortran" \
    -- "$out/bin/fortran-probe" > "$out/probe-fortran.log" 2>&1
# One quick-iteration application pair, baseline before sampler.
/usr/bin/time -f '%e' -o "$out/baseline.wall" "${mpi[@]}" -n 8 \
    "$root/build/lulesh/lulesh2.0" -s 30 -i 300 > "$out/baseline.log" 2>&1
/usr/bin/time -f '%e' -o "$out/sampled.wall" "${mpi[@]}" -n 8 "$build/bin/perflow-record" \
    --output "$out/samples" -- "$root/build/lulesh/lulesh2.0" -s 30 -i 300 > "$out/sampled.log" 2>&1
python3 "$source/examples/adaptive/check_preload.py" --result "$out" > "$out/checks.log" 2>&1
echo ADAPTIVE_ONLINE_PRELOAD_CHECK_COMPLETE
