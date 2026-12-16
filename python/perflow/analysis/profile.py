"""Validated profile input and source-level hotspot analysis.

Uses the documented PFLW/libmap layouts and the executable's debug symbols.
No native tree builder or historical main-branch attribution is involved.
"""
import collections
import hashlib
import pathlib
import re
import statistics
import struct
import subprocess


def library_map(path):
    raw=pathlib.Path(path).read_bytes()
    if len(raw)<64: raise ValueError('Truncated library-map header')
    magic,version=struct.unpack_from('<IH',raw)
    if magic!=0x504c4d50 or version!=1: raise ValueError('Unsupported library-map format')
    count=struct.unpack_from('<I',raw,12)[0]; offset=64; mappings=[]
    for _ in range(count):
        if offset+32>len(raw): raise ValueError('Truncated library-map entry')
        base,end,executable,length,_=struct.unpack_from('<QQB7xII',raw,offset); offset+=32
        if offset+length>len(raw) or end<=base: raise ValueError('Invalid library mapping')
        name=raw[offset:offset+length].decode().rstrip('\0'); offset+=length
        mappings.append(dict(base=base,end=end,executable=bool(executable),name=name))
    if offset!=len(raw): raise ValueError('Trailing bytes in library map')
    return mappings


def read_samples(path):
    raw=pathlib.Path(path).read_bytes()
    if len(raw)<64: raise ValueError('Truncated sample header')
    magic,version,compression,_,count,max_depth=struct.unpack_from('<IHBBQI',raw)
    if magic!=0x50464c57 or version!=1 or compression!=0: raise ValueError('Unsupported sample format')
    offset=64; entries=[]
    for _ in range(count):
        if offset+16>len(raw): raise ValueError('Truncated sample entry')
        depth,_,weight=struct.unpack_from('<IIQ',raw,offset); offset+=16
        if depth<1 or depth>max_depth or weight<1 or offset+8*depth>len(raw): raise ValueError('Invalid sample entry')
        frames=struct.unpack_from('<'+'Q'*depth,raw,offset); offset+=8*depth
        entries.append((frames,weight))
    if offset!=len(raw) or not entries: raise ValueError('Empty/trailing sample data')
    return entries


class Symbolizer:
    def __init__(self): self.cache={}

    def resolve(self,executable,addresses):
        addresses=sorted(set(addresses)); missing=[a for a in addresses if (executable,a) not in self.cache]
        for start in range(0,len(missing),512):
            batch=missing[start:start+512]
            command=['addr2line','-C','-f','-e',executable]+[hex(a) for a in batch]
            result=subprocess.run(command,text=True,capture_output=True,check=True)
            lines=result.stdout.splitlines()
            if len(lines)!=2*len(batch): raise ValueError('Unexpected symbolizer output')
            for i,address in enumerate(batch):
                location=lines[2*i+1]; match=re.match(r'^(.*):(\d+)(?:\s.*)?$',location)
                self.cache[(executable,address)]=dict(function=lines[2*i],file=match[1] if match else location,
                    line=int(match[2]) if match else 0,address=hex(address),executable=executable)
        return {a:self.cache[(executable,a)] for a in addresses}


def load_profile(directory,executable):
    directory=pathlib.Path(directory); paths=list(directory.glob('perflow_mpi_rank_*.pflw'))
    if not paths: raise ValueError('No PFLW rank files')
    matches=[(re.fullmatch(r'perflow_mpi_rank_(\d+)\.pflw',path.name),path) for path in paths]
    if any(match is None for match,path in matches): raise ValueError('Invalid profile rank filename')
    ranks={int(match[1]):path for match,path in matches}
    if set(ranks)!=set(range(len(paths))): raise ValueError('Incomplete profile rank set')
    symbolizer=Symbolizer(); rows=[]; provenance=[]
    for rank,path in sorted(ranks.items()):
        mappings=library_map(path.with_suffix('.libmap')); entries=read_samples(path)
        application=[m for m in mappings if m['executable'] and pathlib.Path(m['name']).name==pathlib.Path(executable).name]
        if not application: raise ValueError('Executable mapping missing: '+executable)
        converted=[]; addresses=set()
        for frames,weight in entries:
            application_frames=[]
            for pc in frames:
                mapping=next((m for m in application if m['base']<=pc<m['end']),None)
                if mapping:
                    address=pc if mapping['base']<0x10000000 else pc-mapping['base']
                    application_frames.append(address); addresses.add(address)
            converted.append((application_frames,weight))
        symbols=symbolizer.resolve(executable,addresses)
        exclusive=collections.Counter(); inclusive=collections.Counter(); locations={}; total=0
        for addresses,weight in converted:
            total+=weight
            frames=[symbols[a] for a in addresses if symbols[a]['function']!='??']
            function=frames[0]['function'] if frames else '[unresolved application]'
            exclusive[function]+=weight
            for frame in frames:
                locations.setdefault(frame['function'],dict(frame,call_path=[dict(f) for f in frames]))
            for function_name in {f['function'] for f in frames}: inclusive[function_name]+=weight
        rows.append(dict(rank=rank,weighted_samples=total,exclusive=dict(exclusive),inclusive=dict(inclusive),locations=locations))
        provenance.append(dict(path=str(path.resolve()),sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    return dict(kind='symbolized_sample_profile',directory=str(directory.resolve()),executable=executable,
                ranks=len(rows),rows=rows,total_weighted_samples=sum(r['weighted_samples'] for r in rows),provenance=provenance)


def hotspots(profile,top_n=10):
    totals=collections.Counter(); locations={}
    for row in profile['rows']:
        totals.update(row['exclusive']); locations.update(row['locations'])
    count=profile['total_weighted_samples']
    return dict(total_weighted_samples=count,source_directory=profile.get('directory'),provenance=profile.get('provenance',[]),
                hotspots=[dict(function=f,weighted_samples=n,percentage=100*n/count,
                location=locations.get(f)) for f,n in totals.most_common(top_n)])


def balance(profile,threshold_pct=10.0,min_samples=100):
    functions=sorted({f for row in profile['rows'] for f in row['exclusive']})
    entries=[]
    for function in functions:
        counts=[row['exclusive'].get(function,0) for row in profile['rows']]
        total=sum(counts)
        if total<min_samples: continue
        mean=statistics.fmean(counts); cv=100*statistics.pstdev(counts)/mean if mean else 0
        slow=max(range(len(counts)),key=counts.__getitem__)
        location=profile['rows'][slow]['locations'].get(function)
        entries.append(dict(function=function,location=location,per_rank_weighted_samples=counts,cv_pct=cv,
                            max_rank=slow,mean_samples=mean,max_samples=max(counts),
                            sample_equivalent_imbalance=sum(max(counts)-n for n in counts),
                            exists=cv>threshold_pct,evidence='weighted wall-time sample occupancy; not instruction work'))
    entries.sort(key=lambda e:e['sample_equivalent_imbalance'],reverse=True)
    return dict(kind='sample_balance',threshold_cv_pct=threshold_pct,ranks=profile['ranks'],
                source_directory=profile.get('directory'),provenance=profile.get('provenance',[]),
                exists=any(e['exists'] for e in entries),entries=entries,
                limitation='A sampled wait location is not by itself the upstream cause; use request dependencies')
