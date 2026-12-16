"""Run the native work and MPI dependency model on 100-round training traces."""
from pathlib import Path
import json
from demo_common import ROOT,activate_backend
from predict_rounds import digest,read

def expand(events,costs):
    marks=[i+1 for i,e in enumerate(events) if e['function']=='MPI_Allreduce']
    if len(marks)!=99:raise ValueError('Expected 99 time-increment reductions in 100 iterations')
    output=[];times=[];pending={};sequence=0
    windows=[(0,marks[0])]
    windows.extend((marks[i%98],marks[i%98+1]) for i in range(148))
    windows.append((marks[-1],len(events)))
    for start,end in windows:
        for i in range(start,end):
            e=dict(events[i],event=len(output)+1)
            if e['request_id']:
                original=e['request_id']
                if original in pending:raise ValueError('Duplicate active request')
                sequence+=1;pending[original]=sequence;e['request_id']=sequence
            e['completed_requests']=[pending.pop(old) for old in e['completed_requests']]
            output.append(e);times.append(costs[i])
        if pending:raise ValueError('Unresolved request at iteration boundary')
    return output,times

def run(root,out,sparse=None,compact=None):
    activate_backend('lulesh-single')
    from accelerator.native_acceleration import accelerate_native
    from accelerator.prediction_acceleration import pause_cyclic_gc
    from perflow.analysis import work_model
    from lulesh_occupancy import factor,sparse_anchors
    training=root/'training'
    entries=read(training/'manifest.json')
    dirs=[]
    for p in (27,64,125):
        entry,=[e for e in entries if e['summary'][0]['app']=='lulesh' and e['summary'][0]['processes']==p]
        path=(training/entry['directory']).resolve()
        if training.resolve() not in path.parents or digest(path/'summary.json')!=entry['sha256']:
            raise ValueError('Training input mismatch')
        dirs.append(str(path/'rep1/trace/native-work'))
    out.mkdir(parents=True,exist_ok=False)
    with pause_cyclic_gc(),accelerate_native({},dirs,3):
        model,templates=work_model.train(dirs,32)
        work_model.calibrate_variability(model,templates)
        # MPI uses the same compact core mapping for these single-node runs.
        model['placements']['8']=model['placements']['27'][:8]
        calibration_inputs=[]
        if sparse:
            pairs=[(Path(compact or dirs[0]),Path(sparse))]
        else:
            archive=ROOT/'results/modelling/rounds-100-150/training/lulesh/p27'
            # Paired compact/spread runs collected on kp107, all at 27 ranks, 100 steps.
            jobs=[(8558,8594),(8567,8595),(8576,8596)]
            job=Path(dirs[0]).parents[2].name
            matching=[pair for pair in jobs if str(pair[0])==job]
            pairs=[tuple(archive/str(j)/'rep1/trace/native-work' for j in pair) for pair in matching or jobs]
        profiles=[]
        for dense,spread in pairs:
            profiles.append(sparse_anchors(dense,spread))
            calibration_inputs+=work_model.training_manifest([str(dense),str(spread)])
        occupancy=profiles[0]
        if len(profiles)>1:
            from statistics import median
            for phase,anchor in occupancy.items():
                records=[profile[phase] for profile in profiles if phase in profile]
                anchor['ratio']=median(row['ratio'] for row in records)
                for role in anchor['role_ratio']:
                    anchor['role_ratio'][role]=median(row['role_ratio'][role] for row in records if role in row['role_ratio'])

        (out/'occupancy.json').write_text(json.dumps(occupancy,indent=2))
        res=work_model.predict(model,templates,8,expand_rounds=expand,
            phase_cost_factor=lambda phase,load,rank:factor(occupancy.get(phase),load,rank))
    pred=out/'prediction.json'
    metrics=dict(program_s=res['program_s'],compute_s=res['mean_compute_s'],communication_s=res['mean_communication_s'],
        processes=8,steps=150,messages=res['messages'],send_bytes=res['send_bytes'],graph_nodes=res['graph_nodes'])
    pred.write_text(json.dumps({'lulesh':metrics},indent=2))
    (out/'freeze.json').write_text(json.dumps(dict(prediction_sha256=digest(pred),training=model['training_inputs']+calibration_inputs,
        occupancy_sha256=digest(out/'occupancy.json'),training_processes=model['training_processes'],source_sha256=digest(Path(__file__))),indent=2))
