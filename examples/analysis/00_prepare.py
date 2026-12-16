"""Fetch pinned sources locally, or submit an offline build to Slurm."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

def submit(name, script, arguments, cores=16, tasks=1, job_script=None):
    logs = REPO / 'results/analysis/logs'
    logs.mkdir(parents=True, exist_ok=True)
    command = ['sbatch', '--parsable', '--job-name=' + name, '--cpus-per-task=' + str(cores),
               '--ntasks=' + str(tasks), '--output=' + str(logs / (name + '-%j.out')),
               '--error=' + str(logs / (name + '-%j.err')), str(job_script or HERE / 'job.sbatch'), str(script), *map(str, arguments)]
    job = subprocess.check_output(command, cwd=REPO, text=True).strip().split(';')[0]
    print('SLURM_JOB_ID=' + job)
    print('LOG=' + str(logs / (name + '-' + job + '.out')))
    return job

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--download-only', action='store_true')
    parser.add_argument('--source-cache', type=Path, required=True)
    parser.add_argument('--deps', type=Path)
    parser.add_argument('--lulesh-source', type=Path)
    parser.add_argument('--amss-binary', type=Path)
    args = parser.parse_args()
    if args.download_only:
        args.source_cache.mkdir(parents=True, exist_ok=True)
        lock = json.loads((HERE / 'sources.lock.json').read_text())
        for item in lock['sources']:
            target = args.source_cache / (item['app'] + '.tar.gz')
            if not target.exists():
                print('DOWNLOAD', item['app'], item['url'], flush=True)
                temporary = target.with_suffix('.partial')
                with urllib.request.urlopen(item['url'], timeout=120) as response, temporary.open('wb') as stream:
                    while chunk := response.read(1024 * 1024):
                        stream.write(chunk)
                temporary.replace(target)
            if hashlib.sha256(target.read_bytes()).hexdigest() != item['sha256']:
                raise ValueError('Archive checksum mismatch: ' + str(target))
            print('SOURCE_VERIFIED', item['app'], item['commit'], flush=True)
        return
    values = []
    for name in ('source_cache', 'deps', 'lulesh_source', 'amss_binary'):
        value = getattr(args, name)
        if value is None:
            parser.error('--' + name.replace('_', '-') + ' is required for the offline build')
        values += ['--' + name.replace('_', '-'), str(value.resolve())]
    submit('analysis-build', HERE / 'build.py', values)

if __name__ == '__main__':
    main()
