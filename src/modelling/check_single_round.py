"""Verify real single-round artifacts and enabled acceleration for each case."""
import argparse
import os
from pathlib import Path
from demo_common import read,save,verify_freeze,activate_backend
from accelerator.prediction_acceleration import pause_cyclic_gc


def main():
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Check through Slurm')
    parser=argparse.ArgumentParser();parser.add_argument('--model',type=Path,action='append',required=True)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args();records=[]
    for directory in args.model:
        frozen=verify_freeze(directory);case=frozen['case'];config=frozen['configuration']
        prediction=read(directory/'prediction.json');summary=read(directory/'prediction-summary.json');stats=summary['stats']
        if config['draws']!=1:raise ValueError('Frozen round count is not one')
        if case=='amss-single':
            model=read(directory/'model.json')
            if model['ensemble']['draws']!=1 or prediction['ensemble']['draws']!=1 or stats['draws']!=1:raise ValueError('AMSS ensemble is not single-round')
            activate_backend(case)
            import communication_model
            with pause_cyclic_gc():expected=communication_model.predict_v2(model,config['target_steps'])
            if prediction!=expected:raise ValueError('Single-round AMSS differs from original predictor')
            if not stats['original_aggregation']:raise ValueError('AMSS acceleration disabled')
        elif case=='lulesh-single':
            if stats['draws']!=1 or not stats.get('native_acceleration') or stats.get('native_schedule_solve_s',0)<=0:raise ValueError('Native single-round acceleration missing')
        else:
            if len(prediction['draws'])!=1 or not stats['multi_training']['rank_parallel'] or stats['model_gzip_level']!=0:raise ValueError('Multi-node single-round acceleration missing')
            if case=='lulesh-multi':
                if stats['draws']!=1 or stats['compiled_phases_per_draw']!=[3]:raise ValueError('LULESH compiled scheduling is not single-round')
            elif stats['amss_online']['mpi_invocations']!=1 or len(stats['amss_online']['draws'])!=1:raise ValueError('Actual MPI invocation count is not one')
        records.append(dict(case=case,draws=1,method=config['prediction_method'],acceleration_enabled=True,
            freeze_verified=True,model=str(directory),timing=read(directory/'timing.json')))
    save(args.output,dict(passed=True,cases=records))
    print('SINGLE_ROUND_CHECK',__import__('json').dumps(read(args.output)),flush=True)


if __name__=='__main__':main()
