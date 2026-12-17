"""Training and previous-holdout diagnostics, never a prospective validation."""
import argparse
import collections
import copy
import pathlib
import statistics as st
from collect import read_run
from predict import evaluate,save,instantiate
from reports import frozen

def main():
    p=argparse.ArgumentParser()
    for key in ('root','output'):p.add_argument('--'+key,required=True)
    a=p.parse_args();root=pathlib.Path(a.root);out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=True)
    model,_,_=frozen(root/'amss-results/7483');training=root/'amss-results/7482'
    rates=collections.defaultdict(lambda:collections.defaultdict(lambda:[0.,0]))
    for steps in (12,24):
        for r in read_run(training/f'trace_{steps}',True)['ranks']:
            for e in r['events']:
                d=rates[str(e['site'])][r['rank']];d[0]+=e['compute_s'];d[1]+=e['instructions']
    rank_rates={site:{str(rank):v[0]/v[1] for rank,v in groups.items() if v[1]>0} for site,groups in rates.items()}
    report={}
    for steps,directory in [(12,training/'trace_12'),(24,training/'trace_24'),(36,root/'amss-results/7484/trace')]:
        run=read_run(directory,True);events=[r['events'] for r in run['ranks']]
        variants={}
        for kind in ('v1_work','observed_work','rank_site_cost'):
            ev=copy.deepcopy(events)
            if kind=='rank_site_cost':
                for rank,row in enumerate(ev):
                    for e in row:e['compute_s']=e['instructions']*rank_rates[str(e['site'])][str(rank)]
            result=evaluate(model,ev,observed_work=kind!='v1_work',diagnostics=True)
            variants[kind]=dict(mpi_mean_s=st.fmean(result['communication_s']),region_s=result['region_s'],
                by_function_mean_s={k:st.fmean(v) for k,v in result['by_function_s'].items()})
        measured=collections.defaultdict(list)
        for r in run['ranks']:
            for f in r['functions']:measured[f['function']].append(f['wall_s'])
        report[str(steps)]=dict(variants=variants,measured_mpi_s=st.fmean(r['mpi_s'] for r in run['ranks']),
            measured_function_s={k:sum(v)/8 for k,v in measured.items()},
            compute_s=[r['compute_s'] for r in run['ranks']])
    save(out/'communication-diagnosis.json',dict(diagnostic_only=True,runs=report,rank_site_rates=rank_rates))
    print({key:value for key,value in report.items()},flush=True)

if __name__=='__main__':main()
