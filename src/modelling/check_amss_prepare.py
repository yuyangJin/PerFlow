"""Check fresh fitting and parallel MPI recipe preparation before MPI timing."""
import argparse
import gzip
import os
from pathlib import Path
import pickle
import statistics as st
import time
from demo_common import activate_backend,read,save,sha,verify_freeze
from accelerator.prediction_acceleration import pause_cyclic_gc
from accelerator.multi_acceleration import accelerate_multi
from accelerator.amss_replay_acceleration import prepare_recipes


def normalized(value):
    if isinstance(value,dict):return {key:normalized(item) for key,item in value.items() if key!='path'}
    if isinstance(value,list):return [normalized(item) for item in value]
    return value


def main():
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Run through Slurm')
    parser=argparse.ArgumentParser();parser.add_argument('--reference',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    frozen=verify_freeze(args.reference);activate_backend('amss-multi')
    import time_model as backend
    config=frozen['configuration'];backend.CASES['amss'].update(train=config['training_steps'],target=config['target_steps'])
    inputs=args.reference/'inputs'
    if (inputs/'platform/incast-calibration.json').exists():os.environ['TIME_INCAST_FILE']=str(inputs/'platform/incast-calibration.json')
    args.output.mkdir(parents=True,exist_ok=False);stats={}
    with pause_cyclic_gc():
        begin=time.monotonic()
        with accelerate_multi(backend,stats,8):model=backend.train(inputs/'collection','amss')
        stats['training_s']=time.monotonic()-begin
        begin=time.monotonic();quantities,_=prepare_recipes(model,args.output,8)
        stats['recipe_preparation_s']=time.monotonic()-begin
        with gzip.open(args.reference/'model.pkl.gz','rb') as stream:reference=pickle.load(stream)
        if normalized(model)!=normalized(reference):raise ValueError('Parallel training model differs')
        count=0
        for draw in range(3):
            for rank in range(config['processes']):
                relative=Path(f'recipe{draw}')/f'rank_{rank}.txt'
                if sha(args.output/relative)!=sha(args.reference/'mpi-emulation'/relative):raise ValueError('MPI recipe bytes differ: '+str(relative))
                count+=1
        if st.fmean(quantities)!=read(args.reference/'prediction.json')['instructions_mean']:raise ValueError('Instruction work differs')
        save(args.output/'check.json',dict(passed=True,model_parameters_exact=True,all_cost_profiles_exact=True,
            mpi_recipe_files_exact=count,instruction_work_exact=True,stats=stats))
    print('AMSS_PREPARE_CHECK',__import__('json').dumps(read(args.output/'check.json')),flush=True)


if __name__=='__main__':main()
