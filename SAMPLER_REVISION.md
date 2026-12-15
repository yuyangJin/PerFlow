# Timer sampler revision

This revision is preserved on the `adaptive` branch. Applications are unchanged.
The frozen demonstration runtime in `examples/adaptive/demo_runtime/` retains
the previously validated policy; the root sampler includes the later, paused
elapsed-stability candidate. Committing this candidate does not establish its
performance or replace the frozen demo runtime.

The preload sampler copies bounded stack snapshots during timer signals, then
unwinds those snapshots after disarming. Function ranges are loaded from ELF
before arming, so instruction movement within a function does not itself imply
a phase transition. The interrupt searches an immutable function address table;
unknown addresses fall back to 4 KiB code regions. Original instruction addresses
and full captured stacks remain in the exports. Functions without symbols and
different phases inside one function remain limitations.

Previously validated frozen-demo defaults: 1000Hz base, minimum base/8 (125Hz), jitter 0.1,
16-sample histogram windows, 2 stable windows, local same-function streak 8,
new-context trigger 1, familiar persistent transition trigger 2. Changes restore
the base rate directly. `PERFLOW_TIMER_MIN_FREQ` overrides the nominal floor;
`PERFLOW_TIMER_OVERHEAD_BUDGET` is ignored. A floor permits lower rates rather
than forcing them. Jitter means individual intervals can exceed the nominal
8ms at 125Hz. The generic `TimerController` has separate compatibility defaults;
the preload sampler sets these policy values in `read_timer_config`.

Snapshots are capped at 32 KiB each and 32768 records per rank. Drops,
truncations and unwind errors are reported; this is not indefinite streaming.
Only the MPI initialization thread is sampled. The deferred work is included
in launch-to-exit timing and must not be hidden behind application timing.

Validated on ARM64 kp101, single node, eight physical-core-bound MPI ranks:
Slurm 7872 build / 256 tests; AMSS 7873 (32 cubed, 36 steps), LULESH 7874
(`-s 30 -i 300`), existing-data analysis 7875. Every performance job runs an
unsampled baseline first, then ordinary adaptive, diagnostic adaptive and
diagnostic fixed sampling. No larger scale was tested. Application interval
overhead was about 1.33% / 1.27%; launch-to-exit overhead remained about
13.42% / 10.32%, so full-run 5% acceptance is still unmet.

Workspace scripts `.cluster-check/sampler_revision_build.sbatch` and
`sampler_revision_check.py` / `.sbatch` reproduce the isolated cluster build and
runs under `/A/u/shuixr/sampler-revision/`. The runner intentionally uses the
existing application staging helpers in `/A/u/shuixr/PerFlow/examples/adaptive`
and explicit candidate library / launcher paths; preserve these dependencies.
All compilation, tests, application loads and trace analysis run through Slurm.
See workspace `trace-viewer/REVISION_REPORT.md` for exact timing, source data,
earlier failures and remaining quality limits.

## Preserved elapsed-stability candidate

The root sampler now defaults to `PERFLOW_TIMER_STABLE_MS=4`: each reduction
requires 4ms multiplied by the current level weight of observed function
stability, and the first observed function change restores the base rate.
`PERFLOW_TIMER_STABLE_MS=0` retains the window/sample-count policy. The nominal
floor remains 125Hz with the 1000Hz base; sampling cost never caps the rate.

This candidate was paused when work returned to modelling. Historical jobs
7872/7873/7874 validate the earlier frozen policy, not this elapsed candidate.
No new application performance result is claimed by this commit. Full-run
sampling overhead below 5% is still unverified for this candidate, and the
frozen demonstration's four-node failure remains documented.
