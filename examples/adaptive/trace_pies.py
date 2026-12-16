"""Generate a standalone report for a completed trace_demo collection."""
import argparse
from collections import Counter
from html import escape
import json
import os
from pathlib import Path
import tempfile

from compare_traces import timer_profile
from perflow.analysis.profile import Symbolizer
from run_case import digest


def collection(arg):
    path = Path(arg)
    if path.is_dir():
        return path.resolve()
    if arg.isdecimal():
        matches = list(Path('results/adaptive/demo').glob('*/' + arg + '/summary.json'))
        if len(matches) == 1:
            return matches[0].parent.resolve()
    raise ValueError('请提供含 summary.json、fixed 和 adaptive 的采集结果目录')


def report(directory):
    summary = json.loads((directory / 'summary.json').read_text())
    config = summary['configuration']
    ranks = config['processes']
    binary = summary['binary']
    if digest(binary) != summary['binary_sha256']:
        raise ValueError('采集时的可执行文件校验失败，无法可靠解析函数名')
    records = {}
    times = {}
    shares = {}
    # The same inline PC must receive the same label in both profiles, even
    # when addr2line's inline name depends on the surrounding lookup batch.
    symbolizer = Symbolizer()
    for mode in ('fixed', 'adaptive'):
        samples = directory / mode / 'samples'
        totals = Counter()
        records[mode] = 0
        for start in range(0, ranks, 8):
            count = min(8, ranks - start)
            for rank in range(start, start + count):
                if not (samples / f'perflow_mpi_rank_{rank}.sampling.txt').is_file():
                    raise ValueError(f'{mode}: rank {rank} 缺少原始采样计数')
            profile = timer_profile(samples, binary, count, first_rank=start, symbolizer=symbolizer)
            totals.update(profile['functions'])
            records[mode] += profile['raw']
        weight = sum(totals.values())
        if not weight or not records[mode]:
            raise ValueError(f'{mode}: 空采样数据')
        shares[mode] = {name: 100 * value / weight for name, value in totals.items()}
        times[mode] = summary['runs'][mode]['application_s']
    names = shares['fixed'].keys() | shares['adaptive'].keys()
    rows = [(n, shares['fixed'].get(n, 0), shares['adaptive'].get(n, 0)) for n in names]
    rows.sort(key=lambda row: (-max(row[1:]), row[0]))
    tv = sum(abs(a-f) for _, f, a in rows) / 2
    baseline = summary['runs']['baseline']['application_s']
    fixed_cost, adaptive_cost = (100*(times[m]/baseline-1) for m in ('fixed','adaptive'))
    reduction = 100*(1-(records['adaptive']/times['adaptive'])/(records['fixed']/times['fixed']))
    colors = ['#406c9f','#d78b32','#348473','#a66189','#b65e4d','#58a1bb','#89963e','#84674b','#bac1c8']
    slices = rows[:8]
    if len(rows) > 8:
        slices.append(('其他函数',sum(r[1] for r in rows[8:]),sum(r[2] for r in rows[8:])))

    def pie(column, label):
        stops = []
        pos = 0
        for i,row in enumerate(slices):
            end = pos + row[column]
            stops.append(f'{colors[i]} {pos:.8f}% {end:.8f}%')
            pos = end
        return f'<figure><figcaption>{label}</figcaption><div class="pie" role="img" aria-label="{label}函数占比，数值见下表" style="background:conic-gradient({",".join(stops)})"></div></figure>'

    def table(items, legend):
        body = []
        for i,(name,f,a) in enumerate(items):
            dot = f'<i style="background:{colors[i]}"></i>' if legend else ''
            body.append(f'<tr><td>{dot}{escape(name)}</td><td>{f:.2f}%</td><td>{a:.2f}%</td><td>{a-f:+.2f}</td></tr>')
        return '<table><tr><th>函数</th><th>固定</th><th>自适应</th><th>差值（百分点）</th></tr>'+''.join(body)+'</table>'

    hz = int(summary['settings']['PERFLOW_SAMPLING_FREQ'])
    partial = [summary['runs'][m].get('truncated_snapshots', 0) for m in ('fixed', 'adaptive')]
    errors = [summary['runs'][m].get('unwind_errors', 0) for m in ('fixed', 'adaptive')]
    quality = (f'<p>固定 / 自适应：截断快照 {partial[0]} / {partial[1]}，'
               f'展开报错 {errors[0]} / {errors[1]}。这些样本按已解析的应用帧归属。</p>'
               if any(partial) or any(errors) else '')
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>采样对比 · {escape(directory.name)}</title><style>
*{{box-sizing:border-box}}body{{font:16px/1.6 system-ui,sans-serif;background:#f6f8fa;color:#263746;margin:0}}main{{max-width:1020px;margin:auto;padding:24px}}h1{{margin-bottom:0}}p,small{{color:#516473}}.metrics,.pies{{display:grid;gap:12px;grid-template-columns:repeat(3,1fr)}}article,section{{background:white;border:1px solid #dce3e8;border-radius:12px;padding:16px}}strong,small{{display:block}}strong{{font-size:1.45rem}}section{{margin-top:16px}}.pies{{grid-template-columns:1fr 1fr}}figure{{text-align:center;margin:8px}}.pie{{aspect-ratio:1;width:min(100%,225px);border-radius:50%;margin:12px auto}}table{{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:.92rem}}td,th{{text-align:right;padding:5px;border-bottom:1px solid #edf0f2}}td:first-child,th:first-child{{text-align:left;overflow-wrap:anywhere}}i{{display:inline-block;width:.8em;height:.8em;border-radius:2px;margin-right:.5em}}summary{{cursor:pointer;margin-top:16px}}@media(max-width:650px){{main{{padding:12px}}.metrics{{grid-template-columns:1fr}}}}
</style><main><h1>{escape(config['app'].upper())} 采样对比</h1>
<p>作业 {escape(directory.name)} · {config['nodes']} 节点 · {ranks} 进程 · 固定 {hz} Hz / 自适应 {hz} Hz 起步</p>
<div class="metrics"><article>函数开销占比差异（TV）<strong>{tv:.2f}%</strong><small>全部函数占比绝对差之和的一半</small></article>
<article>采样开销（应用区间）<strong>固定 {fixed_cost:.2f}%</strong><strong>自适应 {adaptive_cost:.2f}%</strong><small>共用无采样基线 {baseline:.3f} 秒</small></article>
<article>采样减少率（按时长校正）<strong>{reduction:.2f}%</strong><small>原始样本：固定 {records['fixed']:,}，自适应 {records['adaptive']:,}</small></article></div>
<section><div class="pies">{pie(1,'固定频率')}{pie(2,'自适应频率')}</div>
<p>按各 rank 的加权样本估计函数耗时占比，每份样本归入最内层可解析的应用函数。同一函数在两图中同色。</p>
{quality}{table(slices,True)}<details><summary>全部函数（{len(rows)}）</summary>{table(rows,False)}</details></section></main></html>"""


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('collection')
    args = parser.parse_args()
    if not os.environ.get('SLURM_JOB_ID'):
        parser.error('请通过 trace_pies.sbatch 提交分析')
    folder = collection(args.collection)
    html = report(folder)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf8', dir=folder, delete=False) as f:
        f.write(html)
    target = folder / 'sampling-pies.html'
    Path(f.name).replace(target)
    print(f'REPORT={target}', flush=True)
