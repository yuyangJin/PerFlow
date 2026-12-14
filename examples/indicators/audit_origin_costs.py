"""Evaluate source-role costs on frozen application training counters only."""
import argparse,json,pathlib,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.analysis.work_roles import calibrate_origin_cost
from perflow.analysis.work_templates import material_work,descriptors
from perflow.analysis.platform_costs import domain_load
from perflow.analysis.work_model import sha256_file


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--model',required=True);parser.add_argument('--audit',required=True)
    parser.add_argument('--output',required=True);args=parser.parse_args()
    model=json.loads(pathlib.Path(args.model).read_text());audit=json.loads(pathlib.Path(args.audit).read_text());samples={}
    for phase in audit['phases']:
        p=phase['processes']
        if p not in model['training_processes']:raise ValueError('Source-role audit may only read application training scales')
        for original in phase['rows']:
            rank=original['rank']
            samples.setdefault(phase['phase'],[]).append(dict(original,p=p,
                source_run='%d/%s'%(p,original['repetition']),features=descriptors(rank,p,material_work(rank)),
                load=domain_load(model['placements'][str(p)],rank)))
    reports={phase:calibrate_origin_cost(rows,model['phases'][phase]) for phase,rows in samples.items()}
    result=dict(training_only=True,model_sha256=sha256_file(args.model),phases=reports)
    pathlib.Path(args.output).write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    for phase,result in reports.items():print(phase,json.dumps(result),flush=True)


if __name__=='__main__':main()
