"""Archive the raw inputs needed to repeat all five applications' analysis."""
import argparse
import json
import os
from pathlib import Path
import tarfile

if not os.environ.get('SLURM_JOB_ID'):
    raise RuntimeError('Evidence packaging requires Slurm')
parser=argparse.ArgumentParser();parser.add_argument('--bundle',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
bundle=json.loads(args.bundle.read_text());repo=Path(__file__).resolve().parents[2]
if args.output.exists():raise ValueError('Refuse to overwrite an archived evidence set')
extensions={'.json','.pflw','.libmap','.meta','.log','.input','.maps','.txt','.yaml'}
with tarfile.open(args.output,'w:gz',compresslevel=1) as archive:
    for report in bundle['applications']:
        root=Path(report['collected_directory']);prefix=Path('applications')/report['application']/root.name
        for name in ('protocol.json','build-manifest.json','collection-complete.json','topology.txt'):
            archive.add(root/name,arcname=str(prefix/name))
        for scale in report['protocol']['scales']:
            for path in (root/('P'+str(scale))).rglob('*'):
                if path.is_file() and (path.suffix in extensions or path.name=='input' or path.name.startswith('in.')):
                    archive.add(path,arcname=str(prefix/path.relative_to(root)))
    calibration=Path(bundle['applications'][0]['calibration']['directory'])
    archive.add(calibration,arcname='calibration/'+calibration.name)
    for name in ('bottlenecks.json','bottlenecks-data.js'):
        archive.add(args.bundle.parent/name,arcname='report/'+name)
    for path in (repo/'examples/analysis').iterdir():
        if path.is_file():archive.add(path,arcname='source/examples/analysis/'+path.name)
    for name in ('python/perflow/analysis/bottlenecks.py','include/sampling/work_counter.h'):
        archive.add(repo/name,arcname='source/'+name)
print('EVIDENCE_ARCHIVE_READY',args.output,args.output.stat().st_size,flush=True)
