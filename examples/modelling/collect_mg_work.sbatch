#!/bin/bash
set -eu
cd ~/PerFlow
src="$PWD/results/adaptive/npb/build-8457/NPB3.4/NPB3.4-MPI"
base="$PWD/results/modelling/rounds-100-150/work-training/mg/p$1/$SLURM_JOB_ID"
mkdir -p "$base"; probe="$PWD/examples/modelling/mg_work.c"
cd "$base"
printf '8\n256 256 256\n100\n0 0 0 0 0 0 0 0\n' > mg.input
export OMP_NUM_THREADS=1 UCX_MEM_EVENTS=n UCX_MEM_MMAP_HOOK_MODE=none
mpi=(mpirun --mca memory ^patcher --map-by core --bind-to core --nooversubscribe -np "$1")
"${mpi[@]}" "$src/bin/mg.C.x" > baseline.log 2>&1
cp "$src/MG/"*.mod "$src/MG/npbparams.h" .
sed -e '/^      do  it=1,nit/a\         call mg_step(it)' -e '/^      call timer_stop(T_bench)/i\      call mg_step(-1)' "$src/MG/mg.f" > mg.f
# Final norm follows the last loop body. Tag it explicitly as the tail.
mpicc -O2 -c "$probe" -o probe.o
mpif90 -O3 -g -fallow-argument-mismatch -fallow-invalid-boz -I"$src/common" -I"$src/MG" -c mg.f
mpif90 -Wl,--as-needed -no-pie -Wl,--wrap=timer_start_,--wrap=timer_stop_,--wrap=mpi_send_ -o mg-work mg.o probe.o "$src"/MG/{mg_data,mpinpb}.o "$src"/common/{print_results,randi8,timers}.o
touch timer.flag
"${mpi[@]}" ./mg-work > trace.log 2>&1
for ((i=0;i<$1;i++)); do test -s "work-$i.csv"; done
