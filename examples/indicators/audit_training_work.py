"""Diagnose quantity/cost residuals using training inputs only, never target data."""
import argparse,collections,json,math,pathlib,statistics,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.analysis.work_model import sha256_file
from perflow.analysis.work_templates import phase_keys,phase_work,descriptors,material_work
from perflow.analysis.work_quantity_model import predict_cost
from perflow.analysis.platform_costs import domain_load


def correlation(left,right):
    a=statistics.fmean(left);b=statistics.fmean(right)
    denominator=math.sqrt(sum((v-a)**2 for v in left)*sum((v-b)**2 for v in right))
    return sum((x-a)*(y-b) for x,y in zip(left,right))/denominator if denominator else None


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--model',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args();path=pathlib.Path(args.model);model=json.loads(path.read_text())
    directories=sorted({str(pathlib.Path(row['path']).parent) for row in model['training_inputs']
                        if pathlib.Path(row['path']).name=='summary.json'})
    # The manifest is a flat list of actual hashed files, so derive directories
    # from the summary paths rather than inferring a collection/target path.
    if not directories:
        raise ValueError('Training manifest does not name directories')
    records=collections.defaultdict(list)
    for directory in directories:
        directory=pathlib.Path(directory);summary=json.loads((directory/'summary.json').read_text());p=summary['ranks']
        if p not in model['training_processes']:raise ValueError('Audit input is not a training scale')
        for counter in (directory/'samples').glob('*.work.json'):
            row=json.loads(counter.read_text());rank=row['rank'];keys=phase_keys(directory,rank)
            totals=collections.defaultdict(lambda:dict(instructions=0,cache_misses=0,seconds=0))
            for component in row['components']:
                phase=keys[component['context']];values=component['compute_before']
                totals[phase]['instructions']+=values['instructions'];totals[phase]['cache_misses']+=values['cache_misses']
                totals[phase]['seconds']+=values['wall_s']
            totals['COMPUTE_TAIL']={key:row['compute'][field]-sum(v[key] for v in totals.values())
                                   for key,field in (('instructions','instructions'),('cache_misses','cache_misses'),('seconds','wall_s'))}
            features=descriptors(rank,p,material_work(rank));load=domain_load(model['placements'][str(p)],rank)
            for phase,actual in totals.items():
                phase_model=model['phases'][phase];instructions=phase_work(phase_model['instructions'],features)
                misses=phase_work(phase_model['cache_misses'],features,load)
                cost=predict_cost(phase_model['cost'],instructions,misses,load)
                actual_work_cost=predict_cost(phase_model['cost'],actual['instructions'],actual['cache_misses'],load)
                records[(p,phase)].append(dict(rank=rank,repetition=directory.name,**actual,
                    estimated_instructions=instructions,estimated_cache_misses=misses,estimated_seconds=cost,
                    actual_work_seconds=actual_work_cost,work_and_cost_residual=actual['seconds']/cost if cost else None,
                    cost_residual=actual['seconds']/actual_work_cost if actual_work_cost else None))
    output=[]
    for (p,phase),rows in sorted(records.items()):
        actual=statistics.fmean(r['seconds'] for r in rows)
        if actual<0.1:continue
        ratios=[r['work_and_cost_residual'] for r in rows if r['work_and_cost_residual'] is not None]
        byrep=collections.defaultdict(dict)
        for row in rows:byrep[row['repetition']][row['rank']]=row
        repetition_maps=list(byrep.values());repeat_correlations=[]
        for previous,current in zip(repetition_maps,repetition_maps[1:]):
            ranks=sorted(set(previous)&set(current))
            repeat_correlations.append(correlation([previous[r]['work_and_cost_residual'] for r in ranks],
                                                   [current[r]['work_and_cost_residual'] for r in ranks]))
        output.append(dict(processes=p,phase=phase,mean_compute_s=actual,
            predicted_mean_compute_s=statistics.fmean(r['estimated_seconds'] for r in rows),
            quantity_bias_pct={key:100*(sum(r['estimated_'+key] for r in rows)/sum(r[key] for r in rows)-1)
                               for key in ('instructions','cache_misses') if sum(r[key] for r in rows)},
            rank_phase_residual_cv_pct=100*statistics.pstdev(ratios)/statistics.fmean(ratios),
            rank_phase_residual_range=[min(ratios),max(ratios)],repeat_rank_correlations=repeat_correlations,
            rows=rows))
    result=dict(training_only=True,model_sha256=sha256_file(path),directories=directories,phases=output,
        limitation='Calibration residuals are diagnostics, not blind prediction accuracy or hardware-cause proof')
    pathlib.Path(args.output).write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='phases'}),flush=True)
    for row in output:
        if row['processes']==model['template_processes']:print(json.dumps({k:v for k,v in row.items() if k!='rows'}),flush=True)


if __name__=='__main__':main()
