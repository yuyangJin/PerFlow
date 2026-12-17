"""Package the selected single-node training inputs. Run on a Slurm node."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tarfile
import tempfile

from demo_common import ROOT
from predict_rounds import digest,read

NAME='selected-single-v1'
BATCHES={'lulesh':1,'amss':2,'mg':2}
RUNS={'lulesh':{27:8558,64:8559,125:8560},'amss':{1:8564,2:8565,4:8566},'mg':{1:8561,2:8562,4:8563}}

def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,indent=2)+'\n')

def package():
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Submit packaging via Slurm')
    source=ROOT/'results/modelling/rounds-100-150'
    destination=ROOT/'training-archives'
    archive=destination/(NAME+'.tar.gz')
    if archive.exists() or (destination/NAME).exists():raise FileExistsError(archive)
    with tempfile.TemporaryDirectory(dir=destination) as temporary:
        stage=Path(temporary)/NAME
        def copy(src,relative):
            target=stage/relative
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(src,target)
        def native_samples(src,relative,ranks):
            for r in range(ranks):
                for ext in ('work.json','work.events.csv','ctx.txt','libmap'):
                    name=f'perflow_comm_rank_{r}.{ext}'
                    copy(src/name,relative/name)
        entries=[]
        for app in ('lulesh','amss'):
            for p,j in RUNS[app].items():
                sub=Path(app)/f'p{p}'/str(j)
                src=source/'training'/sub
                rows=read(src/'summary.json')
                if not all((r['role'],r['processes'],r['steps'])==('training',p,100) for r in rows):raise ValueError(sub)
                copy(src/'summary.json',Path('training')/sub/'summary.json')
                base=Path('training')/sub/'rep1/trace'
                if app=='lulesh':
                    native_samples(src/'rep1/trace/measurement',base/'native-work/samples',p)
                else:
                    for r in range(p):
                        name=f'rank_{r}.json'
                        copy(src/'rep1/trace/measurement'/name,base/'measurement'/name)
                entries.append(dict(directory=str(sub),summary=rows,sha256=digest(src/'summary.json'),job=j))
        write(stage/'training/manifest.json',entries)
        native_samples(source/'training/lulesh/p27/8594/rep1/trace/measurement',Path('calibration/sparse/samples'),27)
        copy(source/'training/lulesh/p27/8594/summary.json','calibration/sparse/summary.json')
        for p,j in RUNS['mg'].items():
            sub=Path('work-training/mg')/f'p{p}'/str(j)
            for name in ['trace.log','baseline.log','mg.input']+[f'work-{r}.csv' for r in range(p)]:
                copy(source/sub/name,sub/name)
        calibration=[]
        for entry in read(source/'training/manifest.json'):
            row=entry['summary'][0]
            if row['app']!='mg' or row['processes'] not in (2,4):continue
            sub=Path(entry['directory'])
            src=source/'training'/sub
            copy(src/'summary.json',Path('calibration/buffers')/sub/'summary.json')
            for f in (src/'trace/samples').glob('perflow_mpi_rank_*.txt'):
                if re.fullmatch(r'perflow_mpi_rank_\d+\.txt',f.name):copy(f,Path('calibration/buffers')/sub/'trace/samples'/f.name)
            calibration.append(entry)
        write(stage/'calibration/buffers/manifest.json',calibration)
        platform=ROOT/'results/modelling/amss-single/model-8490/inputs'
        for name in ('collection/mpi-costs.json','platform/communication-calibration.json'):copy(platform/name,name)
        copy(ROOT/'results/adaptive/npb/build-8457/NPB3.4/NPB3.4-MPI/bin/mg.C.x','calibration/buffers/mg.C.x')
        write(stage/'selection.json',dict(schema=1,batches=BATCHES,training_jobs=RUNS,training_steps=100,
            target_processes=8,target_steps=150,lulesh_sparse_job=8594,mg_buffer_jobs=[8506,8507]))
        files=sorted(p for p in stage.rglob('*') if p.is_file())
        write(stage/'checksums.json',{p.relative_to(stage).as_posix():digest(p) for p in files})
        bundle=Path(temporary)/archive.name
        with tarfile.open(bundle,'w:gz',compresslevel=4) as tar:tar.add(stage,arcname=NAME)
        # Verify a fresh restore before publishing the prepared directory and bundle.
        restored=Path(temporary)/'restore'
        with tarfile.open(bundle) as tar:tar.extractall(restored)
        prepared=restored/NAME
        for name,expected in read(prepared/'checksums.json').items():
            if digest(prepared/name)!=expected:raise ValueError('Restore checksum mismatch: '+name)
        prepared.rename(destination/NAME)
        bundle.rename(archive)
        (destination/(archive.name+'.sha256')).write_text(digest(archive)+'  '+archive.name+'\n')
        print(archive,len(files),archive.stat().st_size,flush=True)

if __name__=='__main__':
    package()
