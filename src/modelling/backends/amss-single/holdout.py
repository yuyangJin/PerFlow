"""Collect a new AMSS target only after its prediction has been frozen."""
import argparse
import datetime
import json
import pathlib
from collect import run, read_run
from predict import digest, save


def main():
    p=argparse.ArgumentParser()
    for name in ('root','build-job','train-job','model-job','output'):p.add_argument('--'+name,required=True)
    a=p.parse_args();root=pathlib.Path(a.root);out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=True)
    model=root/'amss-results'/a.model_job;training=root/'amss-results'/a.train_job
    frozen=json.loads((model/'freeze.json').read_text())
    assert digest(model/'model.json')==frozen['model_sha256']
    assert digest(model/'prediction.json')==frozen['prediction_sha256']
    parameters=json.loads((model/'model.json').read_text())
    for item in parameters['training_inputs']:assert digest(item['path'])==item['sha256']
    save(out/'prospective-record.json',dict(started_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        model=str(model),freeze=frozen,model_job=a.model_job,training_job=a.train_job,build_job=a.build_job))
    binary=root/'amss-results'/a.build_job/'bin/ABE';steps=frozen['target_steps']
    baseline=run(binary,out/'baseline',8,steps)
    reference=run(binary,out/'reference',8,steps,training/'bin/reference.so')
    trace=run(binary,out/'trace',8,steps,training/'bin/trace.so')
    adaptive=run(binary,out/'adaptive',8,steps,root/'build/final-delivery-v1/lib/libperflow_mpi_adaptive_sampler.so',dict(
        PERFLOW_SAMPLING_FREQ=1000,PERFLOW_TIMER_ADAPTIVE=1,PERFLOW_TIMER_JITTER=.1,PERFLOW_TIMER_WINDOW=64,
        PERFLOW_TIMER_STABLE_N=1,PERFLOW_TIMER_STABLE_DIST=.35,PERFLOW_TIMER_CHANGE_DIST=.65,
        PERFLOW_TIMER_MIN_FREQ=125,PERFLOW_TIMER_NOVEL_N=4,PERFLOW_TIMER_OVERHEAD_BUDGET=2,
        PERFLOW_TIMER_SEED=17,PERFLOW_TIMER_LOG=1))
    read_run(out/'reference');read_run(out/'trace',True)
    save(out/'measurement-overhead.json',{name:100*(data['application_s']/baseline['application_s']-1)
        for name,data in dict(reference=reference,trace=trace,adaptive=adaptive).items()})
    # Fixed global 32^3 mesh. P8 already exists in the training collection.
    for processes in (1,2,4):
        run(binary,out/f'scale_P{processes}_baseline',processes,12)
        run(binary,out/f'scale_P{processes}',processes,12,training/'bin/reference.so')
        read_run(out/f'scale_P{processes}')
    assert digest(model/'model.json')==frozen['model_sha256']
    assert digest(model/'prediction.json')==frozen['prediction_sha256']
    print('AMSS_HOLDOUT_AND_STRONG_SCALING_COMPLETE',flush=True)


if __name__=='__main__':main()
