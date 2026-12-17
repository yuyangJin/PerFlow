"""Compact evidence and diagnostic replay. Does not alter the frozen model."""
import argparse
import pathlib
import statistics
from collect import read_run
from reports import read,frozen
from predict import evaluate,save,digest


def main():
    p=argparse.ArgumentParser()
    for key in ('analysis','model','target'):p.add_argument('--'+key,required=True)
    a=p.parse_args();out=pathlib.Path(a.analysis)
    model,prediction,record=frozen(a.model);trace=read_run(pathlib.Path(a.target)/'trace',True)
    reference=read_run(pathlib.Path(a.target)/'reference')
    replay=evaluate(model,[r['events'] for r in trace['ranks']],observed_work=True)
    sampled=read(out/'01-sampling.json');validated=read(out/'02-prediction.json');b=read(out/'03-bottlenecks.json')
    functions={name:statistics.fmean(next((f['wall_s'] for f in r['functions'] if f['function']==name),0)
        for r in reference['ranks']) for name in sorted({f['function'] for r in reference['ranks'] for f in r['functions']})}
    result=dict(sampling=dict(passed=sampled['passed'],overhead_pct=sampled['application_overhead_pct'],
        initial_pilot_overhead_pct=sampled['initial_pilot']['application_overhead_pct'],
        raw_samples=[r['raw_samples'] for r in sampled['ranks']],dynamic_rates=[r['samples_at_levels'] for r in sampled['ranks']]),
        prediction=dict(passed=validated['passed'],checks=validated['checks'],metrics=validated['metrics'],
            per_rank_max_absolute_compute_error_pct=max(abs(r['compute_error_pct']) for r in validated['per_rank']),
            per_rank_max_absolute_communication_error_pct=max(abs(r['communication_error_pct']) for r in validated['per_rank'])),
        strong_scalability=b['strong_scalability'],hotspots=b['hotspots']['hotspots'][:8],
        sampled_imbalance=b['sample_balance']['exists'],
        component_imbalance=b['component_diagnosis']['exists'],
        largest_compute_components=b['component_diagnosis']['components'][:8],
        waiting_causes=b['component_diagnosis']['waiting_causes'][:5],
        reference_mpi_mean_by_function_s=functions,
        diagnostic_replay=dict(not_a_prediction=True,uses_observed_target_compute_gaps=True,
            mpi_mean_s=statistics.fmean(replay['communication_s']),region_s=replay['region_s'],
            measured_trace_mpi_mean_s=statistics.fmean(r['mpi_s'] for r in trace['ranks']),
            graph_nodes=replay['graph_nodes'],messages=replay['messages'],collectives=replay['collectives']),
        workflow=read(out/'04-workflow-checks.json'),freeze=record,
        files={p.name:digest(p) for p in sorted(out.glob('0*.json'))})
    save(out/'run-summary.json',result)
    print('AMSS_EVIDENCE_SUMMARY_COMPLETE')


if __name__=='__main__':main()
