"""Extract complete fixed/adaptive function shares from existing traces under Slurm."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'python'))
from compare_traces import timer_profile

VERSIONS=[
    dict(id='budget',label='① 原预算版',jobs=dict(lulesh=7613,amss=7614),audit=None,
         note='64样本窗口、2%成本预算；预算可将实际控制频率降到62.5Hz。'),
    dict(id='snapshot500',label='② 栈快照 / 地址区块 / 500Hz',jobs=dict(lulesh=7810,amss=7816),audit=7844,
         note='信号内保存栈，退出后展开；这一轮基本保持1000Hz，实际降频很少。'),
    dict(id='function500',label='③ 函数阶段 / 500Hz',jobs=dict(lulesh=7866,amss=7864),audit=7869,
         note='按ELF函数范围识别阶段，名义最低频率500Hz，无成本预算限频。'),
    dict(id='function125',label='④ 函数阶段 / 125Hz · 当前演示策略',jobs=dict(lulesh=7874,amss=7873),audit=7875,
         note='稳定8样本降频，熟悉阶段切换2样本升频；名义最低125Hz，无成本预算限频。'),
    dict(id='constant4',label='⑤ 恒定4ms / 即时升频候选',jobs=dict(lulesh=7897,amss=7896),audit=7898,
         note='每一级稳定4ms后降频；首次观测变化后恢复基频。'),
    dict(id='staged4',label='⑥ 分级4/8/16ms / 即时升频候选',jobs=dict(lulesh=7901,amss=7900),audit=7902,
         note='逐级增加稳定时长，首次观测变化后恢复基频；尚未成为演示入口默认值。'),
]


def load(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def save(path,value):Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository',type=Path,default=Path('/A/u/shuixr/PerFlow'))
    parser.add_argument('--revision-root',type=Path,default=Path('/A/u/shuixr/sampler-revision'))
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if not os.environ.get('SLURM_JOB_ID'):raise RuntimeError('Trace analysis requires Slurm')
    output=args.output.resolve()
    if output.exists():raise ValueError('Use a new output directory')
    output.mkdir(parents=True);cases=[]
    for version in VERSIONS:
        audit=load(args.revision_root/('period-audit-'+str(version['audit'])+'.json')) if version['audit'] else None
        for app,job in version['jobs'].items():
            if audit:
                source=Path(audit['cases'][app]['source']);expected=audit['cases'][app]['comparison']
                fixed_name,adaptive_name='fixed','adaptive'
            else:
                source=args.repository/'results/adaptive/comparison'/(app+'-single')/str(job)
                previous=load(source/'comparison.json');expected=previous['timer']
                fixed_name,adaptive_name='timer-fixed','timer-adaptive'
            protocol=load(source/'protocol.json');stored_runs=load(source/'runs.json');runs=stored_runs.get('runs',stored_runs)
            binary=Path(protocol['binary']);binary_sha=digest(binary)
            if binary_sha!=protocol['binary_sha256']:raise ValueError('Collected executable changed: '+str(binary))
            print('SHARE_EXTRACTION '+version['id']+' '+app+' '+str(job),flush=True)
            profiles={};evidence=[]
            for label,mode in [('fixed',fixed_name),('adaptive',adaptive_name)]:
                directory=source/mode/'samples'
                before={str(p):digest(p) for p in directory.iterdir() if p.suffix in ('.pflw','.libmap') or p.name.endswith('.sampling.txt')}
                profiles[label]=timer_profile(directory,str(binary),8)
                if before!={name:digest(name) for name in before}:raise ValueError('Input changed during share extraction')
                evidence.extend(dict(path=name,sha256=sha) for name,sha in before.items())
            fixed,adaptive=profiles['fixed'],profiles['adaptive']
            names=set(fixed['functions'])|set(adaptive['functions']);rows=[]
            for name in names:
                f=fixed['functions'][name];a=adaptive['functions'][name]
                fs=100*f/fixed['weighted'];ads=100*a/adaptive['weighted']
                rows.append(dict(function=name,fixed_weight=f,adaptive_weight=a,fixed_pct=fs,adaptive_pct=ads,
                    difference_pp=ads-fs,absolute_difference_pp=abs(ads-fs)))
            rows.sort(key=lambda r:(-max(r['fixed_pct'],r['adaptive_pct']),r['function']))
            tv=.5*sum(r['absolute_difference_pp'] for r in rows)
            if not math.isclose(tv,expected['function_distribution_tv_pct'],abs_tol=1e-8):
                raise ValueError('Full shares differ from original validated TV: '+str(tv))
            for mode in ('fixed','adaptive'):
                if not math.isclose(sum(r[mode+'_pct'] for r in rows),100.,abs_tol=1e-9):raise ValueError('Shares do not sum to100%')
            production=runs.get('production',runs[adaptive_name])
            cases.append(dict(id=version['id']+'-'+app,version=version['id'],app=app,collection_job=job,
                source=str(source),binary=str(binary),binary_sha256=binary_sha,rank_count=8,
                configuration=protocol['configuration'],diagnostic=bool(audit),tv_pct=tv,original_tv_pct=expected['function_distribution_tv_pct'],
                top10_overlap=expected['top10_overlap'],raw_rate_reduction_pct=expected['raw_sample_rate_reduction_pct'],
                functions=rows,fixed=dict(raw_samples=fixed['raw'],weighted_samples=fixed['weighted'],application_s=runs[fixed_name]['application_s']),
                adaptive=dict(raw_samples=adaptive['raw'],weighted_samples=adaptive['weighted'],application_s=runs[adaptive_name]['application_s']),
                production=dict(application_overhead_pct=production['application_overhead_pct'],launch_overhead_pct=production['launch_overhead_pct']),evidence=evidence))
    # Shared color identity for both pies and all versions. Major functions get
    # distinct muted colors; tail functions keep a deterministic fallback hue.
    scores={}
    for case in cases:
        for row in case['functions']:scores[row['function']]=max(scores.get(row['function'],0),row['fixed_pct'],row['adaptive_pct'])
    palette=['#4477AA','#EEAA33','#228877','#AA6699','#DD7766','#66AACC','#889944','#AA7744',
             '#5566AA','#CC7799','#55AA99','#999944','#8866AA','#BB6655','#77AADD','#667744']
    colors={name:(palette[i] if i<len(palette) else 'hsl('+str((i*137.508)%360)+',42%,52%)')
            for i,name in enumerate(sorted(scores,key=lambda n:(-scores[n],n)))}
    colors['[unresolved application]']='#94a3b8'
    result=dict(schema=1,job_id=os.environ['SLURM_JOB_ID'],versions=[{k:v for k,v in row.items() if k!='jobs'} for row in VERSIONS],
        cases=cases,colors=colors,all_functions_retained=True,source_sha256=digest(__file__),
        methodology='Exclusive innermost symbolized application function; all8 ranks; inverse-interval weighted samples. TV uses the complete union of functions.',
        notes=['Independent fixed/adaptive executions, not ground truth.','Pie slice area is weighted sample share, not directly timed function duration.',
               'Tail grouping can hide opposing differences; full TV is computed before grouping.','Production overheads and diagnostic distribution comparisons are separate runs.'])
    save(output/'shares.json',result)
    (output/'shares-data.js').write_text('window.PERFLOW_SHARES='+json.dumps(result,ensure_ascii=False,allow_nan=False).replace('<','\\u003c')+';\n',encoding='utf-8')
    for path in (Path(__file__).parent/'share_viewer').iterdir():
        if path.is_file():shutil.copyfile(path,output/path.name)
    save(output/'verification.json',dict(passed=True,cases=len(cases),all_functions=True,existing_tv_equal=True,
        new_application_runs=False,input_unchanged=True,job_id=os.environ['SLURM_JOB_ID']))
    print('SHARE_COMPARISON_READY='+str(output/'index.html'),flush=True)


if __name__=='__main__':main()
