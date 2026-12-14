"""Explain already evaluated component errors; never changes model parameters."""
import argparse,collections,json,pathlib,statistics,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.analysis.work_templates import descriptors,material_work,phase_work
from perflow.analysis.work_model import sha256_file


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--model',required=True);parser.add_argument('--validation',required=True)
    parser.add_argument('--output',required=True);args=parser.parse_args()
    model_root=pathlib.Path(args.model);validation=pathlib.Path(args.validation)
    model=json.loads((model_root/'model.json').read_text());checks=json.loads((validation/'holdout-checks.json').read_text())
    assert checks['model_sha256']==sha256_file(model_root/'model.json')
    runs=json.loads((validation/'validation-report.json').read_text())['parts']['components']['runs'];phases=collections.defaultdict(list)
    for run in runs:
        for component in run['components']:phases[component['phase']].append(component)
    results=[]
    for phase,rows in phases.items():
        p=len(rows[0]['rank_actual_compute_s'])
        observed=[statistics.fmean(row['rank_actual_compute_s'][r] for row in rows) for r in range(p)]
        predicted=rows[0]['rank_predicted_compute_s']
        mpi=statistics.fmean(row['actual_mpi_s'] for row in rows)
        if statistics.fmean(observed)<.05 and mpi<.05:continue
        details=[]
        for rank in sorted(range(p),key=observed.__getitem__,reverse=True)[:5]:
            material=material_work(rank);estimated=phase_work(model['phases'][phase]['instructions'],descriptors(rank,p,material))
            work=statistics.fmean(row['rank_actual_instructions'][rank] for row in rows)
            details.append(dict(rank=rank,actual_compute_s=observed[rank],predicted_compute_s=predicted[rank],
                compute_error_pct=100*(predicted[rank]/observed[rank]-1) if observed[rank] else None,
                instruction_error_pct=100*(estimated/work-1) if work else None,
                weighted_elements=material['weighted_elements'],region_elements=material['region_elements']))
        result=dict(phase=phase,source_frames=rows[0]['source_frames'],mean_actual_compute_s=statistics.fmean(observed),
            mean_predicted_compute_s=statistics.fmean(predicted),mean_actual_mpi_s=mpi,mean_predicted_mpi_s=rows[0]['predicted_mpi_s'],
            actual_origin_compute_s=observed[0],predicted_origin_compute_s=predicted[0],
            predicted_slowest_rank=max(range(p),key=predicted.__getitem__),actual_slowest_ranks=details)
        results.append(result);print(json.dumps(result),flush=True)
    pathlib.Path(args.output).write_text(json.dumps(dict(is_prediction=False,uses_previously_evaluated_holdout=True,
        model_sha256=checks['model_sha256'],components=results),indent=2)+'\n')


if __name__=='__main__':main()
