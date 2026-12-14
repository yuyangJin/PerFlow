"""Rank-block validation of work-mixture costs using frozen training data only."""
import argparse,collections,json,math,pathlib,statistics,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.analysis.work_mix import instruction_mix,fit_mix_cost,mix_cost
from perflow.analysis.work_quantity_model import nnls
from perflow.analysis.work_templates import descriptors,material_work
from perflow.analysis.platform_costs import domain_load
from perflow.analysis.work_model import sha256_file


def rmse(errors):return math.sqrt(statistics.fmean(e*e for e in errors))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--model',required=True);parser.add_argument('--audit',required=True)
    parser.add_argument('--output',required=True);args=parser.parse_args()
    model_path=pathlib.Path(args.model);model=json.loads(model_path.read_text());audit=json.loads(pathlib.Path(args.audit).read_text())
    assert audit['model_sha256']==sha256_file(model_path)
    groups=collections.defaultdict(list)
    for phase in audit['phases']:
        p=phase['processes']
        if p not in model['training_processes']:raise ValueError('Audit contains a non-training scale')
        for source in phase['rows']:
            row=dict(source,p=p,phase=phase['phase']);rank=row['rank']
            row['instruction_mix']=instruction_mix(model['phases'][row['phase']]['instructions'],descriptors(rank,p,material_work(rank)))
            row['load']=domain_load(model['placements'][str(p)],rank)
            assert abs(sum(row['instruction_mix'])-row['estimated_instructions'])<1e-4
            groups[row['phase']].append(row)
    reports=[]
    for phase,rows in sorted(groups.items()):
        errors=[];old_errors=[];fold_reports=[];coefficients=[]
        for load in sorted({r['load'] for r in rows}):
            group=[r for r in rows if r['load']==load]
            full=fit_mix_cost(group);coefficients.append(dict(load=load,coefficients=full))
            for fold in range(4):
                train=[r for r in group if r['rank']%4!=fold];test=[r for r in group if r['rank']%4==fold]
                if not train or not test:continue
                costs=fit_mix_cost(train)
                old=nnls([[r['instructions']/1e9,r['cache_misses']/1e8] for r in train],[r['seconds'] for r in train])
                new_errors=[mix_cost(costs,r['instruction_mix'])/r['seconds']-1 for r in test]
                reference_errors=[(old[0]*r['estimated_instructions']/1e9+old[1]*r['estimated_cache_misses']/1e8)/r['seconds']-1 for r in test]
                errors.extend(new_errors);old_errors.extend(reference_errors)
                fold_reports.append(dict(load=load,fold=fold,test_ranks=sorted({r['rank'] for r in test}),
                    mixture_rmse_pct=100*rmse(new_errors),old_rmse_pct=100*rmse(reference_errors)))
        reconstruction=[mix_cost(next(c['coefficients'] for c in coefficients if c['load']==r['load']),r['instruction_mix'])/r['seconds']-1 for r in rows]
        report=dict(phase=phase,mean_compute_s=statistics.fmean(r['seconds'] for r in rows),
            mixture_rank_block_rmse_pct=100*rmse(errors),old_rank_block_rmse_pct=100*rmse(old_errors),
            reconstruction_rmse_pct=100*rmse(reconstruction),unit_cost_anchors=coefficients,folds=fold_reports)
        reports.append(report);print(json.dumps({k:v for k,v in report.items() if k!='folds'}),flush=True)
    pathlib.Path(args.output).write_text(json.dumps(dict(training_only=True,model_sha256=audit['model_sha256'],
        validation='rank modulo 4 held out across all repetitions, within measured occupancy; quantity adapter frozen',phases=reports),indent=2)+'\n')


if __name__=='__main__':main()
