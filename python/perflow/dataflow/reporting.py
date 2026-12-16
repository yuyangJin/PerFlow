"""Portable execution report, alongside the original detailed trace viewer."""
import html
import json
from pathlib import Path


def export_execution_report(output,graph,record,exported,source):
    output=Path(output);esc=lambda value:html.escape(str(value))
    plan=json.loads((Path(source).parent/'plan.json').read_text(encoding='utf-8'))
    operations={row['id']:row['operation'] for row in plan['nodes']}
    levels={}
    for name in plan['topological_order']:
        parents=[e['from'].split('.')[0] for e in plan['edges'] if e['to'].split('.')[0]==name]
        levels[name]=max((levels[p]+1 for p in parents),default=0)
    groups={}
    for name,level in levels.items():groups.setdefault(level,[]).append(name)
    positions={name:(level*260+20,index*90+20) for level,names in groups.items() for index,name in enumerate(names)}
    width=(max(levels.values())+1)*260;height=max(map(len,groups.values()))*90+25
    edges=[]
    for edge in plan['edges']:
        x,y=positions[edge['from'].split('.')[0]];tx,ty=positions[edge['to'].split('.')[0]]
        edges.append(f'<path d="M{x+220},{y+30} C{x+245},{y+30} {tx-25},{ty+30} {tx},{ty+30}"/>')
    boxes=[]
    for name,(x,y) in positions.items():
        boxes.append(f'<g class="dag-node"><rect x="{x}" y="{y}" width="220" height="62" rx="9"/><text x="{x+10}" y="{y+23}">{esc(name)}</text><text class="op" x="{x+10}" y="{y+44}">{esc(operations[name])}</text></g>')
    states=''.join(f'<tr><td>{esc(n["name"])}</td><td>{esc(operations[n["name"]])}</td><td>{esc(n["state"])}</td><td>{n["elapsed_s"]:.6f}</td></tr>' for n in record['nodes'])
    links=[]
    for node in graph.nodes:
        path=Path(getattr(node,'output','') or output/'no-evidence')/'report.html'
        if path.is_file() and path.resolve().is_relative_to(output.resolve()):
            links.append(f'<a href="{esc(path.relative_to(output).as_posix())}">打开调用树、均衡性、硬件与扩展性详细报告</a>')
    sections=[]
    for alias,report in exported.items():
        parts=report.get('parts',{alias:report}) if isinstance(report,dict) else {alias:report}
        for key,value in parts.items():
            if not isinstance(value,dict):continue
            rows=value.get('vertices')
            if rows is not None:
                table=''.join('<tr><td>'+esc(v['name'])+'</td><td>'+esc(v.get('processes'))+'</td><td>'+esc(v.get('mode'))+'</td><td>'+f'{v.get("self_pct",0):.4f}'+'</td><td>'+f'{v.get("total_pct",0):.4f}'+'</td><td>'+esc(round(v.get('balance',{}).get('cv_pct',0),4))+'</td><td>'+esc(v.get('location'))+'</td></tr>' for v in rows)
                sections.append(f'<section><h2>{esc(key)}</h2><p>{esc(value.get("measurement",""))}</p><div class="scroll"><table><thead><tr><th>函数</th><th>运行进程数</th><th>规模模式</th><th>自身样本 %</th><th>包含样本 %</th><th>CV %</th><th>源码位置</th></tr></thead><tbody>{table}</tbody></table></div></section>')
            else:
                sections.append(f'<section><h2>{esc(key)}</h2><p>{esc(value.get("kind",""))} · {esc(value.get("status",""))}</p><details><summary>查看分析数据</summary><pre>{esc(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False))}</pre></details></section>')
    code=Path(source).read_text(encoding='utf-8')
    document='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>PerFlow 高层分析工作流</title>
<style>body{overflow-wrap:anywhere;margin:0;background:#f1f5f8;color:#173146;font:15px/1.6 system-ui,sans-serif}main{max-width:1250px;margin:auto;padding:24px}section{background:white;border:1px solid #d9e3eb;border-radius:12px;padding:20px;margin:18px 0}h1{font-size:28px}h2{font-size:19px}a{color:#126e86;margin-right:20px}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#102c3e;color:#d7edf4;padding:18px;border-radius:8px;font:13px/1.5 monospace;max-height:650px;overflow:auto}table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;padding:9px;border-bottom:1px solid #dde5ec;vertical-align:top}.scroll{overflow:auto}svg{display:block}path{fill:none;stroke:#829bad;stroke-width:2}rect{fill:#e4f2f0;stroke:#328b81}text{fill:#153f49;font:14px system-ui}.op{font:12px monospace}.badge{color:#126b58;background:#e1f2e8;padding:5px 12px;border-radius:20px}@media(max-width:600px){main{padding:12px}section{padding:12px}}</style><main>'''
    document+=f'<h1>{esc(graph.name)}</h1><p><span class="badge">生成代码已实际执行</span> · {len(record["nodes"])} 个节点 · {record["edges"]} 条依赖 · {record["elapsed_s"]:.3f} 秒</p>'
    document+='<p>基础应用代码与分析代码分离；生成的分析代码读取已准备好的数据。应用运行与采集使用独立目录和记录。运行进程数表示被测应用的 MPI rank 数。</p>'
    document+='<section><h2>详细报告与可复现文件</h2>'+''.join(links)+'<p><a href="results.json">结果 JSON</a><a href="execution.json">节点耗时与执行记录</a><a href="../generated/generated_analysis.py" download>下载生成的 Python 分析代码</a></p></section>'
    document+=f'<section><h2>实际执行的分析依赖图</h2><div class="scroll"><svg id="workflow" width="{width}" height="{height}" viewBox="0 0 {width} {height}">{"".join(edges+boxes)}</svg></div></section>'
    document+='<section><h2>各环节开销</h2><div class="scroll"><table id="execution"><thead><tr><th>节点</th><th>操作</th><th>状态</th><th>耗时 / s</th></tr></thead><tbody>'+states+'</tbody></table></div></section>'
    document+=''.join(sections)+'<section><h2>自动生成的独立分析代码</h2><details open><summary>Python 源码</summary><pre id="generated-code">'+esc(code)+'</pre></details><p>SHA256: '+esc(record['generated_sha256'])+'</p></section></main></html>'
    (output/'report.html').write_text(document,encoding='utf-8')
