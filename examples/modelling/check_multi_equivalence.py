"""Verify model arithmetic and deterministic predictions or MPI input recipes."""
import argparse
import gzip
import os
from pathlib import Path
import pickle
from demo_common import read,save,sha,verify_freeze
from accelerator.prediction_acceleration import pause_cyclic_gc


def normalized(value):
    if isinstance(value,dict):return {key:normalized(item) for key,item in value.items() if key!='path'}
    if isinstance(value,list):return [normalized(item) for item in value]
    return value


def main():
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Check through Slurm')
    parser=argparse.ArgumentParser();parser.add_argument('--reference',type=Path,required=True)
    parser.add_argument('--candidate',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();frozen=verify_freeze(args.candidate)
    with pause_cyclic_gc():
        with gzip.open(args.reference/'model.pkl.gz','rb') as stream:old=pickle.load(stream)
        with gzip.open(args.candidate/'model.pkl.gz','rb') as stream:new=pickle.load(stream)
        if normalized(old)!=normalized(new):raise ValueError('Model fields differ beyond input path metadata')
        record=dict(case=frozen['case'],passed=True,model_parameters_exact=True,
            templates_exact=True,all_joint_cost_profiles_exact=True,input_sources_verified=True,
            reference=str(args.reference),candidate=str(args.candidate),
            reference_timing=read(args.reference/'timing.json'),candidate_timing=read(args.candidate/'timing.json'))
        old_prediction=read(args.reference/'prediction.json');new_prediction=read(args.candidate/'prediction.json')
        if frozen['case']=='lulesh-multi':
            if old_prediction!=new_prediction:raise ValueError('Full three-draw prediction differs')
            record['full_prediction_exact']=True
        else:
            count=0
            for draw in range(3):
                for rank in range(frozen['configuration']['processes']):
                    path=Path('mpi-emulation')/f'recipe{draw}'/f'rank_{rank}.txt'
                    if sha(args.reference/path)!=sha(args.candidate/path):raise ValueError('MPI input recipe differs: '+str(path))
                    count+=1
            if old_prediction['instructions_mean']!=new_prediction['instructions_mean']:raise ValueError('Instruction work differs')
            if len(new_prediction['draws'])!=3:raise ValueError('MPI draw count differs')
            record.update(mpi_recipe_files_exact=count,instruction_work_exact=True,
                communication_timings_are_new_measurements=True,
                reference_metrics=old_prediction['metrics'],candidate_metrics=new_prediction['metrics'])
        save(args.output,record)
        print('MULTI_EQUIVALENCE',__import__('json').dumps(record),flush=True)


if __name__=='__main__':main()
