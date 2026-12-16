"""Single-node modelling demonstration: build, freeze, then verify."""
import argparse
import os
import subprocess
import sys
import time
from demo_common import HERE,ROOT,submit,read,save

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app',choices=('lulesh','amss','mg'),default='lulesh')
    parser.add_argument('--config',choices=('single',),default='single')
    parser.add_argument('--detach',action='store_true')
    parser.add_argument('--nodelist')
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args()
    if not args.worker:return submit('rounds',args,args.app)
    job=os.environ['SLURM_JOB_ID']
    root=ROOT/'results/modelling/rounds-100-150'
    out=root/f'{args.app}-model-{job}'
    ranks=[27,64,125] if args.app=='lulesh' else [1,2,4]
    print(f'CONFIG app={args.app} config={args.config} training_processes={ranks} training_steps=100 target_processes=8 target_steps=150',flush=True)
    archive=ROOT/'training-archives/selected-single-v1'
    selection=read(archive/'selection.json')
    print(f"TRAINING_BATCH={selection['batches'][args.app]}",flush=True)
    begin=time.monotonic()
    if args.app=='lulesh':
        from lulesh_work_rounds import run
        run(archive,out,sparse=archive/'calibration/sparse')
    else:
        platform=archive/'collection/mpi-costs.json'
        training=archive/'training'
        command=[sys.executable,str(HERE/'predict_work_rounds.py'),'--app',args.app,
            '--training',str(training),'--platform',str(platform),'--out',str(out)]
        if args.app=='mg':
            jobs=selection['training_jobs']['mg']
            buffers=archive/'calibration/buffers'
            command+=['--mg-work',*[str(archive/'work-training/mg'/f'p{p}'/str(jobs[str(p)])) for p in ranks],
                      '--mg-buffer-manifest',str(buffers/'manifest.json'),'--mg-binary',str(buffers/'mg.C.x')]
        subprocess.run(command,check=True)
    elapsed=time.monotonic()-begin
    save(out/'timing.json',dict(model_and_prediction_s=elapsed))
    prediction=read(out/'prediction.json')[args.app]
    print(f'MODEL_AND_PREDICTION_S={elapsed:.3f}',flush=True)
    print('PREDICTION_FROZEN '+' '.join(f'{k}={prediction[k]:.6f}' for k in ('program_s','compute_s','communication_s')),flush=True)
    from verify_work_rounds import validate
    result=validate(out,root/'holdout')[args.app]
    for key,row in result.items():
        print(f"VERIFY {key} predicted={row['predicted']:.6f} measured={row['measured']:.6f} error={row['error_pct']:.2f}%")
    print('PROGRAM_ERROR_LT_10_PERCENT='+str(result['program_s']['error_pct']<10))
    print('RESULT_DIRECTORY='+str(out))

if __name__=='__main__':
    main()
