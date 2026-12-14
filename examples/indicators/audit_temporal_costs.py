"""Training-only per-event work/cost validation; no time-series replay model."""
import argparse,collections,csv,json,math,pathlib,statistics,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.analysis.work_quantity_model import nnls
from perflow.analysis.work_templates import phase_keys


def correlation(a,b):
    if len(a)<2 or len(a)!=len(b):return None
    x=statistics.fmean(a);y=statistics.fmean(b)
    denominator=math.sqrt(sum((v-x)**2 for v in a)*sum((v-y)**2 for v in b))
    return sum((u-x)*(v-y) for u,v in zip(a,b))/denominator if denominator else None


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--model',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args();model=json.loads(pathlib.Path(args.model).read_text());p=model['template_processes']
    directories=sorted({str(pathlib.Path(r['path']).parent) for r in model['training_inputs'] if pathlib.Path(r['path']).name=='summary.json'})
    records=collections.defaultdict(list)
    for directory in map(pathlib.Path,directories):
        if json.loads((directory/'summary.json').read_text())['ranks']!=p:continue
        keys=phase_keys(directory,0)
        with (directory/'samples/perflow_comm_rank_0.work.events.csv').open() as file:
            for event in csv.DictReader(file):
                phase='COMPUTE_TAIL' if event['function']=='COMPUTE_TAIL' else keys[int(event['context'])]
                if not model['phases'][phase].get('origin_role_validation',{}).get('selected'):continue
                instructions=int(event['compute_instructions']);seconds=float(event['compute_s']);misses=int(event['compute_cache_misses'])
                if instructions<1e6 or seconds<1e-6:continue
                records[phase].append(dict(run=str(directory),instructions=instructions,cache_misses=misses,seconds=seconds))
    reports=[]
    for phase,rows in records.items():
        byrun=collections.defaultdict(list)
        for row in rows:byrun[row['run']].append(row)
        scalar_errors=[];vector_errors=[];folds=[]
        for source,test in byrun.items():
            train=[row for row in rows if row['run']!=source]
            scalar=sum(r['seconds'] for r in train)/sum(r['instructions'] for r in train)*1e9
            vector=nnls([[r['instructions']/1e9,r['cache_misses']/1e8] for r in train],[r['seconds'] for r in train])
            baseline=[scalar*r['instructions']/1e9 for r in test]
            estimated=[vector[0]*r['instructions']/1e9+vector[1]*r['cache_misses']/1e8 for r in test]
            old=[a/r['seconds']-1 for a,r in zip(baseline,test)];new=[a/r['seconds']-1 for a,r in zip(estimated,test)]
            scalar_errors.extend(old);vector_errors.extend(new)
            folds.append(dict(source_run=source,scalar_unit_cost=scalar,vector_unit_costs=vector,
                scalar_aggregate_error_pct=100*(sum(baseline)/sum(r['seconds'] for r in test)-1),
                vector_aggregate_error_pct=100*(sum(estimated)/sum(r['seconds'] for r in test)-1)))
        sequences=[[r['seconds']/r['instructions']*1e9 for r in byrun[source]] for source in sorted(byrun)]
        aligned=[correlation(a,b) for a,b in zip(sequences,sequences[1:]) if len(a)==len(b)]
        report=dict(phase=phase,source_processes=p,events=len(rows),
            scalar_repeat_block_event_rmse_pct=100*math.sqrt(statistics.fmean(e*e for e in scalar_errors)),
            vector_repeat_block_event_rmse_pct=100*math.sqrt(statistics.fmean(e*e for e in vector_errors)),
            aligned_event_unit_cost_correlations=aligned,
            lag1_unit_cost_correlations=[correlation(s[:-1],s[1:]) for s in sequences],folds=folds)
        reports.append(report);print(json.dumps(report),flush=True)
    pathlib.Path(args.output).write_text(json.dumps(dict(training_only=True,is_prediction=False,
        meaning='Unit costs on held-out count measurements, not held-out application work inference',phases=reports),indent=2)+'\n')


if __name__=='__main__':main()
