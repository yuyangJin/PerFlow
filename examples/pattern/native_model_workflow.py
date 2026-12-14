"""Train and freeze a prospective prediction without reading held-out workload data."""
import argparse,datetime,json,pathlib,re,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/'python'))
from perflow.dataflow import WorkflowBuilder,GraphExecutor
from perflow.analysis.work_model import train,calibrate_variability,freeze_model,sha256_file
from perflow.analysis.platform_costs import attach_calibration


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--collection',required=True);parser.add_argument('--placements',required=True)
    parser.add_argument('--links',required=True);parser.add_argument('--output',required=True)
    parser.add_argument('--progress-calibration')
    args=parser.parse_args();collection=pathlib.Path(args.collection);out=pathlib.Path(args.output);out.mkdir(parents=True,exist_ok=True)
    protocol_path=pathlib.Path(__file__).with_name('work_model_protocol.json')
    protocol=json.loads(protocol_path.read_text());(out/'model-protocol.json').write_text(json.dumps(protocol,indent=2)+'\n')
    directories=[str(collection/('P%d'%p)/('rep%d'%rep)) for p in protocol['training_processes'] for rep in range(1,4)]
    for directory in map(pathlib.Path,directories):
        summary=json.loads((directory/'summary.json').read_text())
        assert abs(summary['overhead_pct'])<=protocol['maximum_absolute_paired_overhead_pct']
        assert json.loads((directory/'context-equivalence.json').read_text())['passed']
    source_links=pathlib.Path(args.links);calibration=json.loads((source_links/'link-calibration.json').read_text());hosts=set()
    provenance=[]
    for label in ('same_numa','same_socket','cross_socket'):
        path=source_links/(label+'.bindings.log')
        hosts.update(re.findall(r'\[([^:\]]+):\d+\]',path.read_text()))
        provenance.append(dict(path=str(path.resolve()),sha256=sha256_file(path)))
    assert len(hosts)==1,hosts
    calibration['host']=next(iter(hosts));calibration['placement_provenance']=provenance
    calibration['raw_measurements_sha256']=sha256_file(source_links/'link-calibration.json')
    links=out/'platform-links.json';links.write_text(json.dumps(calibration,indent=2)+'\n')
    platform=dict(placements=args.placements,links=str(links))
    flow=(WorkflowBuilder('ProspectiveNativeRegionModel')
        .load_work_runs(directories,name='training',allow_repetitions=True))
    if args.progress_calibration:flow.calibrate_mpi_progress(args.progress_calibration)
    flow=(flow.model_components(str(out/'model.json'),source='training',platform=platform,
            progress_source='progress_calibration' if args.progress_calibration else None)
        .predict_components(125)
        .report_analysis(dict(prediction=('prediction','prediction')),str(out/'prediction-report.json')))
    executor=GraphExecutor().set_progress_callback(lambda done,total,name:print('TRAIN_WORKFLOW',done,total,name,flush=True))
    results=flow.execute(executor=executor)
    prediction=results[flow.get_node('prediction').node_id]['prediction']
    prediction_path=out/'prediction-P125.json';prediction_path.write_text(json.dumps(prediction,indent=2,allow_nan=False)+'\n')
    (out/'prediction-P125.json.sha256').write_text(sha256_file(prediction_path)+'\n')
    freeze=dict(prediction_frozen_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        model_sha256=sha256_file(out/'model.json'),prediction_sha256=sha256_file(prediction_path),
        protocol_sha256=sha256_file(out/'model-protocol.json'),
        target_application_data_read=False,training_directories=directories)
    (out/'freeze-record.json').write_text(json.dumps(freeze,indent=2)+'\n')
    print('PREDICTION_FROZEN',json.dumps({k:prediction[k] for k in ('mean_compute_s','mean_communication_s','program_s','communication_topology')}),flush=True)
    # Independent invocation of the same public backend, without executor or
    # graph state. Compare parameters and actual template bytes, not a mock.
    direct,templates=train(directories,32);calibrate_variability(direct,templates)
    direct=attach_calibration(direct,args.placements,str(links))
    if args.progress_calibration:
        from perflow.analysis.mpi_progress import calibrate_progress,attach_progress
        direct=attach_progress(direct,calibrate_progress(args.progress_calibration))
    bundle=freeze_model(direct,templates,out/'direct-model.json')
    expected=results[flow.get_node('component_model').node_id]['model']['parameters']
    comparable=lambda model:{k:v for k,v in model.items() if k!='template_file'}
    assert comparable(bundle['parameters'])==comparable(expected),'High-level training differs from direct backend'
    (out/'training-equivalence.json').write_text(json.dumps(dict(passed=True,template_sha256=expected['template_sha256'],
        training_repetitions=expected['variability_training_repetitions'],model_sha256=freeze['model_sha256']),indent=2)+'\n')
    print('NATIVE_MODEL_TRAINING_EQUIVALENT',flush=True)


if __name__=='__main__':main()
