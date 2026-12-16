"""Audit fresh workflow outputs against raw data and exercise cross-run scaling."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'python'))
from perflow.analysis.evidence_verify import verify
from perflow.dataflow.pass_nodes import MergeEvidenceNode


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=ROOT/'results/pattern')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--cases',nargs='+',default=['lulesh','amss','hpcg','lammps','sweep3d'])
    parser.add_argument('--skip-comparison',action='store_true')
    args=parser.parse_args()
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Slurm required')
    args.output.mkdir(parents=True,exist_ok=False);checks=[]
    load=lambda p:json.loads(Path(p).read_text())
    for case in args.cases:
        version='v2' if case=='sweep3d' else 'v1'
        source=args.root/('highlevel-'+version)/case
        if case=='amss' and not (source/'complete.json').exists():source=args.root/'highlevel-v4/amss'
        complete=load(source/'complete.json')
        assert complete['passed']
        execution=load(complete['result']['execution'])
        assert len(execution['nodes'])==11 and all(n['state']=='completed' for n in execution['nodes'])
        evidence=source/'analysis/execution/evidence-1/bottlenecks.json'
        audit=verify(evidence,args.output/(case+'-audit.json'),expected_apps={case},verbose=False)
        data=load(complete['result']['results'])['outputs']['analysis']['parts']
        assert data['hardware']['status']=='available'
        for mode in ('strong','weak'):
            assert data[mode+'_scalability']['status']=='available'
            assert len(data[mode+'_scalability']['series'])==1
            assert len(data[mode+'_scalability']['series'][0]['baseline_scaling']['points'])>=3
        assert all(row['name'].lower().startswith('mpi_') for row in data['communication']['vertices'])
        assert [row['node_id'] for row in data['communication']['vertices']]==[row['node_id'] for row in data['imbalance']['vertices']]
        checks.append(dict(case=case,paired_runs=audit['paired_runs'],rank_files=audit['hardware_rank_files'],checksums=audit['sha256_files']))
    # These records are adapted from freshly analyzed outputs and immutable raw
    # run metadata solely as a cross-run comparison integration check. No new
    # application process scale is run, and no profiled runtime becomes a baseline.
    evidence=load(args.root/'highlevel-v1/lulesh/analysis/execution/evidence-1/bottlenecks.json')
    compared=[]
    for report in ([] if args.skip_comparison else evidence['applications']):
        mode=report['protocol']['scaling'];inputs={};expected={}
        manifest=load(Path(report['collected_directory'])/'build-manifest.json')
        for index,point in enumerate(report['scales'][:3]):
            p=point['processes'];base=Path(report['collected_directory'])/('P'+str(p))/'rep1'
            baseline=load(base/'baseline-timer/run.json');problem=point['problem']
            collection=dict(application='lulesh',binary_sha256=manifest['binaries']['lulesh']['sha256'],processes=p,
                problem=dict(global_work=problem['work_units'],per_process_work=problem['work_units_per_process'],iterations=problem['iterations']),
                runs=dict(baseline=baseline),settings=dict(PERFLOW_SAMPLING_FREQ=str(report['protocol']['timer_hz'])),
                sampling='fixed',samples=str(base/'timer/samples'))
            inputs['run_'+str(index+1)]=dict(collection=collection,scales=[point],overheads=[],evidence=[])
            expected[p]=baseline['application_s']
        result=MergeEvidenceNode(3,mode,manifest['post'],args.output/('compare-'+mode)).execute(inputs)['evidence']
        assert {p['processes']:p['baseline_s'] for p in result['scaling']['points']}==expected
        compared.append(dict(mode=mode,processes=sorted(expected),unprofiled_baselines_equal=True))
    result=dict(passed=True,cases=checks,cross_run_comparison=compared,new_application_runs=False)
    (args.output/'complete.json').write_text(json.dumps(result,indent=2)+'\n')
    print('HIGHLEVEL_RAW_EVIDENCE_AUDIT_PASS='+json.dumps(result),flush=True)


if __name__=='__main__':main()
