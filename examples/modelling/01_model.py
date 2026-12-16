"""Stage 1: verified raw training archive -> model -> prediction -> freeze."""
import argparse
from contextlib import ExitStack
import gzip
import json
import os
from pathlib import Path
import pickle
import statistics as st
import sys
import time
from demo_common import HERE,ROOT,CASES,read,save,sha,utc,prepare_inputs,activate_backend,source_certificate,submit,output_directory,hosts_file
from accelerator.prediction_acceleration import pause_cyclic_gc,predict_amss,predict_lulesh


def main():
    started=time.monotonic()
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--case',choices=CASES,required=True)
    parser.add_argument('--training',type=Path);parser.add_argument('--target-steps',type=int);parser.add_argument('--target-processes',type=int)
    parser.add_argument('--workers',type=int,default=8);parser.add_argument('--nodelist');parser.add_argument('--detach',action='store_true')
    parser.add_argument('--legacy-native',action='store_true',help='Use the unchanged original LULESH single-node implementation')
    parser.add_argument('--legacy-multi',action='store_true',help='Use original multi-node loading, compression and prediction scheduling')
    parser.add_argument('--amss-predictor',choices=('mpi','offline'),default='mpi',help='AMSS multi-node prediction method')
    parser.add_argument('--draws','--amss-draws',dest='draws',type=int,help='Complete prediction rounds: default 1; legacy multi-node default 3')
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS);args=parser.parse_args()
    if args.workers<1:parser.error('workers must be positive')
    if args.draws is None:args.draws=3 if args.legacy_multi else 1
    if args.draws<1:parser.error('draws must be positive')
    if args.case=='lulesh-single' and args.draws!=1:parser.error('Native single-node LULESH predicts one fixed trajectory')
    if args.case!='amss-multi' and args.amss_predictor!='mpi':parser.error('AMSS predictor option requires --case amss-multi')
    if args.legacy_multi and (args.amss_predictor!='mpi' or args.draws!=3):parser.error('Legacy multi-node path uses three MPI rounds')
    if not args.worker:return submit('model',args,args.case)
    if hasattr(os,'sched_getaffinity'):
        allowed=sorted(os.sched_getaffinity(0));os.sched_setaffinity(0,allowed[:args.workers])
    output=output_directory('model',args.case)
    prepared=ROOT/'training-archives'/(args.case+'.prepared')
    use_prepared=(args.case=='lulesh-single' and not args.legacy_native) or (args.case.endswith('-multi') and not args.legacy_multi)
    archive=args.training or (prepared if use_prepared and prepared.is_dir()
                             else ROOT/'training-archives'/(args.case+'.tar.gz'))
    manifest,archive_sha=prepare_inputs(archive,output/'inputs')
    if manifest['case']!=args.case:raise ValueError('Training archive case mismatch')
    configuration=dict(manifest['configuration'])
    configuration.update(draws=args.draws,prediction_method=args.amss_predictor if args.case=='amss-multi' else 'offline')
    if args.target_steps:
        if args.case=='lulesh-single' and args.target_steps!=300:raise ValueError('Single-node LULESH model only supports 300 iterations')
        if args.target_steps<2:raise ValueError('At least two target iterations required')
        configuration['target_steps']=args.target_steps
    if args.case=='lulesh-single' and args.target_processes is None:
        args.target_processes=8
    if args.target_processes:
        if args.case!='lulesh-single' and args.target_processes!=configuration['processes']:raise ValueError('This model does not extrapolate rank count')
        if round(args.target_processes**(1/3))**3!=args.target_processes:raise ValueError('LULESH process count must be cubic')
        configuration['processes']=args.target_processes
    if args.case=='lulesh-single':
        configuration['training_processes']=[p for p in configuration['training_processes'] if p!=configuration['processes']]
    activate_backend(args.case);inputs=output/'inputs';collection=inputs/'collection'
    stats={}
    if 'prepared_raw_training' in manifest:stats['prepared_raw_training']=manifest['prepared_raw_training']
    import shutil
    sources=source_certificate()
    for item in sources:
        destination=output/'source-snapshot'/item['path'];destination.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(ROOT/item['path'],destination);item['snapshot']=str(destination.relative_to(output))
    phases=dict(archive_and_input_validation_s=time.monotonic()-started)
    build_start=time.monotonic()
    with pause_cyclic_gc(), ExitStack() as acceleration:
        if args.case=='lulesh-single' and not args.legacy_native:
            from accelerator.native_acceleration import accelerate_native
            directories=[str(collection/f'P{p}'/f'rep{rep}') for p in configuration['training_processes'] for rep in (1,2,3)]
            acceleration.enter_context(accelerate_native(stats,directories,args.workers))
        if args.case=='amss-single':
            import communication_model as backend
            model=backend.build(collection,inputs/'platform/communication-calibration.json')
            model['ensemble']=dict(model['ensemble'],draws=args.draws)
            save(output/'model.json',model);model_file=output/'model.json'
        elif args.case=='lulesh-single':
            from perflow.analysis import work_model as backend
            from perflow.analysis.platform_costs import attach_calibration
            from perflow.analysis.mpi_progress import calibrate_progress,attach_progress
            directories=[str(collection/f'P{p}'/f'rep{rep}') for p in configuration['training_processes'] for rep in (1,2,3)]
            model,templates=backend.train(directories,32);backend.calibrate_variability(model,templates)
            model=attach_calibration(model,str(inputs/'platform/placements'),str(inputs/'platform/platform-links.json'))
            model=attach_progress(model,calibrate_progress(str(inputs/'platform/exchange-progress.json')))
            backend.freeze_model(model,templates,output/'model.json');model_file=output/'model.json'
        else:
            import time_model as backend
            if not args.legacy_multi:
                from accelerator.multi_acceleration import accelerate_multi
                acceleration.enter_context(accelerate_multi(backend,stats,args.workers))
                if args.case=='lulesh-multi' or args.amss_predictor=='offline':
                    from accelerator.compiled_schedule_native import compiled_numeric
                    acceleration.enter_context(compiled_numeric(stats))
            backend.CASES[configuration['application']].update(train=configuration['training_steps'],target=configuration['target_steps'])
            incast=inputs/'platform/incast-calibration.json'
            if incast.exists():os.environ['TIME_INCAST_FILE']=str(incast)
            model=backend.train(collection,configuration['application'])
            model_file=output/'model.pkl.gz'
            saving=time.monotonic()
            with gzip.open(model_file,'wb',compresslevel=9 if args.legacy_multi else 0) as stream:pickle.dump(model,stream,protocol=4)
            stats['model_save_s']=time.monotonic()-saving
            stats['model_gzip_level']=9 if args.legacy_multi else 0
        phases['model_build_and_save_s']=time.monotonic()-build_start
        phases['model_ready_s']=time.monotonic()-started
        print('MODEL_READY',json.dumps(phases),flush=True)
        prediction_start=time.monotonic()
        if args.case=='amss-single':
            prediction=predict_amss(backend,model,configuration['target_steps'],workers=min(args.workers,args.draws),stats=stats)
            metrics=dict(compute=st.fmean(prediction['compute_s']),mpi=st.fmean(prediction['communication_s']),program=prediction['region_s'])
            ranks=dict(compute=prediction['compute_s'],mpi=prediction['communication_s'],ends=prediction['rank_end_s'])
        elif args.case=='lulesh-single':
            prediction=backend.predict(model,templates,configuration['processes'])
            stats.update(draws=1,workers=1)
            metrics=dict(compute=prediction['mean_compute_s'],mpi=prediction['mean_communication_s'],program=prediction['program_s'])
            ranks=dict(compute=prediction['rank_compute_s'],mpi=prediction['rank_communication_s'],ends=prediction['rank_end_s'])
        elif args.case=='lulesh-multi':
            prediction=predict_lulesh(backend,model,configuration['target_steps'],draws=args.draws,workers=min(args.draws,args.workers),stats=stats)
            metrics=prediction['metrics'];ranks={key:[st.fmean(draw['rank_'+field][rank] for draw in prediction['draws']) for rank in range(configuration['processes'])] for key,field in [('compute','compute'),('mpi','mpi'),('ends','ends')]}
        elif args.amss_predictor=='offline':
            prediction=predict_lulesh(backend,model,configuration['target_steps'],draws=args.draws,workers=min(args.draws,args.workers),stats=stats)
            prediction.update(transport=model['transport'],method='Offline instruction-work and calibrated MPI dependency graph; no online MPI timing')
            metrics=prediction['metrics']
            ranks={key:[st.fmean(draw['rank_'+field][rank] for draw in prediction['draws']) for rank in range(configuration['processes'])] for key,field in [('compute','compute'),('mpi','mpi'),('ends','ends')]}
        else:
            import shutil
            import time_replay
            replay=output/'mpi-emulation';replay.mkdir();shutil.copytree(HERE/'backends/amss-multi',replay/'scripts')
            shutil.copy2(inputs/'assets/time-replay',replay/'time-replay')
            hosts_file(replay,configuration['processes'],4)
            original=sys.argv;sys.argv=['time_replay.py','--root',str(inputs),'--source-model',str(model_file),'--output',str(replay)]
            try:
                if args.legacy_multi:time_replay.main()
                else:
                    from accelerator.amss_replay_acceleration import predict_online
                    predict_online(time_replay,model_file,replay,args.workers,stats,draws=args.draws)
            finally:sys.argv=original
            prediction=read(replay/'model/amss-prediction.json');metrics=prediction['metrics']
            configuration['endpoint_warmup']=prediction.get('endpoint_warmup',False)
            ranks={key:[st.fmean(draw['rank_'+field][rank] for draw in prediction['draws']) for rank in range(configuration['processes'])] for key,field in [('compute','compute'),('mpi','mpi'),('ends','ends')]}
        save(output/'prediction.json',prediction)
        phases['prediction_and_save_s']=time.monotonic()-prediction_start
        phases['first_prediction_ready_s']=time.monotonic()-started
    save(output/'prediction-summary.json',dict(metrics=metrics,ranks=ranks,configuration=configuration,stats=stats))
    save(output/'timing.json',dict(phases=phases,model_under_60s=phases['model_ready_s']<60,
        model_and_first_prediction_under_60s=phases['first_prediction_ready_s']<60,
        timing_scope='Process entry through archive verification/extraction/raw-input checking, model building and saving; prediction separately timed'))
    print('TIMING',json.dumps(phases),flush=True)
    artifacts=[model_file,output/'prediction.json',output/'prediction-summary.json',output/'timing.json']
    artifacts+=list(output.glob('*.templates*'))
    save(output/'freeze.json',dict(schema=1,case=args.case,configuration=configuration,created_utc=utc(),target_data_read=False,
        archive=dict(path=str(Path(archive).resolve()),sha256=archive_sha),model_file=model_file.name,
        artifacts=[dict(path=str(path.relative_to(output)),sha256=sha(path)) for path in artifacts],
        input_manifest_sha256=sha(inputs/'manifest.json'),algorithm_sources=sources))
    print('PREDICTION_FROZEN',json.dumps(metrics),flush=True)
    print('MODEL_DIRECTORY='+str(output)+'\nNEXT: python3 examples/modelling/02_validate.py --model '+str(output),flush=True)


if __name__=='__main__':main()
