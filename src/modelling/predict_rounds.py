"""Predict from training-only collective phases and benchmark phase timers."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import fmean



def read(path):
    return json.loads(path.read_text())

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def mpi_profile(app, directory, ranks):
    # Each record gives local work until collective entry and time in the collective.
    measurement = directory/'rep1/trace/measurement'
    rows = []
    for rank in range(ranks):
        if app == 'amss':
            trace = read(measurement/f'rank_{rank}.json')
            if not trace['valid'] or not trace['counter_valid']:
                raise ValueError('Invalid training probe')
            events = ((e['function'],e['compute_s'],e['wall_s']) for e in trace['events'])
        else:
            with (measurement/f'perflow_comm_rank_{rank}.work.events.csv').open() as src:
                events = [(e['function'].split('MPI_')[-1],float(e['compute_s']),float(e['duration_s'])) for e in csv.DictReader(src)]
        phase = 0.
        phases = []
        for name,work,wall in events:
            phase += work
            if name in ('Allreduce','Bcast'):
                phases.append((name,phase,wall))
                phase = 0.
            else:
                phase += wall
        phases.append(('finish',phase,0.))
        rows.append(phases)
    labels = [x[0] for x in rows[0]]
    if any([x[0] for x in row]!=labels for row in rows):
        raise ValueError('Collective order differs across ranks')
    marker = 'Bcast' if app=='amss' else 'Allreduce'
    marks = [i+1 for i,label in enumerate(labels) if label==marker]
    expected=100 if app=='amss' else 99
    if len(marks)!=expected:
        raise ValueError(f'Expected {expected} iteration markers, found {len(marks)}')
    # Critical path until all participants arrive plus collective service.
    # Point-to-point operations are aggregated within each rank's local interval.
    costs = [max(v[1] for v in group)+min(v[2] for v in group) for group in zip(*rows)]
    blocks = [costs[a:b] for a,b in zip(marks,marks[1:])]
    pattern = labels[marks[0]:marks[1]]
    if any(labels[a:b]!=pattern for a,b in zip(marks,marks[1:])):
        raise ValueError('Nonperiodic collective structure in training run')
    return [costs[:marks[0]],list(map(fmean,zip(*blocks))),costs[marks[-1]:]], [labels[:marks[0]],pattern,labels[marks[-1]:]],len(blocks)

def mg_profile(directory):
    log=(directory/'trace/run.log').read_text()
    timers={name.strip():float(avg) for name,avg in re.findall(r'timer\s+\d+\(\s*([a-z0-9 ]+)\s*\)\s*:\s*[\d.]+\s+[\d.]+\s+([\d.]+)',log)}
    # T_bench contains one initial finest-grid residual and two norm calls.
    # Isolate norm time. Estimate the initial residual by the mean residual
    # call cost (one per level per V-cycle plus the finest-grid residual).
    norm=timers['norm2u3']
    initial_resid=timers['resid']/(1+100*8)
    loop=(timers['total']-norm-initial_resid)/100
    return [[initial_resid+norm/2],[loop],[norm/2]],[['initial residual and norm'],['V-cycle and residual'],['final norm']],100

def scale(values,processes,app):
    if app=='lulesh':
        # Fixed local mesh: mean neighbor geometry varies with inverse cube side.
        x=[p**(-1/3) for p in processes]
        target=8**(-1/3)
    else:
        # Fixed global mesh: model parallel volume work plus a residual cost.
        x=[1/p for p in processes]
        target=1/8
    xm,ym=fmean(x),fmean(values)
    slope=sum((a-xm)*(b-ym) for a,b in zip(x,values))/sum((a-xm)**2 for a in x)
    intercept=ym-slope*xm
    if app!='lulesh':
        if slope<0:
            return fmean(values)
        if intercept<0:
            slope=sum(a*b for a,b in zip(x,values))/sum(a*a for a in x)
            intercept=0.
    return max(0.,float(intercept+slope*target))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('training',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    manifest=args.training/'manifest.json'
    entries=read(manifest)
    args.output.mkdir(parents=True,exist_ok=False)
    report={}
    for app in ('lulesh','amss','mg'):
        scales=[27,64,125] if app=='lulesh' else [1,2,4]
        profiles=[]
        for p in scales:
            entry,=[e for e in entries if e['summary'][0]['app']==app and e['summary'][0]['processes']==p]
            directory=(args.training/entry['directory']).resolve()
            if args.training.resolve() not in directory.parents or digest(directory/'summary.json')!=entry['sha256']:
                raise ValueError('Unexpected training path or checksum')
            baseline,trace=read(directory/'summary.json')
            if any(r['steps']!=100 or r['processes']==8 or r['role']!='training' for r in (baseline,trace)):
                raise ValueError('Not an eligible training run')
            groups,labels,count=mg_profile(directory) if app=='mg' else mpi_profile(app,directory,p)
            if profiles and labels!=oldlabels:
                raise ValueError('Collective phase labels differ between scales')
            oldlabels=labels
            total=sum(groups[0])+count*sum(groups[1])+sum(groups[2])
            factor=baseline['seconds']/total
            profiles.append([[v*factor for v in group] for group in groups])
        phases=[[scale(list(v),scales,app) for v in zip(*(prof[i] for prof in profiles))] for i in range(3)]
        schedule=[]
        end=0.
        for i,times in enumerate([1,count+50,1]):
            for iteration in range(times):
                for label,cost in zip(labels[i],phases[i]):
                    schedule.append([i,iteration,label,end,end+cost])
                    end+=cost
        (args.output/(app+'-schedule.json')).write_text(json.dumps(schedule))
        report[app]=dict(processes=8,steps=150,training_processes=scales,seconds=end,
            prefix_s=sum(phases[0]),repeated_block_s=sum(phases[1]),repeated_blocks=count+50,tail_s=sum(phases[2]))
    prediction=args.output/'prediction.json'
    prediction.write_text(json.dumps(report,indent=2))
    (args.output/'freeze.json').write_text(json.dumps(dict(training_sha256=digest(manifest),source_sha256=digest(Path(__file__)),prediction_sha256=digest(prediction)),indent=2))
    print(prediction.read_text())

if __name__=='__main__':
    main()
