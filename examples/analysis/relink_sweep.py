"""Repair an existing Sweep3D build with the same link flags as build.py."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

if not os.environ.get('SLURM_JOB_ID'):
    raise RuntimeError('Linking requires Slurm')
build = Path(__file__).resolve().parents[2] / 'build/analysis-demo'
source = build / 'sources/sweep3d-original'
names = ('driver', 'read_input', 'decomp', 'inner_auto', 'inner', 'initialize', 'source', 'sweep', 'flux_err', 'octant', 'mpi_stuff', 'timers')
binary = build / 'bin/sweep3d'
subprocess.run(['mpifort', '-Wl,--as-needed', *[str(source / (name + '.o')) for name in names], '-o', str(binary)], check=True)
path = build / 'build-manifest.json'
manifest = json.loads(path.read_text())
manifest['binaries']['sweep3d']['sha256'] = hashlib.sha256(binary.read_bytes()).hexdigest()
manifest['sweep3d_relink_job'] = os.environ['SLURM_JOB_ID']
path.write_text(json.dumps(manifest, indent=2) + '\n')
print('SWEEP3D_RELINKED', manifest['binaries']['sweep3d'], flush=True)
