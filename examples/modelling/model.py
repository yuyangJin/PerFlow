"""Single-node modelling demonstration: build, freeze, then verify."""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/modelling"))
from demo_common import HERE,ROOT,submit,read,save

sys.path.insert(0,str(ROOT / "python"))
from acceptance_cli import run as submit_test
def worker(case,outputs,job):
    out=outputs/f'{case}-model-{job}'
    ranks=[27,64,125] if case=='lulesh' else [1,2,4]
    print(f'CONFIG app={case} config=single training_processes={ranks} training_steps=100 target_processes=8 target_steps=150',flush=True)
    archive=ROOT/'training-archives/selected-single-v1'
    selection=read(archive/'selection.json')
    print(f"TRAINING_BATCH={selection['batches'][case]}",flush=True)
    begin=time.monotonic()
    if case=='lulesh':
        from lulesh_work_rounds import run
        run(archive,out,sparse=archive/'calibration/sparse')
    else:
        platform=archive/'collection/mpi-costs.json'
        training=archive/'training'
        command=[sys.executable,str(HERE/'predict_work_rounds.py'),'--app',case,
            '--training',str(training),'--platform',str(platform),'--out',str(out)]
        if case=='mg':
            jobs=selection['training_jobs']['mg']
            buffers=archive/'calibration/buffers'
            command+=['--mg-work',*[str(archive/'work-training/mg'/f'p{p}'/str(jobs[str(p)])) for p in ranks],
                      '--mg-buffer-manifest',str(buffers/'manifest.json'),'--mg-binary',str(buffers/'mg.C.x')]
        subprocess.run(command,check=True)
    elapsed=time.monotonic()-begin
    save(out/'timing.json',dict(model_and_prediction_s=elapsed))
    prediction=read(out/'prediction.json')[case]
    print(f'MODEL_AND_PREDICTION_S={elapsed:.3f}',flush=True)
    print('PREDICTION_FROZEN '+' '.join(f'{k}={prediction[k]:.6f}' for k in ('program_s','compute_s','communication_s')),flush=True)
    print('FROZEN_MODEL='+str(out))
submit_test(worker,['lulesh','amss'],8)
