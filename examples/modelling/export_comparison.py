"""Export one frozen-model trajectory and fresh measured partitions for viewer."""
import base64
import gzip
import json
import pickle
import random
import re
import shutil
import time
from demo_common import HERE,read,save,sha
from timeline_capture import ScheduleCapture
from accelerator.prediction_acceleration import pause_cyclic_gc,compiled_blocks


def export_comparison(model_directory,output,freeze,summary,measurements):
    started=time.monotonic();configuration=freeze['configuration'];ranks=list(range(min(8,configuration['processes'])))
    capture=ScheduleCapture(ranks)
    with pause_cyclic_gc():
        if freeze['case']=='amss-single':
            import predict as backend
            from perflow.analysis.dependency_model import DependencyGraph
            model=read(model_directory/'model.json');events=backend.instantiate(model,configuration['target_steps'])
            generator=random.Random(model['ensemble']['seed'])
            choices=[generator.randrange(len(model['joint_step_unit_cost_profiles'])) for _ in range(configuration['target_steps']-1)]
            for rank,row in enumerate(events):
                prefix=len(model['templates'][rank]['prefix']);width=len(model['templates'][rank]['step'])
                for step,choice in enumerate(choices):
                    for index,rate in enumerate(model['joint_step_unit_cost_profiles'][choice][rank]):
                        row[prefix+step*width+index]['unit_instruction_cost_s']=rate
            original={name:getattr(DependencyGraph,name) for name in ('evaluate','evaluate_mpi_progress')};latest={}
            def wrap(name):
                def invoke(graph,*args,**kwargs):
                    result=original[name](graph,*args,**kwargs);latest.update(graph=graph,solution=result);return result
                return invoke
            for name in original:setattr(DependencyGraph,name,wrap(name))
            try:
                result=backend.evaluate(model,events,diagnostics=True)
                capture.add(latest['graph'],latest['solution'],events)
            finally:
                for name,function in original.items():setattr(DependencyGraph,name,function)
            expected=result['region_s'];seed=model['ensemble']['seed']
        else:
            import time_model as backend
            with gzip.open(model_directory/'model.pkl.gz','rb') as stream:model=pickle.load(stream)
            with compiled_blocks(backend,capture_callback=capture.add):result=backend.predict(model,configuration['target_steps'],draws=1)
            expected=result['metrics']['program'];seed=20261215
        prediction=capture.finish()
        if abs(prediction['program_s']-expected)>1e-7:raise ValueError('Captured prediction differs from frozen-model trajectory')
        exported=[]
        for measurement in measurements:
            rows=[row for row in measurement['rows'] if row['rank'] in ranks]
            if len(rows)!=len(ranks) or any('events' not in row for row in rows):raise ValueError('Missing full target event records')
            same_clock=len({row['host'] for row in rows})==1 and all('origin_monotonic_s' in row for row in rows)
            origin=min(row['origin_monotonic_s'] for row in rows) if same_clock else 0
            tracks=[]
            for row in rows:
                if [capture.signature(event) for event in row['events']]!=capture.signatures[row['rank']]:raise ValueError('Target event topology differs from model')
                records=[];clock=row['origin_monotonic_s']-origin if same_clock else 0.;phase=0
                for index,event in enumerate(row['events']):
                    end=clock+event['compute_s']
                    records.append([clock,end,capture.label(event,True),index,str(event['site']),phase,event['bytes'],event['peer'],None,None,False]);clock=end
                    if event['function']!='TAIL':
                        end=clock+event['wall_s'];records.append([clock,end,capture.label(event),index,str(event['site']),phase,event['bytes'],event['peer'],None,None,False]);clock=end
                    if event['function']==('Bcast' if configuration['application']=='amss' else 'Allreduce'):phase+=1
                if abs(sum(record[1]-record[0] for record in records)-row['compute_s']-row['mpi_s'])>1e-6:raise ValueError('Measured partition durations do not conserve')
                tracks.append(dict(rank=row['rank'],records=records,observer_s=row['observer_s'],recorded_region_s=row['region_s'],host=row['host'],cpu=row['cpu']))
            baseline=measurement['baseline'];trace=measurement['trace'];reference=measurement['reference']
            overhead=dict(application_pct=100*(trace['application_s']/baseline['application_s']-1),
                launch_pct=100*(trace['launch_wall_s']/baseline['launch_wall_s']-1),
                reference_application_pct=100*(reference['application_s']/baseline['application_s']-1))
            exported.append(dict(repetition=measurement['repetition'],tracks=tracks,baseline=baseline,trace=trace,reference=reference,
                overhead=overhead,origin_offsets_available=same_clock,time_axis='Cumulative recorded partitions, observer excluded; not raw event timestamps'))
    phases=read(model_directory/'timing.json')['phases']
    model_meta=dict(source_job=model_directory.name,path=str(model_directory/freeze['model_file']),
        sha256=sha(model_directory/freeze['model_file']),official_metrics=summary['metrics'],scenario_seed=seed,scenario_draw=0,
        scenario_note='One complete fixed-seed trajectory; official metrics retain the full original ensemble',frozen_target_data_used=False)
    payload=dict(format='perflow-model-timeline-v1',application=configuration['application'].upper(),processes=configuration['processes'],
        displayed_ranks=ranks,steps=configuration['target_steps'],labels=capture.labels,prediction=prediction,measurements=exported,
        model=model_meta,costs=dict(model_timing=[dict(case='amss_single' if configuration['application']=='amss' else 'lulesh_four_nodes',status='completed',phases=phases)]),
        sources=[dict(path=str(model_directory/'freeze.json'),sha256=sha(model_directory/'freeze.json'))],
        limitations=['Measured intervals are cumulative partitions; observer excluded, no raw per-event wall timestamps.',
            'Across-host monotonic clocks are not synchronized; measured ranks are independently zeroed.',
            'Predicted transfer/wait intervals are model results, not measured network activity.',
            'Timeline covers the exported rank subset and one coherent prediction draw.'])
    viewer=output/'viewer';shutil.copytree(HERE/'viewer',viewer)
    raw=gzip.compress(json.dumps(payload,separators=(',',':')).encode(),mtime=0);target=viewer/'timeline.json.gz';target.write_bytes(raw)
    metrics=dict(total_export_s=time.monotonic()-started,sha256=sha(target),scope='Frozen model single-trajectory solve/capture, measured conversion and compression; independent of stage-1 rebuild')
    payload['costs']['export_measurement']=metrics
    # Use the original compressed payload with separately authenticated metrics.
    bundle={configuration['application']:dict(data=base64.b64encode(raw).decode(),sha256=sha(target),metrics=metrics)}
    (viewer/'model-timeline-demo.js').write_text('window.PERFLOW_MODEL_TIMELINE_DEMOS='+json.dumps(bundle,separators=(',',':'))+';\n')
    html=(viewer/'model-timeline.html').read_text(encoding='utf-8')
    option='<option value="'+configuration['application']+'">'+configuration['application'].upper()+' · '+str(configuration['processes'])+' rank / '+str(configuration['target_steps'])+' 步</option>'
    html=re.sub(r'(<select id="mt-case"[^>]*>).*?(</select>)',lambda match:match[1]+option+match[2],html,count=1,flags=re.S)
    html=html.replace('<a href="timeline.html">采样时间线</a>','<a href="../report.html">独立验证报告</a>')
    (viewer/'model-timeline.html').write_text(html,encoding='utf-8')
    save(target.with_suffix('.metrics.json'),metrics)
    print('TIMELINE_EXPORTED',str(viewer/'model-timeline.html'),metrics['total_export_s'],flush=True)
