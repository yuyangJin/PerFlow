"""Work-based single-node prediction with training-only inputs."""
import argparse
import csv
from collections import defaultdict
import hashlib
import json
import math
import re
from pathlib import Path
from statistics import fmean, median
import sys
from mg_buffer_work import calibrate as buffer_calibration, estimate as buffer_seconds

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE/'backends/native'))
from perflow.analysis.dependency_model import DependencyGraph
from predict_rounds import digest, read

SCALES=(1,2,4)
RANKS=8

def dimensions(p,n):
    k=p.bit_length()-1
    axes=[k//3,(k-k//3)//2,k-k//3-(k-k//3)//2]
    return [n//(2**d) for d in axes]

def project(work,edge):
    """Choose the stencil padding whose scaled volume explains training work."""
    candidates=[]
    for h in (0,1,2,3,4,6,8,12):
        def volume(p):
            return math.prod(n+(h if n<edge else 0) for n in dimensions(p,edge))
        rates=[work[i]/volume(p) for i,p in enumerate(SCALES)]
        typical=median(rates)
        score=sum(abs(x-typical)/max(x,typical,1e-15) for x in rates)
        candidates.append((score,volume(8)*typical))
    return min(candidates)[1]

class Schedule:
    def __init__(self,platform):
        self.platform=platform
        self.ends=[0.]*8
        self.work=[0.]*8
        self.instructions=[0.]*8
        self.bytes=[0]*8
        self.transfer_times={}
        self.api_s=0.
        self.messages=0
        self.nodes=0
        self.begin()

    def begin(self):
        self.graph=DependencyGraph()
        self.current=[self.graph.node('rank available',t,rank=r) for r,t in enumerate(self.ends)]

    def finish(self):
        solution=self.graph.evaluate()
        self.ends=[solution['finish'][n] for n in self.current]
        self.nodes+=len(self.graph.nodes)

    def compute(self,rank,qty,unit,context=None):
        seconds=qty*unit
        self.instructions[rank]+=qty
        self.work[rank]+=seconds
        self.current[rank]=self.graph.node('compute',seconds,[self.current[rank]],rank)

    def collective(self,f,n,exposure=None):
        table=[r for r in self.platform['collectives'] if r['function']==f]
        duration=min(table,key=lambda r:abs(r['bytes']-n))['service_s']
        deps=self.current if f!='Bcast' else [self.current[0]]
        gate=self.graph.node(f,duration,deps)
        completed=[]
        for r,prior in enumerate(self.current):
            deps=[prior,gate]
            if exposure is not None:
                deps.append(self.graph.node('local collective residence',exposure[r],[prior],r))
            completed.append(self.graph.node('MPI completion',0,deps,r))
        self.current=completed

    def exchange(self,messages):
        # A batch starts after posting and completes when local sends and receives finish.
        prior=self.current[:]
        done=[[node] for node in prior]
        lane=prior[:]
        for src,dst,n in messages:
            if n<=0:raise ValueError('Invalid message size')
            xs=sorted(self.platform['costs'],key=lambda x:x['bytes'])
            lo=max((x for x in xs if x['bytes']<=n),key=lambda x:x['bytes'],default=xs[0])
            hi=min((x for x in xs if x['bytes']>=n),key=lambda x:x['bytes'],default=xs[-1])
            if hi==lo:
                time=hi['one_way_s']*max(1,n/hi['bytes'])
            else:
                t=(n-lo['bytes'])/(hi['bytes']-lo['bytes'])
                time=lo['one_way_s']*(1-t)+hi['one_way_s']*t
            if self.transfer_times:
                nearest=min(self.transfer_times,key=lambda size:abs(math.log(size/n)))
                time=max(time,self.transfer_times[nearest]*n/nearest)
            time+=self.api_s
            transfer=self.graph.node('message',time,[lane[src],prior[dst]])
            lane[src]=transfer
            done[src].append(transfer);done[dst].append(transfer)
            self.bytes[src]+=n
            self.messages+=1
        self.current=[self.graph.node('exchange completion',0,deps,i) for i,deps in enumerate(done)]

    def metrics(self):
        return dict(program_s=max(self.ends),compute_s=fmean(self.work),
            communication_s=fmean([t-c for t,c in zip(self.ends,self.work)]),rank_end_s=self.ends,
            rank_compute_s=self.work,rank_instructions=self.instructions,rank_sent_bytes=self.bytes,
            messages=self.messages,graph_nodes=self.nodes,processes=8,steps=150)

def amss_blocks(events):
    result=[]
    qty=seconds=0
    messages=[]
    for e in events:
        qty+=e['instructions'];seconds+=e['compute_s']
        f=e['function']
        if f in ('Send','Recv','Irecv','Isend'):
            messages.append((f,e['peer'],e['bytes'],e['request']))
        else:
            result.append((f,e['bytes'],qty,seconds,messages,e['wall_s']))
            qty=seconds=0;messages=[]
    if messages:raise ValueError('Open AMSS exchange')
    return result

def amss_training(directories):
    data={}
    for p,path in directories.items():
        ranks=[]
        for rank in range(p):
            row=read(path/'rep1/trace/measurement'/f'rank_{rank}.json')
            if not row['valid'] or not row['counter_valid']:raise ValueError('Invalid work trace')
            events=row['events']
            marks=[i+1 for i,e in enumerate(events) if e['function']=='Bcast']
            if len(marks)!=100:raise ValueError('AMSS round count')
            blocks=[amss_blocks(events[a:b]) for a,b in zip(marks,marks[1:])]
            steady=[]
            for group in zip(*blocks):
                a=group[0]
                if any((x[:2],x[4] and [m[:3] for m in x[4]])!=(a[:2],a[4] and [m[:3] for m in a[4]]) for x in group):
                    raise ValueError('AMSS round signature changed')
                mean=fmean(x[3] for x in group)
                ratios=[x[3]/mean if mean else 1. for x in group]
                steady.append((*a[:2],fmean(x[2] for x in group),mean,a[4],fmean(x[5] for x in group),ratios))
            ranks.append([amss_blocks(events[:marks[0]]),steady,amss_blocks(events[marks[-1]:])])
        data[p]=ranks
    return data

def amss(data,platform):
    graph=Schedule(platform)
    # Independent MPI microbenchmark measures posting overhead on each endpoint.
    graph.api_s=platform.get('amss_posting',0)
    for section,repeat in enumerate((1,149,1)):
        stages=[]
        for i,prototype in enumerate(data[4][0][section]):
            f,n=prototype[:2]
            costs=[]
            for target in range(8):
                records=[scale[target%p][section][i] for p,scale in sorted(data.items())]
                if any(x[:2]!=(f,n) for x in records):raise ValueError('Scale phase mismatch')
                qty=project([x[2] for x in records],32)
                units=[x[3]/x[2] for x in records if x[2]>0]
                costs.append((qty,median(units) if units else 0))
            messages=[]
            batch=prototype[4]
            halos=[m for m in batch if m[0]=='Isend']
            gather=[m for m in batch if m[0]=='Recv']
            if halos:
                faces=[m[2] for m in halos if m[1] in (1,2)]
                if len(halos)!=3 or len(set(faces))!=1:raise ValueError('Unsupported halo geometry')
                # At 4 ranks face dimensions are 16x32. At 8 ranks each face
                # is 16x16; a second and third differing axis introduce 3 ghost cells.
                face=faces[0]//2
                for src in range(8):
                    for dst in range(8):
                        if src!=dst:
                            distance=bin(src^dst).count('1')
                            messages.append((src,dst,round(face*(3/16)**(distance-1))))
            if gather:
                if len(gather)%3:raise ValueError('Unequal gather multiplicity')
                for _ in range(len(gather)//3):
                    messages.extend((r,0,8*19**3) for r in range(1,8))
            exposure=None
            if f=='Allreduce':
                service=min((v for v in platform['collectives'] if v['function']==f),
                            key=lambda v:abs(v['bytes']-n))['service_s']
                # Fit the direction of scaling using P2 -> P4, with ranks pooled
                # before division so a tiny local work interval cannot magnify a stall.
                ref={}
                for p in (2,4):
                    observations=[row[section][i] for row in data[p]]
                    ref[p]=(fmean(x[3] for x in observations),fmean(x[5] for x in observations))
                def residence(work,src,dst,law):
                    source_work,wall=ref[src]
                    # A short pre-call interval contains little information about waiting.
                    # For longer intervals a smaller target domain reduces the potential skew.
                    ratio=min(1.,(work+service)/(source_work+service))
                    growth=math.sqrt(math.log(dst)/math.log(src))
                    multiplier=(1.,ratio,ratio*growth)[law]
                    return service+max(0.,wall-service)*multiplier
                law=min(range(3),key=lambda k:abs(residence(ref[4][0],2,4,k)-ref[4][1]))
                observed=residence(fmean(q*u for q,u in costs),4,8,law)
                exposure=[observed]*8
            stages.append((f,n,costs,messages,exposure))
        for step in range(repeat):
            graph.begin()
            for index,(f,n,costs,messages,exposure) in enumerate(stages):
                for r,(qty,unit) in enumerate(costs):
                    if section==1:
                        ratios=data[4][r%4][section][index][6]
                        # Cycle aligned rank profiles; the second tile uses a different training round.
                        unit*=ratios[(step+(r//4)*(len(ratios)//2))%len(ratios)]
                    graph.compute(r,qty,unit,f)
                if messages:graph.exchange(messages)
                if f in ('Allreduce','Bcast'):graph.collective(f,n,exposure)
            graph.finish()
    return graph.metrics()

def mg_rank(path):
    sections=defaultdict(list)
    measured=[0.,0,0.,0]
    axes=[];api_times=[];sends=[]
    with path.open() as stream:
        for e in csv.DictReader(stream):
            timer=int(e['timer']); step=int(e['step'])
            qty=int(e['instructions']);sec=float(e['seconds'])
            if timer==1:
                total=(qty,sec)
            elif 3<=timer<=7:
                if timer==7 and step==100:step=-1
                sections[step].append([timer,qty,sec,[]])
                measured[0]+=sec;measured[1]+=qty
            elif timer in (8,9):
                measured[2]+=sec;measured[3]+=qty
                if timer==8:
                    api_times.append(sec)
                    if len(api_times)==6:
                        if len(sends)!=2 or sends[0]!=sends[1]:raise ValueError('Unexpected MG halo call order')
                        axes.append((sends[0],sum(api_times)))
                        sends=[];api_times=[]
            elif timer==0:
                sends.append((abs(int(e['peer'])-int(path.stem.split('-')[-1]))>0,int(e['bytes'])))
                sections[step][-1][3].append((int(e['tag']),int(e['bytes'])))
    remaining=total[0]-measured[1]-measured[3],total[1]-measured[0]-measured[2]
    if min(remaining)<0 or set(sections)!=set(range(-1,101)):
        raise ValueError('MG timer completeness or conservation failure: '+str(path))
    steady=[]
    for group in zip(*(sections[i] for i in range(1,101))):
        first=group[0]
        if any(g[0]!=first[0] or g[3]!=first[3] for g in group):
            raise ValueError('MG iteration mismatch')
        mean=fmean(g[2] for g in group)
        steady.append((first[0],fmean(g[1] for g in group),mean,first[3],
                       [g[2]/mean if mean else 1. for g in group]))
    if sends or api_times:raise ValueError('Incomplete MG halo exchange')
    return [sections[0],steady,sections[-1]],remaining,axes

def mg(data,platform):
    model=Schedule(platform)
    # The serial benchmark uses comm1p, while parallel runs execute ready/give/take.
    # The allocation stays constant from P2 to P4; Class C halves its edge at P8.
    # Separate fixed per-rank work from surface-dependent packing instructions.
    remaining={p:fmean(v[1][0] for v in data[p]) for p in (2,4)}
    def area(p):
        x,y,z=dimensions(p,256)
        return x*y+y*z+z*x
    per_cell=max(0,(remaining[2]-remaining[4])/(area(2)-area(4)))
    restqty=max(0,remaining[4]-per_cell*area(4))+per_cell*area(8)
    # Lower-decile local send service by payload; queued waits are excluded.
    model.transfer_times=platform.get('mg_send',{})
    model.api_s=platform.get('mg_local_api',0)
    other={p:fmean(v[1][1] for v in data[p]) for p in (2,4)}
    clear_s,pack_s=buffer_seconds(platform['buffer_clear_s'],other)
    restunit=(clear_s+pack_s)/restqty
    # Fit exchange residence from all six MPI calls and overlap it with transfers.
    observations={p:defaultdict(list) for p in (2,4)}
    for p in (2,4):
        for group in zip(*(v[2] for v in data[p])):
            key=group[0][0]
            if any(g[0]!=key for g in group):raise ValueError('Inconsistent MG rank halo size')
            if key[0]:
                vals=[g[1] for g in group]
                observations[p][key[1]].append((min(vals),fmean(vals)))
    # Validate both estimates of concurrent halo residence on the other training scale.
    # A floor overlaps the modeled link/wait dependencies and is never added twice.
    errors=[]
    estimators=[(stat,component) for stat in (median,fmean) for component in (0,1)]
    for stat,method in estimators:
        tests=[]
        for left,right in ((2,4),(4,2)):
            source={n:stat(v[method] for v in group) for n,group in observations[left].items()}
            common=[n for n in observations[right] if min(source)<=n<=max(source)]
            if not common:raise ValueError('No overlapping training payload range')
            def interpolate(n):
                lo=max(k for k in source if k<=n);hi=min(k for k in source if k>=n)
                if lo==hi:return source[lo]
                return source[lo]+(source[hi]-source[lo])*(n-lo)/(hi-lo)
            expected=sum(len(observations[right][n])*interpolate(n) for n in common)
            observed=sum(sum(v[1] for v in observations[right][n]) for n in common)
            tests.append(abs(expected/observed-1))
        errors.append(fmean(tests))
    stat,selected=estimators[min(range(len(estimators)),key=errors.__getitem__)]
    sizes=sorted(observations[2].keys()|observations[4].keys())
    times={n:stat(v[selected] for p in (2,4) for v in observations[p][n]) for n in sizes}
    def halo_service(n):
        low=max((x for x in sizes if x<=n),default=sizes[0])
        high=min((x for x in sizes if x>=n),default=sizes[-1])
        if low==high:return times[low]*max(1,n/low)
        fraction=(n-low)/(high-low)
        return times[low]*(1-fraction)+times[high]*fraction
    for section,repeat in enumerate((1,150,1)):
        parts=[]
        groups=data[4][0][0][section]
        for i,stage in enumerate(groups):
            timer=stage[0]; costs=[]
            for r in range(8):
                # Per-call PMU work and cost calibrated separately for each kernel and level.
                obs=[data[p][r%p][0][section][i] for p in SCALES]
                if any(o[0]!=timer for o in obs):raise ValueError('MG kernel order mismatch')
                qty=project([o[1] for o in obs],256)
                # Single-rank MG takes the comm1p local-copy path between kernels.
                # Calibrate parallel kernel rates on the MPI runs with halo exchange.
                unit=fmean(o[2]/o[1] for o in obs[1:] if o[1])
                costs.append((qty,unit))
            exchanges=defaultdict(list)
            for tag,n in stage[3]:
                axis=tag//1000-1
                if axis not in range(3):raise ValueError('MG axis tag')
                # Training P4 decomposes y,z; P8 additionally bisects x.
                # y/z faces include the two x ghost cells. Recover the grid
                # level from the source packing extents before translating bytes.
                if axis:
                    def face(level,p):
                        x,y,z=dimensions(p,2**level)
                        return 8*(x+2)*(z if axis==1 else y+2)
                    level,= [lev for lev in range(1,9) if face(lev,4)==n]
                    n=face(level,8)
                exchanges[axis].extend((r,r^(1<<axis),n) for r in range(8))
            parts.append((timer,costs,exchanges))
        axis_batches=[batch for _,_,exchanges in parts for batch in exchanges.values()]
        total_sent=sum(batch[0][2] for batch in axis_batches)
        rank_extra=[data[4][r%4][1][1]/other[4] for r in range(8)]
        for step in range(repeat):
            model.begin()
            for index,(timer,costs,exchanges) in enumerate(parts):
                for r,(qty,unit) in enumerate(costs):
                    if section==1:
                        ratios=data[4][r%4][0][section][index][4]
                        unit*=ratios[(step+(r//4)*(len(ratios)//2))%len(ratios)]
                    model.compute(r,qty,unit,timer)
                for axis,batch in exchanges.items():
                    if section==1:
                        # clear runs before posting, then give3 packs and take3 unpacks.
                        # Their rank-local costs affect peer arrival times at every exchange.
                        packing=pack_s*batch[0][2]/(100*total_sent)
                        clearing=clear_s/(100*len(axis_batches))
                        for r in range(8):
                            model.compute(r,(clearing+packing/2)*rank_extra[r]/restunit,restunit,"buffer")
                    before=model.current[:]
                    model.exchange(batch)
                    floor=halo_service(batch[0][2])
                    for r,prior in enumerate(before):
                        service_end=model.graph.node('halo local service',floor,[prior],r)
                        model.current[r]=model.graph.node('halo complete',0,[service_end,model.current[r]],r)
                    if section==1:
                        for r in range(8):model.compute(r,packing/2*rank_extra[r]/restunit,restunit,"buffer")
                if timer==7:
                    model.collective('Allreduce',8);model.collective('Allreduce',8)
            model.finish()
    return model.metrics()

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--training',type=Path,required=True)
    parser.add_argument('--app',choices=('amss','mg'))
    parser.add_argument('--mg-work',type=Path,nargs=3)
    parser.add_argument('--platform',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--mg-buffer-manifest',type=Path)
    parser.add_argument('--mg-binary',type=Path)
    args=parser.parse_args()
    entries=read(args.training/'manifest.json')
    paths={}
    evidence={}
    platform=read(args.platform)
    results={}
    if args.app in (None,"amss"):
        for p in SCALES:
            entry,=[e for e in entries if e['summary'][0]['app']=='amss' and e['summary'][0]['processes']==p]
            path=(args.training/entry['directory']).resolve()
            if args.training.resolve() not in path.parents or digest(path/'summary.json')!=entry['sha256']:
                raise ValueError('Invalid training directory')
            if not all(r['steps']==100 and r['role']=='training' for r in entry['summary']):
                raise ValueError('Invalid training configuration')
            paths[p]=path
            for r in range(p):
                f=path/'rep1/trace/measurement'/f'rank_{r}.json'
                evidence[str(f)]=digest(f)
        calibration=args.platform.parent.parent/'platform/communication-calibration.json'
        posting=read(calibration)
        evidence[str(calibration)]=digest(calibration)
        platform['amss_posting']=median(r['isend_s']+r['irecv_s'] for size in posting['sizes'] for r in size['rank_costs'])
        results["amss"]=amss(amss_training(paths),platform)
    if args.app in (None,"mg"):
        if not args.mg_work:parser.error("--mg-work is required for MG")
        data={}
        send_samples=defaultdict(list)
        local_samples=[]
        for p,path in zip(SCALES,args.mg_work):
            if path.parent.name!=f'p{p}' or len(list(path.glob('work-*.csv')))!=p:
                raise ValueError('MG training rank coverage')
            if not re.search(r'Iterations\s*=\s*100\b',(path/'trace.log').read_text()):
                raise ValueError('MG training step count')
            files=[path/f'work-{r}.csv' for r in range(p)]
            evidence.update({str(f):digest(f) for f in files})
            data[p]=[mg_rank(f) for f in files]
            for rank,f in enumerate(files):
                send=None
                with f.open() as stream:
                    for row in csv.DictReader(stream):
                        tid=int(row["timer"])
                        if tid==0:
                            send=(int(row["peer"]),int(row["bytes"]))
                        elif tid==8:
                            elapsed=float(row["seconds"])
                            if send and send[0]!=rank:
                                send_samples[send[1]].append(elapsed)
                            elif send is None:
                                local_samples.append(elapsed)
                            send=None
        if not send_samples or not local_samples:raise ValueError("Missing transport training samples")
        def lower_decile(values):
            return sorted(values)[len(values)//10]
        platform["mg_send"]={n:lower_decile(samples) for n,samples in send_samples.items()}
        platform["mg_local_api"]=2*lower_decile(local_samples)
        root=HERE.parents[1]
        manifest=args.mg_buffer_manifest or root/'results/modelling/rounds-100-150/training/manifest.json'
        binary=args.mg_binary or root/'results/adaptive/npb/build-8457/NPB3.4/NPB3.4-MPI/bin/mg.C.x'
        platform['buffer_clear_s'],sample_evidence=buffer_calibration(manifest,binary)
        evidence.update(sample_evidence)
        results["mg"]=mg(data,platform)
    args.out.mkdir(parents=True,exist_ok=False)
    pred=args.out/'prediction.json'
    pred.write_text(json.dumps(results,indent=2))
    (args.out/'freeze.json').write_text(json.dumps(dict(prediction_sha256=digest(pred),training=evidence,
        platform_sha256=digest(args.platform),source_sha256=digest(Path(__file__))),indent=2))
    print(json.dumps({a:[v[k] for k in ('program_s','compute_s','communication_s')] for a,v in results.items()}))

if __name__=='__main__':
    import re
    main()
