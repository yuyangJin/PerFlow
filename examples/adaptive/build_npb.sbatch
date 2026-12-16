#!/usr/bin/env bash
#SBATCH -p LONG
#SBATCH -N 1
#SBATCH -n 1
#SBATCH -c 2
#SBATCH -t 00:15:00
set -euo pipefail
# Archive git commit 35cd0e4a895da7dea0316fac34b4da9ab5d7cba5 from LLNL/NPB.
archive=$(realpath "${1:?Pass the LLNL NPB git archive}")
dest="$SLURM_SUBMIT_DIR/results/adaptive/npb/build-$SLURM_JOB_ID"
mkdir -p "$dest"
tar xzf "$archive" -C "$dest"
cd "$dest/NPB3.4/NPB3.4-MPI"
mkdir -p bin
sed -e 's/^FFLAGS[[:space:]]*=.*/FFLAGS = -O3 -g -fallow-argument-mismatch -fallow-invalid-boz/' -e 's/^FLINKFLAGS[[:space:]]*=.*/FLINKFLAGS = $(FFLAGS) -no-pie -Wl,--as-needed/' config/make.def.template > config/make.def
for pair in cg:B bt:A ft:C mg:C lu:A; do
    make "${pair%:*}" CLASS="${pair#*:}"
done
sha256sum bin/*.x
