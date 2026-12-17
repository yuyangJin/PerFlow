"""Export archived 8-rank holdouts and a deterministic replay of each selected model."""
import argparse
import bisect
import csv
import gzip
import json
import math
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from demo_common import HERE, ROOT, activate_backend, read, sha


class Timeline:
    def __init__(self):
        self.labels = []
        self.ids = {}
        self.pred = [[] for _ in range(8)]
        self.actual = [[] for _ in range(8)]

    def add(self, rows, rank, a, b, name, category, context=None):
        if b <= a:
            return
        key = (category, context or name)
        if key not in self.ids:
            self.ids[key] = len(self.labels)
            self.labels.append(dict(key=context or name, name=name, category=category))
        track = rows[rank]
        # The two instruments use different event granularities. Keep selections independent.
        event = len(track) if rows is self.actual else -1-len(track)
        track.append([a,b,self.ids[key],event,0,0,0,-1,None,None,False])

    def solved(self, graph, solution, events=None):
        native = events is not None
        positions = [0]*8
        ends = [0.]*8
        for i,node in enumerate(graph.nodes):
            rank = node['rank']
            if rank is None:
                continue
            kind = node['kind']
            end = solution['finish'][i]
            if kind == 'rank available':
                ends[rank] = end
                continue
            if native and kind != 'compute' and not kind.startswith('MPI_'):
                continue
            if not native and kind not in ('compute','exchange completion','MPI completion','halo complete'):
                continue
            name = {'compute':'计算','MPI completion':'集合通信','exchange completion':'消息交换',
                    'halo complete':'Halo 通信'}.get(kind,kind)
            context = None
            if kind=='compute':
                if native:
                    event=events[rank][positions[rank]]
                    positions[rank]+=1
                    context=event['phase']
                    name='计算 → '+event['function']
                else:
                    context=node['display_context']
                    name='计算 → '+str(context)
                context='compute:'+str(context)
            self.add(self.pred,rank,ends[rank],end,name,'compute' if kind=='compute' else 'mpi',context)
            ends[rank] = end


def replay(app, timeline, archive, out):
    if app == 'lulesh':
        activate_backend('lulesh-single')
        from perflow.analysis import work_model
        from lulesh_work_rounds import run
        original = work_model.build_mpi_graph
        def capture(*args,**kwargs):
            graph,sol = original(*args,**kwargs)
            timeline.solved(graph,sol,args[0])
            return graph,sol
        from accelerator import native_schedule
        fast_builder = native_schedule.builder
        def builder(*args, **kwargs):
            fast = fast_builder(*args, **kwargs)
            def dispatch(events, *args, **kwargs):
                if len(events) == 8:
                    return capture(events,*args,**kwargs)
                return fast(events,*args,**kwargs)
            return dispatch
        with patch.object(native_schedule,'builder',builder):
            run(archive,out,sparse=archive/'calibration/sparse')
    else:
        import predict_work_rounds as backend
        def finish(self):
            sol = self.graph.evaluate()
            timeline.solved(self.graph,sol)
            self.ends = [sol['finish'][n] for n in self.current]
            self.nodes += len(self.graph.nodes)
        argv = ['predict','--app',app,'--training',str(archive/'training'),'--platform',
                str(archive/'collection/mpi-costs.json'),'--out',str(out)]
        if app == 'mg':
            jobs = read(archive/'selection.json')['training_jobs']['mg']
            buffers = archive/'calibration/buffers'
            argv += ['--mg-work',*[str(archive/'work-training/mg'/f'p{p}'/str(jobs[str(p)])) for p in (1,2,4)],
                     '--mg-buffer-manifest',str(buffers/'manifest.json'),'--mg-binary',str(buffers/'mg.C.x')]
        original_compute=backend.Schedule.compute
        kernels={3:'psinv',4:'resid',5:'rprj3',6:'interp',7:'norm2u3'}
        def compute(schedule,rank,qty,unit,context=None):
            original_compute(schedule,rank,qty,unit,context)
            label=kernels.get(context,context) if app=='mg' else 'MPI_'+str(context)
            schedule.graph.nodes[schedule.current[rank]]['display_context']=label
        with patch.object(backend.Schedule,'compute',compute), patch.object(backend.Schedule,'finish',finish), patch.object(sys,'argv',argv):
            backend.main()
    return read(out/'prediction.json')[app]


def measured(app, directory, timeline, archive):
    if app == 'mg':
        binary = archive/'calibration/buffers/mg.C.x'
        symbols=[]
        for line in subprocess.check_output(['nm','-S','-n',str(binary)],text=True).splitlines():
            parts=line.split()
            if len(parts)==4 and parts[2] in ('t','T'):
                symbols.append((int(parts[0],16),int(parts[1],16),parts[3]))
        addresses=[row[0] for row in symbols]
    for r in range(8):
        folder=directory/'rep1/trace/measurement'
        if app=='mg':
            samples=directory/'trace/samples'
            libs=[]
            blob=(samples/f'perflow_mpi_rank_{r}.libmap').read_bytes()
            magic,version,rank,count=struct.unpack_from('<4sIII',blob)
            if (magic,version,rank)!=(b'PMLP',1,r):raise ValueError('Invalid library map')
            offset=64
            for _ in range(count):
                lo,hi,executable,length=struct.unpack_from('<QQQQ',blob,offset)
                offset+=32
                name=blob[offset:offset+length].rstrip(b'\0').decode()
                offset+=length
                if executable:libs.append((lo,hi,Path(name).name))
            with (samples/f'perflow_mpi_rank_{r}.timeline.csv').open() as f:
                next(f)
                for e in csv.DictReader(f):
                    pc=int(e['interrupted_pc']); t=int(e['time_ns'])*1e-9
                    i=bisect.bisect_right(addresses,pc)-1
                    if i>=0 and pc<addresses[i]+symbols[i][1]: name=symbols[i][2]
                    else: name=next((n for a,b,n in libs if a<=pc<b),'未知位置')
                    # A point observation. Render as a marker, without extending to the next sample.
                    timeline.add(timeline.actual,r,t,t+1e-9,name,'sample')
            continue
        if app=='amss':
            events=read(folder/f'rank_{r}.json')['events']
        else:
            from perflow.analysis.work_templates import phase_keys
            keys=phase_keys(directory/'rep1/trace/native-work',r)
            with (folder/f'perflow_comm_rank_{r}.work.events.csv').open() as f:
                events=list(csv.DictReader(f))
        end=0.
        for e in events:
            start=end; end+=float(e['compute_s'])
            func=e['function']
            if app=='amss':
                func='MPI_'+func
                context=f"{func}:{e['site']}"
            else:
                context='COMPUTE_TAIL' if func=='COMPUTE_TAIL' else keys[int(e['context'])]
            timeline.add(timeline.actual,r,start,end,'计算 → '+func,'compute','compute:'+context)
            start=end; end+=float(e['wall_s'] if app=='amss' else e['duration_s'])
            name=e['function']
            if app=='amss' and not name.startswith('MPI_'):name='MPI_'+name
            timeline.add(timeline.actual,r,start,end,name,'mpi')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('app',choices=['lulesh','amss','mg'])
    parser.add_argument('frozen',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    app=args.app
    archive=ROOT/'training-archives/selected-single-v1'
    holdout=ROOT/'results/modelling/rounds-100-150/holdout'
    timeline=Timeline()
    with tempfile.TemporaryDirectory() as tmp:
        prediction=replay(app,timeline,archive,Path(tmp)/'replay')
    frozen=read(args.frozen/'prediction.json')[app]
    if sha(args.frozen/'prediction.json')!=read(args.frozen/'freeze.json')['prediction_sha256']:
        raise ValueError('Frozen prediction checksum mismatch')
    for key in ('compute_s','communication_s','program_s'):
        if not math.isclose(prediction[key],frozen[key],abs_tol=1e-8):raise ValueError(key)
    if not math.isclose(max(track[-1][1] for track in timeline.pred),frozen['program_s'],abs_tol=1e-8):
        raise ValueError('Timeline end mismatch')
    for category,key in [('compute','compute_s'),('mpi','communication_s')]:
        value=sum(e[1]-e[0] for track in timeline.pred for e in track if timeline.labels[e[2]]['category']==category)/8
        if not math.isclose(value,frozen[key],abs_tol=1e-8):raise ValueError((category,value,frozen[key]))
    entry,=[e for e in read(holdout/'manifest.json') if e['summary'][0]['app']==app]
    directory=holdout/entry['directory']
    assert sha(directory/'summary.json')==entry['sha256']
    measured(app,directory,timeline,archive)
    validation=read(args.frozen/'validation.json')[app]
    def tracks(rows):
        assert all(rows)
        return [dict(rank=i,records=r) for i,r in enumerate(rows)]
    measured_group=dict(tracks=tracks(timeline.actual),repetition=1,baseline=dict(application_s=validation['program_s']['measured']),
                        trace=dict(application_s=entry['summary'][1]['seconds']),overhead={})
    result=dict(format='perflow-model-timeline-v1',application=app.upper(),processes=8,steps=150,
                displayed_ranks=list(range(8)),labels=timeline.labels,validation=validation,
                prediction=dict(tracks=tracks(timeline.pred),program_s=frozen['program_s'],links=[],transfers=[]),
                measurements=[measured_group],model=dict(official_metrics=dict(program=frozen['program_s'])),
                costs=dict(model_timing=[]),measurement_axis='sample' if app=='mg' else 'segments')
    with gzip.open(args.output,'wt',encoding='utf8',compresslevel=4) as f:json.dump(result,f,separators=(',',':'))


if __name__=='__main__':
    main()
