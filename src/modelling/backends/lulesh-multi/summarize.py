"""Compact, independently timed multi-node outcomes; no new workload runs."""
import argparse,pathlib,re
import backend
def main():
    p=argparse.ArgumentParser()
    for key in ('root','collection','analysis','output'):p.add_argument('--'+key,required=True)
    a=p.parse_args();config=dict(root=a.root,collection=a.collection,output=a.analysis)
    data=backend.load(config);analysis=pathlib.Path(a.analysis);out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=True)
    direct=backend.read(analysis/'direct-report.json');workflow=backend.read(analysis/'04-workflow-checks.json');applications={}
    for app,report in direct['applications'].items():
        cases=[c for c in direct['sampling']['cases'] if c['application']==app];timings=[];base=backend.points(data,app)[0]
        for point in backend.points(data,app):
            baseline=backend.precise_time(data,app,point,'baseline')
            timings.append(dict(processes=point,nodes=4,baseline_s=baseline,
                adaptive_s=backend.precise_time(data,app,point,'adaptive'),
                adaptive_overhead_pct=backend.overhead(data,app,point,'adaptive'),
                reference_overhead_pct=backend.overhead(data,app,point,'reference'),
                comm_overhead_pct=backend.overhead(data,app,point,'comm'),
                reference=backend.run_meta(data,app,point,'reference')['exports'],
                baseline_relative_efficiency=backend.precise_time(data,app,base,'baseline')/baseline*base/point))
        completion=[]
        for point in backend.points(data,app):
            for mode in ('baseline','adaptive','reference','comm'):
                text=(pathlib.Path(data['directory'])/app/f'P{point}'/mode/'run.log').read_text()
                if app=='lulesh':
                    match=re.search(r'Iteration count\s*=\s*(\d+)',text);complete=bool(match) and int(match[1])==300
                else:
                    steps=[int(v) for v in re.findall(r'Timestep\s*#\s*(\d+)',text)]
                    complete=steps==list(range(1,13)) and 'Simulation is successfully done' in text
                completion.append(dict(processes=point,mode=mode,complete=complete))
        functional=dict(adaptive=all(c['functional'] and c['dynamic_control'] for c in cases),
            time_model=report['time_model']['functional_passed'],volume_model=report['volume_model']['functional_passed'],
            source_hotspots=bool(report['hotspots']['hotspots']) and any(h.get('location',{}).get('line',0)>0 for h in report['hotspots']['hotspots']),
            balance=bool(report['balance']['entries']),scalability=len(report['scalability']['scales'])==4,
            high_level=workflow['passed'],requested_workload_completed=all(c['complete'] for c in completion))
        reference_quality=abs(timings[-1]['reference_overhead_pct'])<=5
        applications[app]=dict(functional_checks=functional,functional_passed=all(functional.values()),timings=timings,
            sampling_overhead_5pct_passed=all(c['overhead_passed'] for c in cases),
            sampling_max_overhead_pct=max(c['overhead_pct'] for c in cases),
            time_model=report['time_model'],volume_model=report['volume_model'],
            workload_completion=completion,independent_reference_quality=dict(acceptable_for_precision_check=reference_quality,
                target_pair_difference_pct=timings[-1]['reference_overhead_pct'],screening_limit_pct=5,
                reason='Single paired reference difference exceeds screening limit; cannot separate observer effect from run variation' if not reference_quality else 'Paired difference within screening limit; still only one pair'),
            quantitative_time_10pct_passed=reference_quality and report['time_model']['precision_10pct_passed'],
            sample_balance_exists=report['balance']['exists'],
            source_hotspots=report['hotspots']['hotspots'][:5],balance_top=report['balance']['entries'][:3],
            scalability_summary=report['scalability']['summary'],scalability_bottlenecks=report['scalability']['bottlenecks'][:5])
    result=dict(nodes=['kp101','kp102','kp103','kp104'],prediction_limit_pct=10,sampling_limit_pct=5,
        functional_passed=all(r['functional_passed'] for r in applications.values()),applications=applications,workflow=workflow,
        notes=['Existing empirical time model is a functional multi-node baseline, not the accepted single-node instruction-work model',
            'Largest scale held out from fit; retrospective holdout, not a new prospective freeze experiment',
            'Full-comm timing/overlap and cross-node timestamp alignment not quantitatively validated',
            'One paired run per scale; negative overhead reflects variation, not a guaranteed speedup'])
    backend.save(out/'multi-summary.json',result)
    print('BOTH_APPLICATIONS_MULTINODE_SUMMARY_COMPLETE',result['functional_passed'],flush=True)
if __name__=='__main__':main()
