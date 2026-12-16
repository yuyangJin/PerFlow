# 125 Hz demonstration runtime

The sampling policy comes from build 7872 and application checks 7873 and 7874.
The earlier runtime is archived at adaptive commit bb2fcea. The current
ARM64 runtime packs captured stack bytes and reuses a completed unwind only
when the sampled inputs consulted during that unwind match. Pass
`--verify-unwind` to trace_demo.py to independently walk every cache hit
and compare all frame PCs. Use the ordinary run for timing.

`PROVENANCE.json` records the source snapshot and the LF-normalized SHA256 of every listed
source file. The snapshot is compiled from this directory, without fetching
code or referring to a temporary experiment directory. The demo runner selects
the explicit 1000 Hz base / 125 Hz floor / 8 stable-context samples / 2 transition
samples settings; it does not use the later elapsed-time policy.

From the repository root, with MPI, libunwind, CMake >= 3.19 and the application
paths configured in `sampling.env`, submit:

```bash
sbatch examples/adaptive/build_demo_runtime.sbatch
```

The output is `build/adaptive-demo/bin/perflow-record` and
`build/adaptive-demo/lib/libperflow_mpi_adaptive_sampler.so`. These files are
rebuildable artifacts, not source inputs. zlib is optional. All compilation on
the current platform must run through Slurm.
