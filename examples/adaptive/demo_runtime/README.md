# Frozen 125 Hz demonstration runtime

This source snapshot preserves the function-range / deferred-stack sampler used
in build 7872 and application checks 7873–7874. It uses a minimum nominal
frequency, without a cost-budget rate cap. The original sampler implementation
and policies elsewhere in the repository remain available.

`PROVENANCE.json` records the source snapshot and the SHA256 of every copied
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
