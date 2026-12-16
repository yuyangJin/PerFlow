"""Audit the five-app acceptance bundle against the original raw collection."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import statistics
import re
import sys

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[2]
sys.path.insert(0,str(REPO/'python'))
from perflow.analysis.bottlenecks import counters
from .scaling_cases import case_for,validate_series,check_actual_input,observed_case

def load(path):return json.loads(Path(path).read_text())
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def verify(bundle_path,output,expected_apps=None,verbose=True):
    if not os.environ.get('SLURM_JOB_ID'):
        raise RuntimeError('Evidence audit requires Slurm')
    bundle=load(bundle_path)
    expected=set(expected_apps) if expected_apps is not None else {'lulesh','amss','hpcg','lammps','sweep3d'}
    both=bundle.get('kind')=='strong_weak_bottleneck_bundle'
    assert len(bundle['applications'])==len(expected)*(2 if both else 1)
    assert {r['application'] for r in bundle['applications']}==expected
    if both:
        assert {(r['application'],r['protocol']['scaling']) for r in bundle['applications']}=={(app,mode) for app in expected for mode in ('strong','weak')}
    summary=[];rank_files=0;file_checks=0;paired_runs=0
    for report in bundle['applications']:
        root=Path(report['collected_directory']);protocol=load(root/'protocol.json')
        assert report['protocol']==protocol and protocol['repetitions']>=2
        assert len(set(protocol['scales']))>=2
        assert report['calibration']['passed'] and all(report['calibration']['checks'].values())
        assert digest(report['source_manifest']['binaries'][report['application']]['path'])==report['source_manifest']['binaries'][report['application']]['sha256']
        times={};problems=[]
        explicit=protocol.get('workload_policy')=='explicit-scaling-v1'
        if explicit:
            assert protocol['problem_series']==[case_for(protocol['app'],p,protocol['scaling']) for p in protocol['scales']]
        for point in report['scales']:
            p=point['processes'];values=[]
            problem=observed_case(protocol['app'],p,protocol['scaling'],root/('P'+str(p))/'rep1/baseline-counter')
            problems.append(problem)
            if point.get('problem'):assert point['problem']==problem
            if explicit:check_actual_input(root/('P'+str(p))/'warmup',case_for(protocol['app'],p,protocol['scaling']))
            for rep in range(1,protocol['repetitions']+1):
                directory=root/('P'+str(p))/('rep'+str(rep))
                rows=[load(path) for path in (directory/'counter/samples').glob('rank_*.json')]
                assert len(rows)==p
                metrics=counters(rows);rank_files+=len(rows)
                assert metrics['ipc']>0 and metrics['cache_mpki']>=0
                for mode in ('counter','timer'):
                    base=load(directory/('baseline-'+mode)/'run.json')
                    measured=load(directory/mode/'run.json')
                    assert base['app']==measured['app']==report['application']
                    assert base['processes']==measured['processes']==p
                    assert not base['exit_code'] and not measured['exit_code']
                    for name in ('baseline-'+mode,mode):
                        assert observed_case(protocol['app'],p,protocol['scaling'],directory/name)==problem
                        if explicit:check_actual_input(directory/name,case_for(protocol['app'],p,protocol['scaling']))
                    assert (directory/('baseline-'+mode)/'run.json').stat().st_mtime_ns <= (directory/mode/'command.json').stat().st_mtime_ns
                    values.append(base['application_s'] if base['application_s'] is not None else base['launch_wall_s'])
                    paired_runs+=1
            times[p]=statistics.fmean(values)
            assert point['sample_balance']['num_ranks']==p
            assert point['calltree']['total_samples']>0
        validate_series(problems)
        for item in report['evidence']:
            path=root/item['path']
            assert path.stat().st_size==item['bytes'] and digest(path)==item['sha256'],path
            file_checks+=1
        for point in report['scaling']['points']:
            assert abs(point['baseline_s']-times[point['processes']])<1e-12
            ideal=times[min(times)]*(min(times)/point['processes'] if protocol['scaling']=='strong' else 1)
            assert abs(point['efficiency']-ideal/times[point['processes']])<1e-12
        last=report['scales'][-1]
        kernel_patterns=dict(lulesh=r'Calc|Lagrange|TimeIncrement',amss=r'bssn|rhs|fderiv|diff',
            hpcg=r'Compute|CG_ref|ExchangeHalo',lammps=r'LAMMPS_NS::.*(Pair|Verlet|Neighbor)',
            sweep3d=r'sweep_|octant_|inner_|source_')
        kernels=[row['function'] for scale in report['scales'] for row in scale['hotspots']
                 if re.search(kernel_patterns[report['application']],row['function'],re.I)]
        assert kernels, 'No real application kernel resolved: '+report['application']
        summary.append(dict(app=report['application'],collection_job=report['collection_job'],scales=protocol['scales'],
            resolved_kernels=sorted(set(kernels)),
            scaling=protocol['scaling'],efficiency=report['scaling']['points'][-1]['efficiency'],
            ipc=last['metrics']['ipc'],cache_mpki=last['metrics']['cache_mpki'],
            hardware_status=next(d['status'] for d in last['diagnoses'] if d['kind']=='memory'),
            baseline_s=times,application_overheads_pct=[r['application_overhead_pct'] for r in report['overheads']],
            launch_overheads_pct=[r['launch_overhead_pct'] for r in report['overheads']]))
    result=dict(passed=True,job_id=os.environ['SLURM_JOB_ID'],applications=summary,
        hardware_rank_files=rank_files,paired_runs=paired_runs,sha256_files=file_checks,
        strong_weak_coverage=both,
        independent_applications=len(expected),
        checks=[('five distinct real applications' if len(expected)==5 else 'selected application coverage'),*(['both strong and weak modes for every application'] if both else []),
                'actual-input strong/weak work invariants','all ranks complete and counters valid','physical core binding',
                'baseline before every collector','same application/scale for every pair','repeat-derived baseline efficiency',
                'call trees/rank balance complete','all raw evidence checksums','hardware positive/negative controls'])
    Path(output).write_text(json.dumps(result,indent=2)+'\n')
    if verbose:print('FIVE_APPLICATION_AUDIT_PASS',json.dumps(result),flush=True)
    else:print(f'EVIDENCE_AUDIT_PASS applications={len(expected)} series={len(summary)} paired_runs={paired_runs} rank_files={rank_files} checksums={file_checks}',flush=True)
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--bundle',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();verify(args.bundle,args.output)
