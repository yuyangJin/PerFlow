"""Sealed raw/reference archives; cached reports are never analysis inputs."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[1]
sys.path.insert(0,str(REPO/'python'))
from perflow.analysis.profile import library_map


def load(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def save(path,value):Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):digest.update(block)
    return digest.hexdigest()


def inside(root,name):
    """Reject traversal and symlinks before inspecting an archive member."""
    root=Path(root).resolve();relative=Path(name)
    if relative.is_absolute() or '..' in relative.parts:raise ValueError('Invalid archive-relative path')
    path=root/relative
    if any(part.is_symlink() for part in [path,*path.parents] if part!=root and root in part.parents):
        raise ValueError('Archive contains a symlink: '+name)
    if not path.resolve().is_relative_to(root):raise ValueError('Archive path escapes root')
    return path


def validate(root,case,expected_sha=None,check_dependencies=True):
    root=Path(root).resolve();path=root/'manifest.json'
    manifest_sha=sha(path)
    if expected_sha and manifest_sha!=expected_sha:raise ValueError('Archive manifest differs from the pinned case')
    manifest=load(path)
    if manifest.get('schema')!=1 or manifest.get('case')!=case:raise ValueError('Archive case/schema mismatch')
    if set(manifest.get('collections',{}))!={'strong','weak'}:raise ValueError('Both strong and weak inputs are required')
    expected={item['path'] for item in manifest['files']}
    if len(expected)!=len(manifest['files']):raise ValueError('Duplicate archive member')
    actual={str(path.relative_to(root)) for path in root.rglob('*') if path.is_file() and path!=root/'manifest.json'}
    if actual!=expected:raise ValueError('Archive member set changed')
    for item in manifest['files']:
        member=inside(root,item['path'])
        if member.stat().st_size!=item['bytes'] or sha(member)!=item['sha256']:
            raise ValueError('Archive checksum mismatch: '+item['path'])
    for mode,relative in manifest['collections'].items():
        collection=inside(root,relative);protocol=load(collection/'protocol.json')
        if protocol['app']!=case or protocol['scaling']!=mode or not load(collection/'collection-complete.json')['passed']:
            raise ValueError('Archived collection application/mode mismatch')
    if check_dependencies:
        for item in manifest['symbol_dependencies']:
            original=Path(item['original_path'])
            if not original.is_file() or sha(original)!=item['sha256']:
                raise ValueError('Frozen symbol dependency missing/changed: '+str(original)+'; backup: '+str(root/item['backup']))
    return manifest,manifest_sha


def prepare(bundle_path,output):
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Archive preparation requires Slurm')
    from verify import verify
    output=Path(output).resolve()
    if output.exists():raise ValueError('Refuse to overwrite prepared archives')
    output.mkdir(parents=True)
    verify(bundle_path,output/'source-audit.json')
    bundle=load(bundle_path);index=dict(schema=1,cases={})
    for app in ('lulesh','amss','hpcg','lammps','sweep3d'):
        root=output/app;root.mkdir();collections={};symbols=set()
        reference=root/'reference';reference.mkdir()
        reports=[row for row in bundle['applications'] if row['application']==app]
        for report in reports:
            mode=report['protocol']['scaling'];source=Path(report['collected_directory'])
            target=root/'collections'/mode;target.mkdir(parents=True)
            for name in ('protocol.json','build-manifest.json','collection-complete.json','topology.txt','hardware-calibration.json'):
                shutil.copy2(source/name,target/name)
            for p in report['protocol']['scales']:
                shutil.copytree(source/('P'+str(p)),target/('P'+str(p)),symlinks=False)
            for name in ('sources','source-batches'):
                if (source/name).is_dir():shutil.copytree(source/name,target/name,symlinks=False)
            expected={item['path']:item['sha256'] for item in report['evidence']}
            for name,digest in expected.items():
                if sha(target/name)!=digest:raise ValueError('Archive copy differs from audited source: '+name)
            for mapping in target.glob('P*/rep*/timer/samples/*.libmap'):
                for entry in library_map(mapping):
                    path=Path(entry['name'])
                    if entry['executable'] and path.is_absolute() and path.is_file():symbols.add(str(path))
            symbols.add(report['source_manifest']['binaries'][app]['path'])
            save(reference/(mode+'.json'),report)
            collections[mode]=str(target.relative_to(root))
        assets=root/'assets';assets.mkdir();dependencies=[]
        for name in sorted(symbols):
            source=Path(name);digest=sha(source);target=assets/(digest[:16]+'-'+source.name)
            if not target.exists():shutil.copy2(source,target)
            dependencies.append(dict(original_path=name,backup=str(target.relative_to(root)),sha256=digest))
        source_post=Path(reports[0]['source_manifest']['post']);post=assets/'perflow_post_analysis'
        shutil.copy2(source_post,post)
        manifest=dict(schema=1,case=app,collections=collections,
            reference_results='reference; preserved for comparison only, never reused by analysis_demo',
            source_bundle_sha256=sha(bundle_path),preparation_job=os.environ['SLURM_JOB_ID'],
            symbol_dependencies=dependencies,post=str(post.relative_to(root)),
            relocation_note='Original ELF paths in raw libmaps must remain accessible with matching hashes; frozen backups are included.',
            files=[dict(path=str(path.relative_to(root)),bytes=path.stat().st_size,sha256=sha(path))
                   for path in sorted(root.rglob('*')) if path.is_file()])
        save(root/'manifest.json',manifest)
        validate(root,app)
        for path in root.rglob('*'):
            if path.is_file():path.chmod(path.stat().st_mode & ~0o222)
        for path in sorted((p for p in root.rglob('*') if p.is_dir()),reverse=True):path.chmod(0o555)
        root.chmod(0o555)
        packed=output/(app+'.tar.gz')
        with tarfile.open(packed,'w:gz',compresslevel=1) as archive:archive.add(root,arcname=app,recursive=True)
        index['cases'][app]=dict(archive=str(root),manifest_sha256=sha(root/'manifest.json'),
            tar=str(packed),tar_sha256=sha(packed),tar_bytes=packed.stat().st_size,
            files=len(manifest['files']),raw_bytes=sum(item['bytes'] for item in manifest['files']))
        save(output/'prepared-index.json',index)
        print('CASE_ARCHIVED',app,json.dumps(index['cases'][app]),flush=True)
    print('ACCEPTANCE_ARCHIVES_READY='+str(output/'prepared-index.json'),flush=True)
    return index
