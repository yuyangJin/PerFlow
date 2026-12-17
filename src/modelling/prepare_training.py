"""Prepare immutable raw-training archives and versioned backends on Slurm.

This is an offline preparation tool, not one of the two demonstration stages.
It never runs applications and never includes held-out target measurements.
"""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import tarfile


def sha(path):
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
    return digest.hexdigest()


def main():
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Prepare archives through Slurm')
    parser=argparse.ArgumentParser();parser.add_argument('--platform',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--cases',default='amss-single,lulesh-single,lulesh-multi,amss-multi')
    args=parser.parse_args();root=args.platform;out=args.output;out.mkdir(parents=True,exist_ok=True)
    here=Path(__file__).resolve().parent;profiles=here/'backends';profiles.mkdir(exist_ok=True)
    sources={'amss-single':root/'amss-results/7492/scripts',
        'lulesh-multi':root/'multinode-time-results/7522/scripts',
        'amss-multi':root/'multinode-time-results/7598/scripts',
        'common':root/'candidates/final-delivery-v1/PerFlow/python',
        'native':root/'candidates/pmpi-model-v1/PerFlow/python'}
    for name,source in sources.items():
        destination=profiles/name
        for path in source.rglob('*'):
            if path.is_file() and path.suffix in ('.py','.cpp','.h') and '__pycache__' not in path.parts:
                target=destination/path.relative_to(source);target.parent.mkdir(parents=True,exist_ok=True)
                if target.exists() and sha(target)!=sha(path):raise ValueError('Backend snapshot differs: '+str(target))
                if not target.exists():shutil.copy2(path,target)
    source_manifest=[dict(path=str(path.relative_to(profiles)),sha256=sha(path)) for path in sorted(profiles.rglob('*')) if path.is_file()]
    (profiles/'PROVENANCE.json').write_text(json.dumps(dict(origin=str(root),files=source_manifest),indent=2)+'\n')
    source_archive=out/'backend-sources.tar.gz'
    if not source_archive.exists():
        with tarfile.open(source_archive,'w:gz') as stream:stream.add(profiles,arcname='backends')
    recipes={
      'amss-single':dict(application='amss',nodes=1,processes=8,size=32,training_steps=[12,24],target_steps=48,
        prediction_axis='steps_only',error_limit_pct=5,draws=32),
      'lulesh-single':dict(application='lulesh',nodes=1,processes=125,size=30,training_processes=[8,27,64],target_steps=300,
        prediction_axis='processes',error_limit_pct=5,draws=None),
      'lulesh-multi':dict(application='lulesh',nodes=4,processes=216,size=20,training_steps=[60,120],target_steps=300,
        prediction_axis='steps_only',error_limit_pct=10,draws=3),
      'amss-multi':dict(application='amss',nodes=4,processes=256,size=128,training_steps=[10,15],target_steps=20,
        prediction_axis='steps_only_online_mpi',error_limit_pct=10,draws=3)}
    registry={}
    for name in args.cases.split(','):
        case=recipes[name];files={}
        def add(source,destination):
            if source.is_dir():
                for path in sorted(source.rglob('*')):
                    if path.is_file() and '__pycache__' not in path.parts:add(path,str(Path(destination)/path.relative_to(source)))
            elif source.is_file():
                if destination in files:raise ValueError('Duplicate archive entry: '+destination)
                files[destination]=source
            else:raise FileNotFoundError(source)
        if name=='amss-single':
            training=root/'amss-results/7482'
            for child in ['trace_12','trace_24','baseline_12','baseline_24','reference_12','reference_24','mpi-costs.json','measurement-overhead.json']:
                add(training/child,'collection/'+child)
            add(root/'amss-results/7490/communication-calibration.json','platform/communication-calibration.json')
            for mode in ('trace','reference'):add(training/'bin'/f'{mode}.so',f'assets/{mode}.so')
            add(root/'amss-results/7480/bin/ABE','assets/application')
        elif name=='lulesh-single':
            for p in case['training_processes']:add(root/f'goal-results/7342/P{p}',f'collection/P{p}')
            add(root/'goal-results/7291','platform/placements')
            add(root/'goal-results/7344/platform-links.json','platform/platform-links.json')
            add(root/'goal-results/7332/exchange-progress.json','platform/exchange-progress.json')
            add(root/'goal-results/7344/bin/lulesh2.0','assets/application')
            add(root/'goal-results/7344/bin/libperflow_mpi_comm_sampler.so','assets/trace.so')
            add(root/'goal-results/7352/bin/libnative_partition.so','assets/reference.so')
        else:
            training=root/('multinode-time-results/7518' if name=='lulesh-multi' else 'multinode-time-results/7596')
            app=case['application']
            for steps in case['training_steps']:add(training/app/f'I{steps}',f'collection/{app}/I{steps}')
            add(training/app/'calibration.json',f'collection/{app}/calibration.json')
            for mode in ('trace','reference'):add(training/'bin'/f'{app}-{mode}.so',f'assets/{mode}.so')
            add(root/('build/lulesh/lulesh2.0' if app=='lulesh' else 'amss-results/7480/bin/ABE'),'assets/application')
            if app=='amss':
                add(root/'multinode-time-results/7598/time-replay','assets/time-replay')
                frozen=json.loads((root/'multinode-time-results/7597/model/work-freeze.json').read_text())
                entry=next(item for item in frozen['models'] if item['application']=='amss')
                for item in entry['inputs']:
                    path=Path(item['path'])
                    if path.name=='incast-calibration.json' or ('incast' in path.name and path.suffix=='.json'):
                        add(path,'platform/incast-calibration.json')
        manifest=dict(schema=1,case=name,configuration=case,target_measurements_included=False,
            files=[dict(path=destination,sha256=sha(source),bytes=source.stat().st_size,origin=str(source)) for destination,source in sorted(files.items())])
        archive=out/(name+'.tar.gz')
        if archive.exists():raise ValueError('Refuse to overwrite training archive: '+str(archive))
        manifest_path=out/(name+'.manifest.json');manifest_path.write_text(json.dumps(manifest,indent=2)+'\n')
        with tarfile.open(archive,'w:gz',compresslevel=1) as stream:
            for destination,source in sorted(files.items()):stream.add(source,arcname=destination,recursive=False)
            stream.add(manifest_path,arcname='manifest.json')
        record=dict(path=str(archive),sha256=sha(archive),bytes=archive.stat().st_size,configuration=case,manifest=str(manifest_path))
        (out/(name+'.sha256')).write_text(record['sha256']+'  '+archive.name+'\n')
        registry[name]=record;(out/'archives.json').write_text(json.dumps(registry,indent=2)+'\n')
        print('TRAINING_ARCHIVE_READY',name,record['bytes'],record['sha256'],flush=True)


if __name__=='__main__':main()
