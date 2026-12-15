#!/bin/bash
#SBATCH --job-name=pf-entry-check
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --mem=4G
#SBATCH --time=00:03:00
#SBATCH --output=adaptive-entry-check-%j.out
#SBATCH --error=adaptive-entry-check-%j.err
set -euo pipefail
root="${PERFLOW_REPO_ROOT:-$SLURM_SUBMIT_DIR}";scripts="$root/examples/adaptive"
source "$scripts/case_common.sh"
out="$root/results/adaptive/entry-check/$SLURM_JOB_ID";mkdir -p "$out"
python3 -m py_compile "$scripts/run_case.py" "$scripts/stage_case.py"
for file in "$scripts"/run_*.sbatch "$scripts/case_common.sh";do bash -n "$file";done
for case in lulesh-single amss-single lulesh-multi amss-multi;do
  python3 "$scripts/run_case.py" --root "$root" --case "$case" --plan > "$out/$case.json"
done
# Only metadata and planning checks. No MPI application or sampling run.
python3 - "$scripts" "$out" <<'PY'
import importlib.util,io,json,pathlib,sys,tarfile,tempfile
scripts=pathlib.Path(sys.argv[1]);out=pathlib.Path(sys.argv[2]);spec=importlib.util.spec_from_file_location('case_runner',scripts/'run_case.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
checks=[]
for case in module.CASES:
    entry=scripts/('run_'+case.replace('-','_')+'.sbatch');text=entry.read_text();configuration=module.CASES[case]
    assert '#SBATCH --exclusive' in text
    assert '#SBATCH --nodes='+str(configuration['nodes'])+'\n' in text
    assert '#SBATCH --ntasks='+str(configuration['processes'])+'\n' in text
    assert 'run_sampling_case '+case+'\n' in text
    checks.append(case)
with tempfile.TemporaryDirectory(prefix='archive-contract-',dir=out) as temporary:
    directory=pathlib.Path(temporary);archives=directory/'archives';archives.mkdir()
    for rank in (0,1):
        data=b'export';entry=tarfile.TarInfo(f'perflow_mpi_rank_{rank}.pflw');entry.size=len(data)
        with tarfile.open(archives/f'node{rank}.tar.gz','w:gz') as stream:stream.addfile(entry,io.BytesIO(data))
    distribution=module.unpack(archives,directory/'samples',2,['node0','node1'])
    assert distribution=={'node0':[0],'node1':[1]}
    try:module.unpack(archives,directory/'wrong-samples',3,['node0','node1'])
    except ValueError:pass
    else:raise AssertionError('Incomplete rank set accepted')
result=dict(passed=True,entries=checks,archive_distribution_check=True,incomplete_rank_rejected=True,workloads_executed=False)
(out/'checks.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result),flush=True)
PY
