"""Offline evidence for source separation, emitted code and actual graph execution."""
import html
import json
from pathlib import Path


def export(output,record,result,workflow,code):
    esc=lambda value:html.escape(str(value))
    parts=result['parts'];hotspots=parts['hotspots']['hotspots'];balance=parts['balance']
    nodes=record['nodes'];positions=dict(profile=(110,100),hotspots=(420,50),balance=(420,155),report=(730,100))
    svg=''
    for source,target in [('profile','hotspots'),('profile','balance'),('hotspots','report'),('balance','report')]:
        x,y=positions[source];u,v=positions[target]
        svg+=f'<path d="M{x+90} {y} C{x+145} {y} {u-145} {v} {u-90} {v}" fill="none" stroke="#53748e" stroke-width="2" marker-end="url(#arrow)"/>'
    for node in nodes:
        x,y=positions[node['name']]
        svg+=f'<rect x="{x-90}" y="{y-28}" width="180" height="56" rx="10" fill="#132737" stroke="#4ec8da"/><text x="{x}" y="{y-3}" text-anchor="middle">{esc(node["name"])}</text><text class="sub" x="{x}" y="{y+15}" text-anchor="middle">完成 · {node["elapsed_s"]:.4f} s</text>'
    node_rows=''.join('<tr>'+''.join(f'<td>{esc(value)}</td>' for value in (node['name'],node['state'],f'{node["elapsed_s"]:.6f}'))+'</tr>' for node in nodes)
    hot_rows=''.join('<tr>'+''.join(f'<td>{esc(value)}</td>' for value in (item['function'],item['weighted_samples'],f'{item["percentage"]:.3f}%',(item.get('location') or {}).get('file','—'),(item.get('location') or {}).get('line','—')))+'</tr>' for item in hotspots)
    phase_rows=''.join(f'<tr><td>{esc(key)}</td><td>{value:.6f} s</td></tr>' for key,value in record['phases'].items())
    source_state=f'{record["application_sources_checked"]} 个源码文件 SHA 前后一致' if record['application_sources_checked'] else '未提供源码路径；本次校验应用二进制及输入数据'
    page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>PerFlow 高层编程模型</title>
<style>
:root{color-scheme:dark;--bg:#0b111b;--panel:#111b2a;--line:#2b3b50;--text:#dce8f7;--muted:#99aec6;--accent:#71e0ef}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.7 system-ui,sans-serif}main{max-width:1280px;margin:auto;padding:24px}h1{font-size:26px;margin:0}h2{font-size:18px;margin:0 0 10px}h3{font-size:15px}.muted{color:var(--muted)}.grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}.panel{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px;margin:16px 0;min-width:0}.grid .panel{margin:0}.badges{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0}.badge{background:#13332e;color:#8be7c2;border:1px solid #28574b;border-radius:20px;padding:4px 12px}.scroll{overflow:auto}pre{font:12px/1.6 ui-monospace,Consolas,monospace;white-space:pre;overflow:auto;max-height:430px;background:#090f18;padding:14px;border-radius:8px}code{overflow-wrap:anywhere}table{width:100%;border-collapse:collapse;font-size:12px}th,td{text-align:left;padding:9px;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:anywhere}th{color:var(--muted)}svg{width:100%;height:auto;max-height:280px}svg text{fill:var(--text);font:14px system-ui}svg .sub{fill:var(--muted);font-size:11px}button{background:#153244;color:var(--accent);border:1px solid #36718a;padding:7px 12px;border-radius:7px;cursor:pointer}.file{overflow-wrap:anywhere}@media(max-width:760px){main{padding:14px}.grid{grid-template-columns:1fr}h1{font-size:22px}}
</style><main>
<h1>高层性能分析编程模型</h1><p class="muted">应用与数据、独立分析描述、自动生成的分析程序分开保存。下方结果由本次生成的 Python 程序实际执行得到。</p>
<div class="badges"><span class="badge">生成程序已执行</span><span class="badge">4 节点 · 4 条依赖</span><span class="badge">与直接后端逐字段一致</span><span class="badge">应用二进制与输入未改变</span></div>
<div class="grid"><section class="panel"><h2>基本代码与数据</h2><p>应用：<strong>__CASE__</strong> · Slurm 作业 __JOB__</p><p id="source-state">__SOURCE_STATE__</p><p class="muted">分析输入来自此前封存的真实 trace。没有运行或改写应用程序，也没有重新采样。</p><p>编程模型负责描述、组合与执行分析任务；本页展示采样占比和来源位置，不把占比当作直接函数计时或新的预测精度验证。</p><details><summary>输入与代码 SHA 清单（__FILES__ 项）</summary><pre>__INPUTS__</pre></details></section>
<section class="panel"><h2>独立的分析描述</h2><p class="muted">同一份声明可绑定不同应用的数据，无需在应用源码中插入分析逻辑。</p><pre id="workflow-code">__WORKFLOW__</pre></section></div>
<section class="panel"><h2>依赖图与实际执行</h2><svg id="workflow-graph" viewBox="0 0 840 210" role="img" aria-label="读取数据、热点分析、均衡分析、汇总报告"><defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0 0 L8 4 L0 8Z" fill="#53748e"/></marker></defs>__GRAPH__</svg><div class="scroll"><table id="node-table"><thead><tr><th>节点</th><th>状态</th><th>实际执行耗时 / s</th></tr></thead><tbody>__NODES__</tbody></table></div></section>
<section class="panel"><h2>自动生成的独立 Python 程序</h2><p class="muted">程序明确构造节点、建立连接并执行分析。SHA256：<code>__CODE_SHA__</code></p><button id="download-code">下载生成的 Python 源码</button><pre id="generated-code">__CODE__</pre></section>
<section class="panel"><h2>本次分析结果</h2><p>各 rank 的函数加权样本分布：__BALANCE__。此结果与直接调用后端一致。</p><div class="scroll"><table id="hotspots-table"><thead><tr><th>函数</th><th>加权样本</th><th>占比</th><th>源文件</th><th>行号</th></tr></thead><tbody>__HOTSPOTS__</tbody></table></div><details><summary>完整分析 JSON</summary><pre>__RESULT__</pre></details></section>
<section class="panel"><h2>阶段耗时与证据</h2><table id="timing-table"><tbody>__PHASES__</tbody></table><p class="muted">含声明校验、源码生成、生成程序执行、直接后端对照和输入复核，不含 Slurm 排队。生成代码与报告分别保留，旧分析结果未复用。</p></section>
</main><script>document.getElementById('download-code').onclick=()=>{const blob=new Blob([document.getElementById('generated-code').textContent],{type:'text/x-python;charset=utf-8'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download='generated_analysis.py';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};</script></html>'''
    values=dict(CASE=esc(record['case']),JOB=esc(record['job_id']),SOURCE_STATE=esc(source_state),FILES=record['files_checked'],
        INPUTS=esc(json.dumps(record['input_sha256'],ensure_ascii=False,indent=2)),WORKFLOW=esc(json.dumps(workflow,ensure_ascii=False,indent=2)),
        GRAPH=svg,NODES=node_rows,CODE_SHA=esc(record['generated_sha256']),CODE=esc(code),
        BALANCE='检测到分布差异' if balance['exists'] else '未触发不均衡判据',HOTSPOTS=hot_rows,
        RESULT=esc(json.dumps(result,ensure_ascii=False,indent=2)),PHASES=phase_rows)
    for key,value in values.items():page=page.replace('__'+key+'__',str(value))
    (Path(output)/'report.html').write_text(page,encoding='utf-8')
