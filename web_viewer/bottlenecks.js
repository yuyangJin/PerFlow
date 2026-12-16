/* Copyright 2026 PerFlow Authors. SPDX-License-Identifier: Apache-2.0 */
'use strict';
(() => {
const $=id=>document.getElementById(id);
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num=(value,d=2)=>Number.isFinite(value)?value.toFixed(d):'—';
const pct=value=>Number.isFinite(value)?num(100*value,1)+'%':'—';
const name=value=>({lulesh:'LULESH',amss:'AMSS-NCKU',hpcg:'HPCG',lammps:'LAMMPS',sweep3d:'Sweep3D'}[value]||value);
let reports=[],current=null,point=null,selected=null,opened=new Set(),indices=new Map();
const palette={compute:'#356fa4',mpi:'#cb9250',observer:'#aab6c2',green:'#548377',purple:'#8773a4'};
function table(id,heads,rows){$(id).innerHTML='<thead><tr>'+heads.map(h=>'<th>'+esc(h)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map((cell,i)=>'<td'+(i?' class="number"':'')+'>'+esc(cell)+'</td>').join('')+'</tr>').join('')+'</tbody>';}
function svg(host,body,width=560,height=235){$(host).innerHTML=`<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(host)}">${body}</svg>`;}
function plot(host,labels,series,unit='',reference=null){
 const w=560,h=235,l=48,r=16,t=18,b=34,values=series.flatMap(s=>s.values).filter(Number.isFinite);
 if(Number.isFinite(reference))values.push(reference);
 const maximum=Math.max(...values,0.0001)*1.14;
 const x=i=>l+(labels.length<2?(w-l-r)/2:i*(w-l-r)/(labels.length-1));
 const y=v=>h-b-v/maximum*(h-t-b);
 let body='';
 for(let i=0;i<5;i++){const value=maximum*i/4;body+=`<line class="grid" x1="${l}" x2="${w-r}" y1="${y(value)}" y2="${y(value)}"/><text x="${l-7}" y="${y(value)+4}" text-anchor="end">${esc(num(value,maximum<1?3:1))}</text>`;}
 labels.forEach((label,i)=>{body+=`<text x="${x(i)}" y="${h-12}" text-anchor="middle">${esc(label)}</text>`;});
 if(Number.isFinite(reference))body+=`<line x1="${l}" x2="${w-r}" y1="${y(reference)}" y2="${y(reference)}" stroke="${palette.green}" stroke-dasharray="5 4"><title>计算对照 ${esc(num(reference,3))}</title></line>`;
 for(const s of series){let previous=null;s.values.forEach((value,i)=>{if(!Number.isFinite(value)){previous=null;return;}const p=[x(i),y(value)];if(previous)body+=`<line x1="${previous[0]}" y1="${previous[1]}" x2="${p[0]}" y2="${p[1]}" stroke="${s.color}" stroke-width="2.3" ${s.dashed?'stroke-dasharray="5 5"':''}/>`;body+=`<circle cx="${p[0]}" cy="${p[1]}" r="3.5" fill="${s.color}"><title>${esc(s.label)} · ${esc(labels[i])}: ${esc(num(value,4))}${esc(unit)}</title></circle>`;previous=p;});}
 body+=`<text x="${l}" y="11">${esc(unit)}</text>`;
 svg(host,body);
}
function ranks(){
 const values=point.metrics?.ranks||[];
 if(!values.length){
  $('rank-title').textContent='各 rank 采样分布';$('rank-scope').textContent='已有 trace · 加权样本数';$('rank-legend').hidden=true;
  $('rank-note').textContent='每根柱表示一个 rank 的加权样本数量，不能直接当作运行耗时或计算工作量。';
  const rows=point.trace_ranks||[],w=560,h=235,l=48,b=34,t=18,max=Math.max(...rows.map(r=>r.weighted_samples),1)*1.1;
  const slot=(w-l-16)/Math.max(rows.length,1);let body='';
  for(let i=0;i<5;i++){const value=max*i/4,y=h-b-value/max*(h-t-b);body+=`<line class="grid" x1="${l}" x2="544" y1="${y}" y2="${y}"/><text x="${l-7}" y="${y+4}" text-anchor="end">${num(value,0)}</text>`;}
  rows.forEach((row,i)=>{const height=row.weighted_samples/max*(h-t-b);body+=`<rect x="${l+(i+.15)*slot}" y="${h-b-height}" width="${slot*.7}" height="${height}" fill="${palette.compute}"><title>rank ${row.rank}: ${row.weighted_samples} 个加权样本 · ${row.stacks} 种栈</title></rect><text x="${l+(i+.5)*slot}" y="${h-12}" text-anchor="middle">${row.rank}</text>`;});
  body+='<text x="48" y="11">加权样本数</text>';svg('rank-chart',body);return;
 }
 $('rank-title').textContent='各 rank 计算 / MPI 时间';$('rank-scope').textContent='MPI_Init 返回 → MPI_Finalize 入口';$('rank-legend').hidden=false;
 $('rank-note').textContent='展示第 1 次采集的完整 rank 数据。计算区间指已包装 MPI 调用之外的区间，可能包含 I/O 和运行库调用。';
 const w=560,h=235,l=44,r=10,b=33,t=16,max=Math.max(...values.map(v=>v.region_s))*1.1;
 const slot=(w-l-r)/values.length,bw=Math.max(2,slot*.72);let body='';
 for(let i=0;i<5;i++){const val=max*i/4,y=h-b-val/max*(h-t-b);body+=`<line class="grid" x1="${l}" x2="${w-r}" y1="${y}" y2="${y}"/><text x="${l-7}" y="${y+4}" text-anchor="end">${num(val,1)}</text>`;}
 values.forEach((v,i)=>{let base=h-b;for(const [field,color,label] of [['compute_s',palette.compute,'计算'],['mpi_s',palette.mpi,'MPI'],['observer_s',palette.observer,'观察器']]){const height=v[field]/max*(h-t-b);body+=`<rect x="${l+i*slot+(slot-bw)/2}" y="${base-height}" width="${bw}" height="${height}" fill="${color}"><title>rank ${v.rank} · ${label}: ${num(v[field],6)} s · ${esc(v.host)} CPU ${v.cpu}</title></rect>`;base-=height;}if(values.length<=16||i%2===0)body+=`<text x="${l+(i+.5)*slot}" y="${h-13}" text-anchor="middle">${v.rank}</text>`;});
 body+='<text x="44" y="11">秒</text>';svg('rank-chart',body);
}
function indexTree(root){
 const map=new Map();
 function walk(node,tokens,depth){const here=[...tokens,[node.name,node.library]];const key=JSON.stringify(here);const record={node,key,depth,tokens:here};map.set(key,record);for(const child of node.children||[])walk(child,here,depth+1);}
 if(root)walk(root,[],0);return map;
}
function updateTrend(){
 const points=current.scaling.points,labels=points.map(p=>'P'+p.processes);
 if(selected){
  const mode=$('function-mode').value,values=current.scales.map(scale=>{const match=indices.get(scale.processes)?.get(selected.key);return match&&scale.calltree?.total_samples>0?100*match.node[mode+'_samples']/scale.calltree.total_samples:null;});
  $('trend-title').textContent=selected.name;$('reset-function').hidden=false;
  plot('scaling-chart',labels,[{values,label:mode==='self'?'自身采样占比':'含子调用采样占比',color:palette.compute}],'%');
  $('trend-note').textContent='所选完整调用路径 · '+(mode==='self'?'自身':'含子调用')+' '+(current.sample_unit||'CPU 周期')+'占比。未观测的节点留空；这里不把采样占比换算成函数实测秒数。';
  table('scaling-table',['规模','采样占比','采样口径'],labels.map((p,i)=>[p,Number.isFinite(values[i])?num(values[i],3)+'%':'未观测',mode==='self'?'自身':'含子调用']));
 }else if(current.scaling.available===false){
  $('trend-title').textContent='热点调用路径';$('reset-function').hidden=true;
  const all=[...(indices.get(point.processes)?.values()||[])],top=all.filter(r=>r.node.self_samples>0).sort((a,b)=>b.node.self_samples-a.node.self_samples).slice(0,8);
  const values=top.map(r=>100*r.node.self_samples/point.calltree.total_samples),max=Math.max(...values,1)*1.1,w=560,h=250,left=220,row=26;
  let body='';top.forEach((record,i)=>{const value=values[i],y=16+i*row,label=record.node.name.length>31?record.node.name.slice(0,30)+'…':record.node.name;body+=`<text x="${left-8}" y="${y+12}" text-anchor="end"><title>${esc(record.node.name)}</title>${esc(label)}</text><rect x="${left}" y="${y}" width="${value/max*270}" height="17" rx="2" fill="${palette.compute}"><title>${esc(record.node.name)}: ${num(value,3)}%</title></rect><text x="${left+value/max*270+6}" y="${y+12}">${num(value,1)}%</text>`;});svg('scaling-chart',body,w,h);
  $('trend-note').textContent='按完整调用路径的自身加权样本占比排序。点击下方调用树，可查看自身 / 含子调用占比。可扩展性：'+current.scaling.reason;
  table('scaling-table',['调用路径','自身样本','自身占比'],top.slice(0,5).map((r,i)=>[r.node.name,r.node.self_samples,num(values[i],3)+'%']));
 }else{
  $('trend-title').textContent='全程序扩展趋势';$('reset-function').hidden=true;
  plot('scaling-chart',labels,[{values:points.map(p=>p.baseline_s),label:'无采样器基线',color:palette.compute},{values:points.map(p=>p.ideal_s),label:'理想扩展',color:palette.green,dashed:true}],'秒');
  $('trend-note').textContent=(current.scaling.mode==='weak'?'弱扩展：每进程问题规模固定。':'强扩展：全局问题规模固定。')+'蓝线为无采样器基线，虚线为首规模基准的理想时间。';
  table('scaling-table',['规模','基线 / s','重复范围 / s','效率'],points.map(p=>['P'+p.processes,num(p.baseline_s,4),p.baseline_range_s.map(v=>num(v,4)).join(' – '),pct(p.efficiency)]));
 }
 renderTree();
}
function renderTree(){
 const map=indices.get(point.processes),mode=$('function-mode').value;if(!map){$('function-tree').innerHTML='<tbody><tr><td>旧报告缺少内嵌调用树，请重新生成报告。</td></tr></tbody>';return;}
 let rows='';
 for(const [key,record] of map){const {node,depth,tokens}=record;let visible=true;for(let i=1;i<tokens.length;i++)if(!opened.has(JSON.stringify(tokens.slice(0,i)))){visible=false;break;}if(!visible)continue;
  const has=(node.children||[]).length>0,location=node.file?node.file+(node.line?':'+node.line:''):node.library;
  rows+=`<tr class="tree-row ${selected?.key===key?'selected':''}" data-key="${esc(key)}"><td style="padding-left:${10+depth*16}px"><button class="tree-toggle" aria-label="${opened.has(key)?'折叠':'展开'}" ${has?'':'disabled'}>${has?(opened.has(key)?'▾':'▸'):'·'}</button><span class="name" title="${esc(node.name)}">${esc(node.name)}</span><span class="location" title="${esc(location)}">${esc(location)}</span></td><td class="number">${esc(num(100*node[mode+'_samples']/point.calltree.total_samples,3))}%</td><td class="number">${esc(node.self_samples)}</td><td class="number">${esc(node.total_samples)}</td></tr>`;
 }
 $('function-tree').innerHTML='<thead><tr><th>完整调用路径</th><th>所选口径占比</th><th>自身样本</th><th>含子调用样本</th></tr></thead><tbody>'+rows+'</tbody>';
 $('function-tree').querySelectorAll('tbody tr').forEach(row=>{row.onclick=event=>{const record=map.get(row.dataset.key);if(event.target.closest('.tree-toggle')){if(opened.has(record.key))opened.delete(record.key);else opened.add(record.key);renderTree();return;}selected={key:record.key,name:record.node.name};updateTrend();};});
}
function render(){
 point=current.scales.find(p=>p.processes===Number($('scale').value))||current.scales[0];
 const raw=current.input_kind==='raw_trace';
 $('title').textContent=name(current.application);$('subtitle').textContent=`${raw?'已有 trace 分析':current.protocol.scaling==='weak'?'弱扩展':'强扩展'} · ${current.protocol.scales.join(' / ')} 进程 · ${raw?'输入只读':`每规模 ${current.protocol.repetitions} 轮`} · ${raw?'分析作业 '+current.analysis_job:'作业 '+current.collection_job}`;
 const baseline=current.scaling.points.find(p=>p.processes===point.processes),metrics=point.metrics||{};
 const stats=raw&&!point.metrics?[
  ['进程数',String(point.processes),'完整 rank 集合'],['加权样本数',String(point.calltree.total_samples),'本次输入 trace'],
  ['调用树节点数',String(indices.get(point.processes)?.size||0),'支持逐层展开与函数选择'],
  ['显著采样占比差异',String(point.sample_balance_analysis?.entries.filter(r=>r.detected).length||0)+' 条','按 rank 归一化；不是直接耗时']
 ]:[raw?['加权样本数',String(point.calltree.total_samples),'本次输入 trace']:['无采样器基线',num(baseline.baseline_s,3)+' s','当前规模重复均值'],['并行效率',pct(baseline.efficiency),current.scaling.available===false?'缺少可比多规模和基线':'相对 P'+current.scaling.base_processes],['MPI 调用占比',pct(metrics.mpi_fraction),point.metrics?'含依赖等待，计数数据':'缺少 MPI 直接计时'],['计算耗时 CV',pct(metrics.compute_cv),point.metrics?'进程均衡性':'缺少计算区间计时']];
 $('hardware-table').closest('.panel').hidden=raw&&!point.metrics;
 $('mpi-table').closest('.panel').hidden=raw&&!point.metrics;
 $('overhead-table').closest('.panel').hidden=raw&&!current.overheads.length;
 $('stats').innerHTML=stats.map(([label,value,note])=>`<div class="stat"><small>${esc(label)}</small><strong>${esc(value)}</strong><span>${esc(note)}</span></div>`).join('');
 const statuses={detected:'检测到',not_detected:'未触发判据',candidate:'硬件压力候选',insufficient_evidence:'证据不足'};
 const diagnoses=[...point.diagnoses,{kind:'scaling',status:current.scaling.available===false?'insufficient_evidence':current.scaling.exists?'detected':'not_detected',title:'可扩展性',evidence:{efficiency:current.scaling.points.at(-1).efficiency},limitation:current.scaling.available===false?current.scaling.reason:'依据无采样器基线与明确的强 / 弱扩展配置。',suggestion:'结合多规模数据、函数采样占比、MPI 时间与计算工作量定位增长来源。'}];
 $('diagnoses').innerHTML=diagnoses.map(d=>`<article class="diagnosis ${esc(d.status)}"><h3>${esc(d.title)}</h3><span class="badge">${esc(statuses[d.status]||d.status)}</span><p>${esc(d.limitation)}</p><details><summary>判据与建议</summary><p>${esc(JSON.stringify(d.evidence))}</p><p>${esc(d.suggestion)}</p></details></article>`).join('');
 ranks();
 const rr=metrics.ranks||[];
 if(rr.length){
  plot('ipc-chart',rr.map(r=>r.rank),[{values:rr.map(r=>r.ipc),label:'IPC',color:palette.compute}],'指令 / 周期',current.calibration?.compute.ipc);
  plot('mpki-chart',rr.map(r=>r.rank),[{values:rr.map(r=>r.cache_mpki),label:'MPKI',color:palette.purple}],'未命中 / 千指令',current.calibration?.compute.cache_mpki);
 }else{
  $('ipc-chart').innerHTML='<p class="note">未导入 instructions / cycles 计数。</p>';
  $('mpki-chart').innerHTML='<p class="note">未导入 cache-misses 计数。</p>';
 }
 $('hardware-note').textContent=(raw?'PMU 数据来自显式导入的独立伴随目录。':'各 rank 为第 1 轮；诊断汇总使用全部重复。')+(current.calibration?`虚线为同平台计算对照（作业 ${current.calibration.job_id}）。`:'当前报告缺少同平台对照。')+'通用 cache-misses 不直接代表某一缓存层级，也不能单独证明内存带宽饱和。';
 table('hardware-table',['Rank','CPU','IPC','MPKI','指令 / 10⁹','计算 / s','MPI / s','PMU 有效覆盖'],rr.map(r=>[r.rank,r.cpu,num(r.ipc,3),num(r.cache_mpki,3),num(r.instructions/1e9,3),num(r.compute_s,4),num(r.mpi_s,4),pct(r.coverage)]));
 table('mpi-table',['MPI 函数','调用数','逻辑 payload / MiB','调用累计 / s'],point.mpi_functions.map(r=>[r.function,r.calls,num(r.bytes/1048576,3),num(r.mpi_s,4)]));
 table('overhead-table',['重复','采集方式','应用耗时基线 → 采集 / s','应用区间开销','含启动与退出'],current.overheads.filter(r=>r.processes===point.processes).map(r=>[r.repetition,r.mode==='counter'?'PMU / MPI 计数':'CPU 周期调用栈',num(r.baseline_application_s,4)+' → '+num(r.measured_application_s,4),Number.isFinite(r.application_overhead_pct)?num(r.application_overhead_pct,2)+'%':'无独立应用计时',num(r.launch_overhead_pct,2)+'%']));
 if(!current.overheads.length)$('overhead-table').innerHTML='<tbody><tr><td>缺少配对的无采样器基线与采集耗时，本次不计算采集开销。</td></tr></tbody>';
 $('provenance').innerHTML=[['采集作业',current.collection_job],['后处理作业',current.analysis_job],['原始目录',current.collected_directory],['PMU 对照作业',current.calibration?.job_id||'未导入'],['二进制 SHA256',current.source_manifest.binaries[current.application]?.sha256||'原始 trace 未提供'],['原始证据文件',current.evidence.length+' 个（完整校验清单见下）']].map(([k,v])=>`<div><span class="note">${esc(k)}</span><br>${esc(v)}</div>`).join('');
 $('notes').innerHTML=current.measurement_notes.map(v=>'<li>'+esc(v)+'</li>').join('');
 $('evidence').innerHTML='<table><thead><tr><th>原始文件</th><th>SHA256</th></tr></thead><tbody>'+current.evidence.map(v=>`<tr><td>${esc(v.path)}</td><td>${esc(v.sha256)}</td></tr>`).join('')+'</tbody></table>';
 updateTrend();
}
function choose(app){current=reports.find(r=>r.application===app)||reports[0];selected=null;opened=new Set();indices=new Map(current.scales.map(p=>[p.processes,indexTree(p.calltree)]));for(const map of indices.values()){const root=map.keys().next().value;if(root)opened.add(root);}
 if(current.input_kind==='raw_trace')for(const map of indices.values()){
  const top=[...map.values()].filter(r=>r.node.self_samples>0).sort((a,b)=>b.node.self_samples-a.node.self_samples).slice(0,8);
  for(const record of top)for(let i=1;i<record.tokens.length;i++)opened.add(JSON.stringify(record.tokens.slice(0,i)));
 }
 $('applications').querySelectorAll('button').forEach(button=>button.classList.toggle('active',button.dataset.app===current.application));
 $('scale').innerHTML=current.scales.map(p=>`<option value="${p.processes}">P${p.processes}</option>`).join('');$('content').hidden=false;render();}
function validate(report){if(report.schema!==1||!report.application||!Array.isArray(report.scales)||!report.scales.length||!Array.isArray(report.evidence)||!report.scaling?.points?.length)throw new Error('不是受支持的瓶颈分析报告。请导入 02_report.py 导出的 JSON。');}
function load(value){const incoming=value.applications||[value];if(!Array.isArray(incoming)||!incoming.length)throw new Error('报告中没有应用。');incoming.forEach(validate);reports=incoming;
 $('applications').innerHTML=reports.map(r=>`<button data-app="${esc(r.application)}">${esc(name(r.application))}<small>${esc(r.protocol.scales.join(' / '))} 进程 · 实测</small></button>`).join('');
 $('applications').querySelectorAll('button').forEach(button=>button.onclick=()=>choose(button.dataset.app));$('coverage').textContent=`已导入 ${reports.length} 个应用报告。各项分析依据实际输入提供的证据展示，缺少的指标明确标记。`;$('status').textContent='';$('status').className='';choose(reports[0].application);}
function error(exception){$('status').textContent=exception.message;$('status').className='error';}
window.PerFlowBottlenecks={load,get reports(){return reports;},get current(){return current;},get selected(){return selected;}};
 $('file').onchange=async event=>{try{load(JSON.parse(await event.target.files[0].text()));}catch(e){error(e);}};
 $('scale').onchange=render;$('function-mode').onchange=updateTrend;$('reset-function').onclick=()=>{selected=null;updateTrend();};
 $('expand-tree').onclick=()=>{for(const key of indices.get(point.processes).keys())opened.add(key);renderTree();};
 $('collapse-tree').onclick=()=>{opened.clear();const key=indices.get(point.processes).keys().next().value;if(key)opened.add(key);renderTree();};
 $('export-report').onclick=()=>{const url=URL.createObjectURL(new Blob([JSON.stringify(current,null,2)],{type:'application/json'})),a=document.createElement('a');a.href=url;a.download=current.application+'-bottlenecks.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),5000);};
 if(window.PERFLOW_BOTTLENECKS_DATA){try{load(window.PERFLOW_BOTTLENECKS_DATA);}catch(e){error(e);}}
 else if(location.protocol!=='file:')fetch('bottlenecks.json').then(r=>{if(!r.ok)throw new Error('请选择瓶颈分析报告 JSON。');return r.json();}).then(load).catch(error);
})();
