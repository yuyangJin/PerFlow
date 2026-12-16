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

