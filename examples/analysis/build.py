"""Build the frozen sources on a Slurm compute node. No network required."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

def run(command, cwd=None):
    print('BUILD', ' '.join(map(str, command)), flush=True)
    subprocess.run(list(map(str, command)), cwd=cwd, check=True)

def unpack(archive, destination, strip=True):
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as source:
        for member in source:
            if not member.isfile():
                continue
            parts = Path(member.name).parts[1:] if strip else Path(member.name).parts
            if not parts or '..' in parts or Path(member.name).is_absolute():
                raise ValueError('Unsafe archive member: ' + member.name)
            path = destination.joinpath(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(source.extractfile(member).read())

def main():
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Compilation requires Slurm')
    parser = argparse.ArgumentParser()
    parser.add_argument('--source-cache', type=Path, required=True)
    parser.add_argument('--deps', type=Path, required=True)
    parser.add_argument('--lulesh-source', type=Path, required=True)
    parser.add_argument('--amss-binary', type=Path, required=True)
    args = parser.parse_args()
    os.environ['CPATH'] = str(args.deps / 'include') + ':' + os.environ.get('CPATH', '')
    os.environ['LIBRARY_PATH'] = str(args.deps / 'lib') + ':' + os.environ.get('LIBRARY_PATH', '')
    build = REPO / 'build/analysis-demo'
    build.mkdir(parents=True, exist_ok=True)
    bins = build / 'bin'
    bins.mkdir(exist_ok=True)
    lock = json.loads((HERE / 'sources.lock.json').read_text())
    for item in lock['sources']:
        archive = args.source_cache / (item['app'] + '.tar.gz')
        if hashlib.sha256(archive.read_bytes()).hexdigest() != item['sha256']:
            raise ValueError('Source archive checksum mismatch: ' + str(archive))
        source = build / 'sources' / item['app']
        if not source.exists():
            unpack(archive, source)
        if item['app'] == 'sweep3d':
            source = build / 'sources/sweep3d-original'
            if not source.exists():
                unpack(build / 'sources/sweep3d/sweep3d.tar', source, strip=False)
    jobs = min(16, int(os.environ.get('SLURM_CPUS_PER_TASK', '4')))
    flags = '-O3 -g -fno-omit-frame-pointer'
    run(['cmake', '-S', REPO, '-B', build / 'perflow', '-DPERFLOW_BUILD_TESTS=OFF',
         '-DPERFLOW_BUILD_EXAMPLES=OFF', '-DCMAKE_PREFIX_PATH=' + str(args.deps),
         '-DCMAKE_BUILD_RPATH=' + str(args.deps / 'lib')])
    run(['cmake', '--build', build / 'perflow', '--target', 'perflow_mpi_sampler_timer', 'perflow_post_analysis', '-j', jobs])
    run(['mpicxx', '-O2', '-g', '-shared', '-fPIC', '-I' + str(REPO / 'include'), HERE / 'mpi_probe.cpp', '-ldl', '-o', bins / 'probe.so'])
    run(['mpicxx', '-O2', '-g', '-fno-omit-frame-pointer', HERE / 'controls.cpp', '-o', bins / 'controls'])
    run(['cmake', '-S', args.lulesh_source, '-B', build / 'lulesh', '-DWITH_MPI=ON', '-DWITH_OPENMP=OFF', '-DCMAKE_CXX_FLAGS=' + flags])
    run(['cmake', '--build', build / 'lulesh', '-j', jobs])
    run(['cmake', '-S', build / 'sources/hpcg', '-B', build / 'hpcg', '-DHPCG_ENABLE_MPI=ON', '-DHPCG_ENABLE_OPENMP=OFF', '-DCMAKE_CXX_COMPILER=mpicxx', '-DCMAKE_CXX_FLAGS=' + flags])
    run(['cmake', '--build', build / 'hpcg', '-j', jobs])
    run(['cmake', '-S', build / 'sources/lammps/cmake', '-B', build / 'lammps', '-DBUILD_MPI=ON', '-DBUILD_OMP=OFF', '-DBUILD_SHARED_LIBS=ON', '-DCMAKE_BUILD_TYPE=RelWithDebInfo', '-DCMAKE_CXX_FLAGS=-fno-omit-frame-pointer'])
    run(['cmake', '--build', build / 'lammps', '-j', jobs])
    sweep = build / 'sources/sweep3d-original'
    run(['cpp', '-traditional-cpp', '-P', '-DMPI', 'msg_stuff.cpp', 'mpi_stuff.f'], sweep)
    objects = []
    for name in ('driver', 'read_input', 'decomp', 'inner_auto', 'inner', 'initialize', 'source', 'sweep', 'flux_err', 'octant', 'mpi_stuff'):
        run(['mpifort', '-O3', '-g', '-fno-omit-frame-pointer', '-ffixed-line-length-none', '-fallow-argument-mismatch', '-c', name + '.f', '-o', name + '.o'], sweep)
        objects.append(sweep / (name + '.o'))
    run(['mpicc', '-O2', '-g', '-c', sweep / 'timers.c', '-o', sweep / 'timers.o'])
    # HPC-X ships an unused mpi_f08 library built against an older gfortran.
    # Original Sweep3D uses mpif.h only; retain only libraries it actually uses.
    run(['mpifort', '-Wl,--as-needed', *objects, sweep / 'timers.o', '-o', bins / 'sweep3d'])
    binaries = dict(lulesh=build / 'lulesh/lulesh2.0', hpcg=build / 'hpcg/xhpcg',
                    lammps=build / 'lammps/lmp', sweep3d=bins / 'sweep3d', amss=args.amss_binary)
    for app, binary in binaries.items():
        if not binary.is_file():
            raise FileNotFoundError(binary)
    manifest = dict(schema=1, job_id=os.environ['SLURM_JOB_ID'], sources=lock, binaries={
        app: dict(path=str(path.resolve()), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        for app, path in binaries.items()}, probe=str(bins / 'probe.so'),
        timer=str(build / 'perflow/lib/libperflow_mpi_sampler_timer.so'),
        post=str(build / 'perflow/bin/perflow_post_analysis'), deps=str(args.deps))
    manifest['tool_sha256'] = {name: hashlib.sha256(Path(manifest[name]).read_bytes()).hexdigest()
                              for name in ('probe', 'timer', 'post')}
    manifest['source_sha256'] = {str(path.relative_to(REPO)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (HERE / 'mpi_probe.cpp', HERE / 'controls.cpp', HERE / 'build.py',
                     REPO / 'include/sampling/work_counter.h')}
    manifest['compiler'] = subprocess.check_output(['mpicxx', '--version'], text=True).splitlines()[0]
    (build / 'build-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print('BUILD_READY', build / 'build-manifest.json', flush=True)

if __name__ == '__main__':
    main()
