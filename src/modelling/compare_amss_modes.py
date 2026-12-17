"""Compare frozen AMSS prediction modes against the same existing references."""
import argparse
import gzip
import json
import os
from pathlib import Path
import pickle
from demo_common import ROOT,read,save,sha,verify_freeze
from accelerator.prediction_acceleration import pause_cyclic_gc


def normalized(value):
    if isinstance(value,dict):return {key:normalized(item) for key,item in value.items() if key!='path'}
    if isinstance(value,list):return [normalized(item) for item in value]
    return value


def main():
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Compare through Slurm')
    parser=argparse.ArgumentParser();parser.add_argument('--models',type=int,nargs='+',required=True)
    parser.add_argument('--reference-model',type=int,default=8011)
    parser.add_argument('--target-report',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();root=ROOT/'results/modelling/amss-multi'
    reference=root/f'model-{args.reference_model}'
    with pause_cyclic_gc():
        with gzip.open(reference/'model.pkl.gz','rb') as stream:original=pickle.load(stream)
        base_work=read(reference/'prediction.json')['instructions_mean'];records=[]
        # New predictions are already frozen before retrospective reference data is read.
        for job in args.models:
            directory=root/f'model-{job}';frozen=verify_freeze(directory)
            config=frozen['configuration'];method=config.get('prediction_method','mpi');draws=config['draws']
            with gzip.open(directory/'model.pkl.gz','rb') as stream:model=pickle.load(stream)
            if normalized(model)!=normalized(original):raise ValueError('Fitted model differs across modes')
            prediction=read(directory/'prediction.json')
            if len(prediction['draws'])!=draws or prediction['instructions_mean']!=base_work:raise ValueError('Draw count or instruction work differs')
            checked=0
            if method=='mpi':
                for draw in range(draws):
                    for rank in range(config['processes']):
                        path=Path('mpi-emulation')/f'recipe{draw}'/f'rank_{rank}.txt'
                        if sha(directory/path)!=sha(reference/path):raise ValueError('MPI recipe bytes changed')
                        checked+=1
                online=read(directory/'prediction-summary.json')['stats']['amss_online']
                if online['mpi_invocations']!=draws:raise ValueError('Actual MPI invocation count mismatch')
            else:online=None
            records.append(dict(job=job,method=method,draws=draws,model_parameters_exact=True,
                mpi_input_files_exact=checked,metrics=prediction['metrics'],timing=read(directory/'timing.json'),online=online))
        target=read(args.target_report)
        for record in records:
            errors=[]
            for repetition in target['repetitions']:
                observed=repetition['observed']
                error={key:100*(record['metrics'][key]/observed[key]-1) for key in ('compute','mpi','program')}
                errors.append(dict(repetition=repetition['repetition'],error_pct=error,
                    reference_quality_passed=repetition['reference_quality_passed'],
                    reference_overhead_pct=repetition['reference_overhead_pct']))
            record['retrospective_errors']=errors
        save(args.output,dict(diagnostic_only=True,new_target_runs=False,
            reference_model=args.reference_model,target_report=str(args.target_report),variants=records))
        print('AMSS_MODE_COMPARISON',json.dumps(read(args.output)),flush=True)


if __name__=='__main__':main()
