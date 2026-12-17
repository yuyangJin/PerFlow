"""Run fixed/adaptive timer and PMPI acquisition on one unchanged case.

Submit through compare_sampling.sbatch with the same allocation as run_<case>.
Each sampler family gets an unsampled warm-up and a fresh baseline. Analysis
is separate, outside the timed application region, in compare_traces.py.
"""
import argparse
import importlib.util
import json
import os
import pathlib
import subprocess
import time

import run_case as case_runner

COMM_SETTINGS = dict(PERFLOW_COMM_INIT_PROB='1', PERFLOW_COMM_MIN_PROB=str(1/256),
    PERFLOW_COMM_STABLE_N='8', PERFLOW_COMM_HISTORY='8', PERFLOW_COMM_RESET='any',
    PERFLOW_COMM_CONTEXT='full', PERFLOW_COMM_SEED='17', PERFLOW_COMM_MAX_SAMPLES='4000000')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', required=True)
    parser.add_argument('--case', choices=case_runner.CASES, required=True)
    args = parser.parse_args()
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Submit through Slurm')
    root = pathlib.Path(args.root).resolve()
    case = case_runner.CASES[args.case]
    plan = case_runner.preflight(root, args.case)
    record, timer_library, binary = case_runner.paths(root, case)
    comm_library = pathlib.Path(os.environ.get('PERFLOW_COMM_LIBRARY', str(timer_library.parent/'libperflow_mpi_comm_sampler.so'))).resolve()
    if not comm_library.is_file():
        raise ValueError('Missing PMPI sampler: '+str(comm_library))
    hosts = subprocess.check_output(['scontrol','show','hostnames',os.environ['SLURM_JOB_NODELIST']], text=True).split()
    hosts = [h.split('.')[0] for h in hosts]
    if len(hosts) != case['nodes']:
        raise ValueError('Wrong node allocation')
    out = case_runner.results_root(root)/'comparison'/args.case/os.environ['SLURM_JOB_ID']
    out.mkdir(parents=True, exist_ok=False)
    hostfile = out/'hostfile'
    hostfile.write_text(''.join(h+' slots=128 max_slots=128\n' for h in hosts))
    plan.update(hosts=hosts, repository=str(root), timer_library_sha256=case_runner.digest(timer_library),
        comm_library=str(comm_library), comm_library_sha256=case_runner.digest(comm_library),
        binary_sha256=case_runner.digest(binary), runner_sha256=case_runner.digest(__file__),
        protocol='Per family: unsampled warm-up, unsampled baseline, fixed acquisition, adaptive acquisition. One measured run per mode.')
    plan['transport_environment'] = {key:os.environ[key] for key in ('UCX_TLS','UCX_NET_DEVICES','OMPI_MCA_pml') if key in os.environ}
    case_runner.save(out/'protocol.json', plan)
    subprocess.run(['scontrol','write','batch_script',os.environ['SLURM_JOB_ID'],str(out/'submitted.sbatch')], check=True)
    with (out/'slurm-job.txt').open('w') as log:
        subprocess.run(['scontrol','show','job','-dd',os.environ['SLURM_JOB_ID']],stdout=log,check=True)
    print('COMPARISON_RESULT_DIR='+str(out), flush=True)
    generator = None
    if case['app'] == 'amss':
        spec = importlib.util.spec_from_file_location('sampling_amss_input',root/'scripts/adaptive/prepare_case.py')
        generator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(generator)
    launch = ['mpirun','--stdin','none','--mca','memory','^patcher','--hostfile',str(hostfile),
        '--map-by','node' if case['nodes']>1 else 'core','--bind-to','core','--report-bindings',
        '-x','UCX_MEM_EVENTS','-x','UCX_MEM_MMAP_HOOK_MODE','-x','LD_LIBRARY_PATH',
        '-x','OMP_NUM_THREADS','-x','OPENBLAS_NUM_THREADS','-n',str(case['processes'])]
    scripts = pathlib.Path(__file__).resolve().parent
    reports = {}
    modes = ['timer-warmup','timer-baseline','timer-fixed','timer-adaptive',
             'comm-warmup','comm-baseline','comm-fixed','comm-adaptive']
    for index, mode in enumerate(modes):
        directory = out/mode
        directory.mkdir()
        local = pathlib.Path('/tmp')/('perflow-comparison-'+os.environ['SLURM_JOB_ID'])/mode/'samples'
        numeric = None
        if generator:
            generator.generate(directory, case['cells'], case['steps'])
            numeric = pathlib.Path('/tmp')/('pc'+os.environ['SLURM_JOB_ID']+str(index))
            if len(str(numeric))>20:
                raise ValueError('AMSS output path too long')
            input_path = directory/'case.input'
            input_path.write_text(input_path.read_text().replace('ABE::output dir = output','ABE::output dir = '+str(numeric)))
            metadata = json.loads((directory/'case.json').read_text())
            metadata.update(input_sha256=case_runner.digest(input_path),numeric_output_directory=str(numeric))
            case_runner.save(directory/'case.json',metadata)
        archives = directory/'rank-archives'
        case_runner.stage(scripts,case,'init',local,numeric,archives)
        env = {k:v for k,v in os.environ.items() if not k.startswith(('PERFLOW_TIMER_','PERFLOW_COMM_')) and
               k not in ('PERFLOW_SAMPLING_FREQ','PERFLOW_OUTPUT_DIR','LD_PRELOAD')}
        env.update(UCX_MEM_EVENTS='n',UCX_MEM_MMAP_HOOK_MODE='none',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1')
        command = launch.copy()
        sampled = mode.endswith(('fixed','adaptive'))
        settings = {}
        if sampled:
            adaptive = mode.endswith('adaptive')
            if mode.startswith('timer'):
                settings = case_runner.SETTINGS.copy()
                if not adaptive:
                    settings.update(PERFLOW_TIMER_ADAPTIVE='0',PERFLOW_TIMER_JITTER='0',PERFLOW_TIMER_OVERHEAD_BUDGET='0')
                library = timer_library
            else:
                settings = dict(COMM_SETTINGS,PERFLOW_COMM_ADAPTIVE=str(int(adaptive)))
                library = comm_library
            env.update(settings)
            for key in settings:
                command += ['-x',key]
            command += [str(record),'--library',str(library),'--output',str(local),'--']
        command += [str(binary)]+(['case.input'] if generator else ['-s',str(case['size']),'-i',str(case['steps'])])
        started = time.perf_counter()
        try:
            with (directory/'run.log').open('w') as log:
                result = subprocess.run(command,cwd=directory,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=600)
        except subprocess.TimeoutExpired:
            case_runner.save(directory/'run.json',dict(mode=mode,command=command,settings=settings,
                status='timeout',timeout_s=600,launch_wall_s=time.perf_counter()-started))
            raise
        report = dict(mode=mode,command=command,exit_code=result.returncode,
            launch_wall_s=time.perf_counter()-started,settings=settings)
        case_runner.save(directory/'run.json',report)
        if result.returncode:
            raise RuntimeError(f'{mode} exit={result.returncode}; see {directory}/run.log')
        report['application_s'] = case_runner.runtime(case,directory/'run.log')
        if sampled:
            baseline = reports[mode.split('-')[0]+'-baseline']
            report['application_overhead_pct'] = 100*(report['application_s']/baseline['application_s']-1)
            report['launch_overhead_pct'] = 100*(report['launch_wall_s']/baseline['launch_wall_s']-1)
            # Save the paired cost before inspecting or analyzing trace data.
            case_runner.save(directory/'run.json',report)
            print(json.dumps(report),flush=True)
            case_runner.stage(scripts,case,'archive',local,numeric,archives)
            pattern = r'perflow_comm_rank_(\d+)\.ctx\.txt' if mode.startswith('comm') else r'perflow_mpi_rank_(\d+)\.pflw'
            distribution = case_runner.unpack(archives,directory/'samples',case['processes'],hosts,pattern)
            report['rank_distribution'] = distribution
        case_runner.save(directory/'run.json',report)
        reports[mode] = report
    case_runner.save(out/'runs.json',dict(case=args.case,configuration=case,runs=reports))
    print('COMPARISON_COLLECTION_COMPLETE',flush=True)


if __name__ == '__main__':
    main()
