"""Training-only persistent cost residuals and workload/placement correlations."""
import argparse,collections,json,math,pathlib,statistics,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.analysis.work_model import sha256_file
from perflow.analysis.work_templates import descriptors,material_work,coordinates
from perflow.analysis.work_mix import instruction_mix,predict_mix_cost
from perflow.analysis.work_quantity_model import predict_cost
from perflow.analysis.platform_costs import domain_load


def correlation(left,right):
    a=statistics.fmean(left);b=statistics.fmean(right)
    denominator=math.sqrt(sum((v-a)**2 for v in left)*sum((v-b)**2 for v in right))
    return sum((x-a)*(y-b) for x,y in zip(left,right))/denominator if denominator else None


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--model',required=True);parser.add_argument('--audit',required=True)
    parser.add_argument('--output',required=True);args=parser.parse_args()
    model=json.loads(pathlib.Path(args.model).read_text());audit=json.loads(pathlib.Path(args.audit).read_text());reports=[]
    for phase in audit['phases']:
        p=phase['processes'];name=phase['phase'];source=model['phases'][name]
        if p not in model['training_processes']:raise ValueError('Non-training scale in cost audit')
        rows=[]
        for row in phase['rows']:
            rank=row['rank'];material=material_work(rank);features=descriptors(rank,p,material)
            placement=model['placements'][str(p)][rank];load=domain_load(model['placements'][str(p)],rank)
            prediction=(predict_mix_cost(source['instruction_mix_cost'],instruction_mix(source['instructions'],features),load)
                        if 'instruction_mix_cost' in source else
                        predict_cost(source['cost'],row['estimated_instructions'],row['estimated_cache_misses'],load))
            if prediction<=0:continue
            region_sizes=material['region_elements'];x,y,z=coordinates(rank,round(p**(1/3)))
            rows.append(dict(rank=rank,repetition=row['repetition'],residual=math.log(row['seconds']/prediction),
                predictors=dict(material_ratio=material['weighted_elements']/material['elements'],
                    largest_region=max(region_sizes),expensive_region=region_sizes[-1],
                    region_concentration=sum(v*v for v in region_sizes)/material['elements']**2,
                    x=x,y=y,z=z,cpu_in_numa=placement['cpu']%32,numa=placement['numa'],root=int(rank==0))))
        byrep=collections.defaultdict(list)
        for row in rows:byrep[row['repetition']].append(row)
        for group in byrep.values():
            mean=statistics.fmean(row['residual'] for row in group)
            for row in group:row['centered_residual']=row['residual']-mean
        byrank=collections.defaultdict(list)
        for row in rows:byrank[row['rank']].append(row)
        ranks=sorted(byrank);means=[statistics.fmean(row['centered_residual'] for row in byrank[rank]) for rank in ranks]
        within=statistics.fmean(statistics.variance(row['centered_residual'] for row in byrank[rank]) for rank in ranks)
        count=statistics.fmean(len(byrank[rank]) for rank in ranks)
        persistent=max(0,statistics.pvariance(means)-within/count)
        reports.append(dict(processes=p,phase=name,mean_compute_s=phase['mean_compute_s'],
            unit_cost_family='work_mixture' if 'instruction_mix_cost' in source else 'instruction_cache',
            persistent_log_variance=persistent,within_rank_log_variance=within,
            persistent_cost_cv_pct=100*math.sqrt(math.expm1(persistent)),
            intraclass_correlation=persistent/(persistent+within) if persistent+within else None,
            correlations={key:correlation(means,[byrank[rank][0]['predictors'][key] for rank in ranks])
                          for key in rows[0]['predictors']},
            rank_centered_log_effects=means,ranks=ranks))
    result=dict(training_only=True,model_sha256=sha256_file(args.model),phases=reports,
        warning='Residual correlations are diagnostic associations; no causal hardware interpretation or MPI wait fit')
    pathlib.Path(args.output).write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    for row in reports:
        if row['processes']==model['template_processes']:print(json.dumps({k:v for k,v in row.items() if k not in ('ranks','rank_centered_log_effects')}),flush=True)
    # Nonblocking call durations are reported separately, never relabeled pure
    # transport cost: Isend/Irecv may make progress on other requests.
    totals=collections.defaultdict(float);call_totals=collections.defaultdict(float);n=0
    directories={str(pathlib.Path(r['path']).parent) for r in model['training_inputs'] if pathlib.Path(r['path']).name=='summary.json'}
    for directory in directories:
        root=pathlib.Path(directory);summary=json.loads((root/'summary.json').read_text())
        if summary['ranks']!=model['template_processes']:continue
        for path in (root/'samples').glob('*.work.json'):
            row=json.loads(path.read_text());n+=1
            for component in row['components']:
                totals[component['function']]+=component['communication']['wall_s'];call_totals[component['function']]+=component['calls']
    print('TRAINING_MEAN_MPI_BY_FUNCTION',json.dumps({name:dict(observed_s=totals[name]/n,calls=call_totals[name]/n,
        model_local_posting_s=model['local_api_s'].get(name,0)*call_totals[name]/n) for name in sorted(totals)}),flush=True)


if __name__=='__main__':main()
