"""Estimate buffer-clear and packing costs from two training-scale MG profiles."""
import re
import subprocess
from pathlib import Path
from predict_rounds import read,digest

def calibrate(manifest,binary):
    listing=subprocess.check_output(['objdump','-d','--disassemble=ready_',str(binary)],text=True)
    call,=re.findall(r'^\s*([0-9a-f]+):.*\bbl\s+[0-9a-f]+\s+<memset@plt>',listing,re.M)
    # AArch64 frames can contain the return PC or its call-site adjustment.
    addresses=set(range(int(call,16),int(call,16)+5))
    result={}
    evidence={str(binary):digest(binary)}
    for entry in read(manifest):
        row=entry['summary'][0]
        if row['app']!='mg' or row['processes'] not in (2,4):continue
        directory=manifest.parent/entry['directory']
        hits=0;total=0
        for f in (directory/'trace/samples').glob('perflow_mpi_rank_*.txt'):
            if not re.search(r'rank_\d+\.txt$',f.name):continue
            evidence[str(f)]=digest(f)
            for n,stack in re.findall(r'\[(\d+)\] Call Stack .*?\n((?:  0x[0-9a-f]+\n)+)',f.read_text()):
                total+=int(n)
                if any(int(x,16) in addresses for x in stack.split()):hits+=int(n)
        summary=directory/'summary.json'
        if digest(summary)!=entry['sha256'] or not hits:raise ValueError('Invalid buffer calibration')
        evidence[str(summary)]=entry['sha256']
        result[row['processes']]=read(summary)[1]['seconds']*hits/total
    if set(result)!={2,4}:raise ValueError('Need MG P2 and P4 training profiles')
    return result,evidence

def estimate(clear,remaining,capacity_edge=512):
    # mg_data.f: nm = 2 + 2**(lt_default-floor(log2(P)/3)), nm2 = 2*nm*nm.
    # P2 and P4 clear the same number of bytes; at P8 the capacity changes.
    def extend(u2,u4):
        slope=min(max((u4-u2)/2,0.),u4/4)
        return u4+4*slope
    clear8=extend(clear[2],clear[4])*((2+capacity_edge//2)/(2+capacity_edge))**2
    # Remaining packing traverses the actual halo surfaces of the 256-cubed problem.
    from predict_work_rounds import dimensions
    def area(p):
        x,y,z=dimensions(p,256)
        return x*y+x*z+y*z
    per_face={p:max(0.,remaining[p]-clear[p])/area(p) for p in (2,4)}
    return clear8,area(8)*extend(per_face[2],per_face[4])
