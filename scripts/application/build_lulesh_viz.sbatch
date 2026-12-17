#!/bin/bash
#SBATCH -p LONG
#SBATCH -N1
#SBATCH -n1
#SBATCH -c16
#SBATCH -t 00:40:00
set -eu
cd "$SLURM_SUBMIT_DIR"
build="$PWD/build/application"
platform="$HOME/perflow-platform-20261213"
archive="$platform/silo-llnl_4.11.orig.tar.xz"
echo "c839f3308059b45914b01c18d8070cc5745e7e65630817b272f710b0e8aa642b  $archive" | sha256sum -c -
hdf=/A/software/libs/hdf5/1.12.0-hpcx
mkdir -p "$build"
cd "$build"
mkdir -p "$build/link-libs"
ln -sfn /usr/lib64/libudev.so.1 "$build/link-libs/libudev.so"
export LIBRARY_PATH="$build/link-libs:${LIBRARY_PATH:-}"
work=$(mktemp -d "$build/silo-build-XXXXXX")
cd "$work"
tar xf "$archive"
cd silo-llnl-4.11
CC=mpicc CXX=mpicxx LDFLAGS="-Wl,-rpath,$hdf/lib" ./configure --prefix="$build/silo" --with-hdf5="$hdf/include,$hdf/lib" --disable-fortran --disable-browser --disable-silex --enable-shared --disable-static
make -C src -j16
make -C src install
mkdir -p "$build/silo/include"
cp src/silo/silo.h src/silo/pmpio.h "$build/silo/include/"
cmake -S "$platform/LULESH" -B "$build/lulesh-viz" -DCMAKE_BUILD_TYPE=Release -DWITH_MPI=ON -DWITH_OPENMP=OFF -DWITH_SILO=ON -DSILO_DIR="$build/silo" -DCMAKE_CXX_COMPILER=mpicxx -DSILO_LIBRARY="$build/silo/lib/libsiloh5.so"
cmake --build "$build/lulesh-viz" -j8
