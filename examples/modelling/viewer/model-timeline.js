'use strict';
const $=id=>document.getElementById(id), canvas=$('mt-canvas'), overview=$('mt-overview');
let data=null, tracks=[], view={start:0,end:1}, duration=1, selection=null, busy=false, paintPending=false, geometry={left:143,row:28,top:27,width:1000}, drag=null, lastSearch='';
const uidIndex=new Map(), nodeIndex=new Map();
const computeColors=['#B6D0EB','#8FB5DD','#D5E3F1','#A3C2E2'];
const mpiColors={
  '消息交换':'#E8B49E','集合通信':'#E1C55A','Halo 通信':'#B69DD1',MPI_Recv:'#DDA480',MPI_Send:'#E7A68C',MPI_Irecv:'#F0C399',MPI_Isend:'#E8B49E',
  MPI_Waitall:'#B69DD1',MPI_Wait:'#D3C0E5',
  MPI_Allreduce:'#E1C55A',MPI_Reduce:'#DCAA54',MPI_Bcast:'#9CBF83',MPI_Barrier:'#B5BEC9'
};
const escapeHtml=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const seconds=n=>Number.isFinite(n)?`${n.toFixed(n<10?3:2)} s`:'未记录';
const milliseconds=n=>Number.isFinite(n)?`${(n*1000).toFixed(3)} ms`:'未记录';
const pct=n=>Number.isFinite(n)?`${n>=0?'+':''}${n.toFixed(2)}%`:'未记录';
function status(s,error=false){$('mt-status').textContent=s;$('mt-status').classList.toggle('error',error);}
function identity(r){return data.labels[r[2]].key;}
function color(r){
  const label=data.labels[r[2]];
  if(label.category==='transfer')return '#67B2A4';
  if(label.category==='compute'||label.category==='sample'){
    let key=label.key;
    if(label.category==='sample'){
      if(/^(libmpi|libuc[pst]|mca_|libopen-pal)/.test(key))return '#E8B49E';
      if(!key.endsWith('_'))return '#B5BEC9';
      key='compute:'+key.replace(/_+$/,'');
    }
    let hash=2166136261;
    for(const c of key)hash=Math.imul(hash^c.charCodeAt(0),16777619);
    return computeColors[(hash>>>0)%computeColors.length];
  }
  return mpiColors[label.key]||'#C5CCD6';
}
function uid(rank,r){return `${rank}:${r[3]}:${data.labels[r[2]].category}`;}
function currentMeasurement(){return data.measurements.find(m=>m.repetition===Number($('mt-repetition')?.value))||data.measurements[0];}
function validPayload(d){
  if(d.format!=='perflow-model-timeline-v1'||!d.labels?.length||!d.measurements?.length||!d.prediction?.tracks?.length)throw Error('不是 PerFlow 建模 Timeline 文件');
  if(typeof d.application!=='string'||!Number.isInteger(d.processes)||!Array.isArray(d.displayed_ranks)||!Array.isArray(d.costs?.model_timing)||!Number.isFinite(d.model?.official_metrics?.program)||!Number.isFinite(d.prediction.program_s))throw Error('对照文件缺少配置或计时元数据');
  for(const m of d.measurements)if(!Number.isFinite(m.baseline?.application_s)||!Number.isFinite(m.trace?.application_s)||!m.overhead||!m.tracks?.length)throw Error('实测配置或配对计时不完整');
  for(const t of [...d.prediction.tracks,...d.prediction.transfers,...d.measurements.flatMap(m=>m.tracks)]){let before=-Infinity;for(const r of t.records){if(!Number.isFinite(r[0])||!Number.isFinite(r[1])||r[1]<r[0]||r[0]<before||!d.labels[r[2]])throw Error('区段时间或标签无效');before=r[0];}}
}
async function sha(bytes){return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('');}
async function decode(bytes,gzip){if(gzip){if(!globalThis.DecompressionStream)throw Error('请使用较新的 Chrome / Edge');bytes=await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();}return JSON.parse(new TextDecoder().decode(bytes));}
async function loadDemo(){
  if(busy)return;busy=true;$('mt-case').disabled=true;if($('mt-load'))$('mt-load').disabled=true;status('正在核对文件并读取实测与预测区段…');
  try{
    const entry=window.PERFLOW_MODEL_TIMELINE_DEMOS?.[$('mt-case').value];
    if(!entry)throw Error('此应用的真实导出文件尚未就绪');
    const bytes=Uint8Array.from(atob(entry.data),c=>c.charCodeAt(0));
    if(await sha(bytes)!==entry.sha256)throw Error('内置对照文件 SHA256 不符');
    const next=await decode(bytes,true);validPayload(next);next.costs.export_measurement=entry.metrics;
    if(entry.timing_files?.length){
      next.costs.model_timing=[];next.costs.timing_sources=[];
      for(const f of entry.timing_files){
        const raw=Uint8Array.from(atob(f.data),c=>c.charCodeAt(0));
        if(await sha(raw)!==f.sha256)throw Error('建模计时证据 SHA256 不符');
        next.costs.model_timing.push(...JSON.parse(new TextDecoder().decode(raw)));
        next.costs.timing_sources.push({name:f.name,sha256:f.sha256});
      }
    }
    next.bundle_sha256=entry.sha256;install(next);
    status(`已载入 ${data.application}：实测 ${data.measurements.length} 组、冻结模型的一条完整预测轨迹。实测侧使用累计分段轴，详见读图说明。`);
  }catch(e){status('载入失败：'+e.message,true);}
  finally{busy=false;$('mt-case').disabled=false;if($('mt-load'))$('mt-load').disabled=false;}
}
function install(next){data=next;if(data.measurement_axis){for(const id of ['mt-transfers','mt-links','mt-waits','mt-critical'])$(id).parentElement.hidden=true;}$('mt-repetition')?.replaceChildren(...data.measurements.map(m=>new Option(`第 ${m.repetition} 组`,m.repetition)));$('mt-rank').replaceChildren(new Option(`全部已导出 rank（${data.displayed_ranks.length}/${data.processes}）`,'all'),...data.displayed_ranks.map(r=>new Option(`rank ${r}`,r)));selection=null;rebuild(true);if($('mt-provenance'))$('mt-provenance').textContent=JSON.stringify({application:data.application,processes:data.processes,displayed_ranks:data.displayed_ranks,steps:data.steps,model:data.model,costs:data.costs,source_files:data.sources,limitations:data.limitations,bundle_sha256:data.bundle_sha256},null,2);}
function rebuild(fit=false){
  if(!data)return;tracks=[];uidIndex.clear();nodeIndex.clear();const measured=currentMeasurement(),rank=$('mt-rank').value;
  for(const [slot,source] of [['measured',measured.tracks],['predicted',data.prediction.tracks]])for(const t of source){const row={...t,slot,lane:'thread'};for(const r of row.records){uidIndex.set(slot+':'+uid(t.rank,r),{track:row,record:r});if(slot==='predicted'&&r[9]!==null)nodeIndex.set(r[9],{track:row,record:r});}if(rank==='all'||Number(rank)===t.rank)tracks.push(row);}
  for(const t of data.prediction.transfers){const row={...t,slot:'predicted',lane:'transfer'};for(const r of row.records)nodeIndex.set(r[9],{track:row,record:r});if($('mt-transfers').checked&&(rank==='all'||Number(rank)===t.rank))tracks.push(row);}
  for(const t of tracks){let end=0;t.prefixEnd=t.records.map(r=>end=Math.max(end,r[1]));}
  duration=Math.max(data.prediction.program_s,...data.prediction.tracks.flatMap(t=>[t.records.at(-1)?.[1]||0]),...measured.tracks.flatMap(t=>[t.records.at(-1)?.[1]||0]),.001);
  if(fit)view={start:0,end:duration};renderCosts();renderLegend();updateDetail();window.renderModelRankErrors?.(data,measured,rank);schedule();
}
window.selectModelErrorRank=rank=>{if(!data)return;$('mt-rank').value=String(rank);selection=null;rebuild();canvas.scrollIntoView({block:'center',behavior:'smooth'});};
function renderCosts(){
  if(window.comparisonMetrics){
    const values=window.comparisonMetrics[$('mt-case').value];
    $('mt-costs').innerHTML=values.map(([label,a,b])=>`<article class="cost-card"><small>${escapeHtml(label)}</small><b>${a>0?(100*Math.abs(b-a)/a).toFixed(2)+'%':'—'}</b><p>实测 ${seconds(a)} · 预测 ${seconds(b)}</p></article>`).join('');
    return;
  }
  const m=currentMeasurement(),key=data.application==='AMSS'?'amss_single':'lulesh_four_nodes';
  const all=data.costs.model_timing.filter(r=>r.case===key),completed=all.filter(r=>r.status==='completed'),ready=completed.map(r=>r.phases.model_ready_s).filter(Number.isFinite),first=completed.map(r=>r.phases.first_prediction_ready_s).filter(Number.isFinite),timedOut=all.some(r=>r.status==='timeout');
  const max=a=>a.length?Math.max(...a):null;const modelTime=max(ready),predictionTime=max(first),exportTime=data.costs.export_measurement?.total_export_s;
  const cards=[['实测记录开销 · 应用区间',pct(m.overhead.application_pct),`无采集 ${seconds(m.baseline.application_s)} → 全事件记录 ${seconds(m.trace.application_s)}`,''],['实测记录开销 · 启动至退出',pct(m.overhead.launch_pct),'完整墙钟；包含启动和导出',''],['重新建模耗时',modelTime!==null?seconds(modelTime):timedOut?'>180 s':'未完成补测',modelTime!==null?`${ready.length} 次成功运行中的最大值；从原始训练文件重新生成模型`:timedOut?'180 秒保护上限时尚未产出完整模型':'失败与超时原始记录见来源信息',modelTime!==null&&modelTime<60?'good':'warn'],['建模＋首次完整预测',predictionTime!==null?seconds(predictionTime):timedOut?'未完成':'未记录','包含原模型完整调度集合；与下面单条轨迹导出区分',predictionTime!==null&&predictionTime<60?'good':'warn'],['本页轨迹导出耗时',seconds(exportTime),'读取冻结模型、单轨迹求解、核验、压缩与写出；不等于重新建模','']];
  $('mt-costs').innerHTML=cards.map(([label,value,note,cls])=>`<article class="cost-card ${cls}"><small>${escapeHtml(label)}</small><b>${escapeHtml(value)}</b><p>${escapeHtml(note)}</p></article>`).join('');
  $('mt-model-info').innerHTML=`<strong>${escapeHtml(data.application)} · ${data.processes} rank · ${data.steps} 步</strong>　展示 rank ${data.displayed_ranks.join('、')}<br>图中单轨迹 ${seconds(data.prediction.program_s)}；冻结模型集合均值 ${seconds(data.model.official_metrics.program)}；无采集基线 ${seconds(m.baseline.application_s)}。轻量参考配对变化 ${pct(m.overhead.reference_application_pct)}。<br>全体进程求解 ${data.prediction.graph_nodes.toLocaleString()} 个图节点；预测关键 rank ${data.prediction.critical_rank}${data.displayed_ranks.includes(data.prediction.critical_rank)?'':'（不在当前导出范围内）'}。`;
}
function renderLegend(){const labels=new Map();for(const l of data.labels){if(l.category==='mpi'||l.category==='transfer')labels.set(l.key,l);}const items=[['compute','计算段 · 蓝色系',computeColors[0]],...[...labels].map(([key,l])=>[key,l.name,color([0,0,data.labels.indexOf(l)])])];$('mt-legend').innerHTML=`<span class="legend-caption">${data.measurement_axis==='sample'?'实测点为采样时刻 · 预测色块为模型区间':data.measurement_axis==='sample-bands'?'计算核同色 · 实测色带边界由采样估计':data.measurement_axis?'两组共用配色':'两组共用配色 · 斜纹＝预测依赖等待'}</span>`+items.map(([key,name,c])=>`<button class="legend-item" data-query="${escapeHtml(key==='compute'?'计算':name)}"><i style="background:${c}"></i><span>${escapeHtml(name)}</span></button>`).join('');for(const b of $('mt-legend').querySelectorAll('button'))b.onclick=()=>{$('mt-search').value=b.dataset.query;findNext();};}
function schedule(){if(!paintPending){paintPending=true;requestAnimationFrame(()=>{paintPending=false;paint();});}}
function setupCanvas(node,height){const dpr=devicePixelRatio||1,w=node.getBoundingClientRect().width;node.width=Math.round(w*dpr);node.height=Math.round(height*dpr);node.style.height=height+'px';const c=node.getContext('2d');c.scale(dpr,dpr);return {c,w};}
function rowLayout(){const rows=[];let y=geometry.top;for(const slot of ['measured','predicted']){rows.push({header:slot,y});y+=25;for(const t of tracks.filter(t=>t.slot===slot)){rows.push({track:t,y});t.y=y;y+=geometry.row;}}return {rows,height:y+12};}
function lowerBound(rows,t){let lo=0,hi=rows.length;while(lo<hi){const mid=(lo+hi)>>1;if(rows[mid][0]<t)lo=mid+1;else hi=mid;}return lo;}
function visibleRange(t){let start=lowerBound(t.records,view.start);while(start>0&&t.prefixEnd[start-1]>=view.start)start--;return [start,lowerBound(t.records,view.end)+1];}
function paint(){
  if(!data)return;const layout=rowLayout(),{c,w}=setupCanvas(canvas,layout.height);geometry.width=w;geometry.left=w<600?100:143;const left=geometry.left,pw=w-left-12,span=view.end-view.start,x=t=>left+(t-view.start)/span*pw;
  c.fillStyle='#fff';c.fillRect(0,0,w,layout.height);c.font='10px Segoe UI,Microsoft YaHei';c.textBaseline='middle';
  const tick=niceStep(span/6);for(let t=Math.ceil(view.start/tick)*tick;t<=view.end;t+=tick){const px=x(t);c.strokeStyle='#edf1f5';c.beginPath();c.moveTo(px,21);c.lineTo(px,layout.height);c.stroke();c.fillStyle='#748697';c.fillText(t<1?(t*1000).toFixed(1)+' ms':t.toFixed(3)+' s',px+3,12);}
  c.strokeStyle='#dce5ec';c.beginPath();c.moveTo(left,22);c.lineTo(left,layout.height);c.stroke();
  let count=0;
  for(const row of layout.rows){if(row.header){c.fillStyle=row.header==='measured'?'#edf2fb':'#e9f4f0';c.fillRect(0,row.y,w,24);c.fillStyle=row.header==='measured'?'#4c76c1':'#16877d';c.fillText(row.header==='measured'?(data.measurement_axis==='sample'?'A · 实测 / 采样时刻':data.measurement_axis==='sample-bands'?'A · 实测 / 采样重建':'A · 实测 / 累计分段轴'):'B · 预测 / 调度轨迹',11,row.y+12);continue;}
    const t=row.track;c.fillStyle=t.lane==='transfer'?'#f1f7f6':'#f8fafc';c.fillRect(0,row.y,w,geometry.row-1);c.fillStyle='#526a7d';c.fillText(`rank ${t.rank}${t.lane==='transfer'?' · 消息':''}`,12,row.y+geometry.row/2);c.fillStyle='#95a3b1';if(w>600)c.fillText(t.records.length.toLocaleString(),left-48,row.y+geometry.row/2);const [a,b]=visibleRange(t);count+=t.records.length;
    c.save();c.beginPath();c.rect(left,row.y,pw,geometry.row-2);c.clip();
    // Dominant occupancy per pixel, instead of forcing every tiny MPI call to
    // one pixel and visually replacing the long compute interval around it.
    const bins=new Array(Math.ceil(pw));for(let i=a;i<Math.min(b,t.records.length);i++){const r=t.records[i];if(r[1]<view.start)continue;let p=Math.max(0,Math.floor(x(r[0])-left)),end=Math.min(pw,x(r[1])-left);for(;p<end;p++){const weight=Math.max(0,Math.min(p+1,end)-Math.max(p,x(r[0])-left));if(!bins[p])bins[p]=new Map();const acc=bins[p].get(r[2]);if(acc)acc.weight+=weight;else bins[p].set(r[2],{weight,record:r});}}
    let p=0;while(p<bins.length){if(!bins[p]?.size){p++;continue;}let best=[...bins[p].values()].reduce((a,b)=>a.weight>b.weight?a:b).record,label=best[2],q=p+1;for(;q<bins.length&&bins[q]?.size;q++){const next=[...bins[q].values()].reduce((a,b)=>a.weight>b.weight?a:b).record;if(next[2]!==label)break;}c.fillStyle=color(best);c.fillRect(left+p,row.y+4,q-p,geometry.row-9);p=q;}
    for(let i=a;i<Math.min(b,t.records.length);i++){
      const r=t.records[i],begin=x(r[0]),end=x(r[1]),width=end-begin;
      if(data.measurement_axis==='sample'&&data.labels[r[2]].category==='sample'){c.fillStyle=color(r);c.fillRect(begin,row.y+4,1,geometry.row-9);}
      if(t.slot==='predicted'&&r[8]>0&&$('mt-waits').checked){
        const finish=x(r[0]+r[8]);
        if(finish-begin>1){
          c.save();c.beginPath();c.rect(begin,row.y+4,finish-begin,geometry.row-9);c.clip();
          c.strokeStyle='#FFFFFFAA';c.lineWidth=1.3;
          for(let z=begin-20;z<finish+20;z+=9){c.beginPath();c.moveTo(z,row.y+4);c.lineTo(z+14,row.y+geometry.row-5);c.stroke();}
          c.restore();
        }
      }
      if(width>65){
        c.fillStyle='#20384C';c.font='10px Segoe UI,Microsoft YaHei';
        c.save();c.beginPath();c.rect(begin+3,row.y+4,width-6,geometry.row-9);c.clip();
        c.fillText(data.labels[r[2]].name,begin+5,row.y+geometry.row/2);c.restore();
      }
      if(t.slot==='predicted'&&r[10]&&$('mt-critical').checked){
        c.strokeStyle='#334D65';c.lineWidth=1;
        if(width>=4)c.strokeRect(begin,row.y+3,width,geometry.row-7);
        else{c.fillStyle='#334D65';c.fillRect(begin,row.y+geometry.row-5,Math.max(.3,width),1);}
      }
      if(selection&&selection.track.rank===t.rank&&uid(t.rank,selection.record)===uid(t.rank,r)&&t.lane===selection.track.lane){
        c.strokeStyle='#142A3F';c.lineWidth=2;c.strokeRect(begin,row.y+3,Math.max(1,width),geometry.row-7);
      }
    }
    c.restore();
  }
  if(selection&&$('mt-links').checked){let selected=selection.record[9];if(selection.track.slot==='measured'){const pair=uidIndex.get('predicted:'+uid(selection.track.rank,selection.record));selected=pair?.record[9];}if(selected!==null&&selected!==undefined)for(const [from,to,reason] of data.prediction.links){if(from!==selected&&to!==selected)continue;const a=nodeIndex.get(from),b=nodeIndex.get(to);if(!a||!b)continue;const ar=tracks.find(t=>t.slot==='predicted'&&t.rank===a.track.rank&&t.lane===a.track.lane),br=tracks.find(t=>t.slot==='predicted'&&t.rank===b.track.rank&&t.lane===b.track.lane);if(!ar||!br)continue;const ax=x(a.record[1]),bx=x(b.record[1]),ay=ar.y+geometry.row/2,by=br.y+geometry.row/2;if(Math.max(ax,bx)<left||Math.min(ax,bx)>w)continue;c.strokeStyle='#21585bba';c.fillStyle='#21585b';c.lineWidth=1.3;c.beginPath();c.moveTo(ax,ay);c.bezierCurveTo(ax+18,ay,bx-18,by,bx,by);c.stroke();c.beginPath();c.moveTo(bx,by);c.lineTo(bx-5,by-3);c.lineTo(bx-5,by+3);c.fill();}}
  $('mt-range').textContent=`${seconds(view.start)} — ${seconds(view.end)}`;$('mt-count').textContent=`${count.toLocaleString()} 个区段 · ${tracks.length} 条轨道`;paintOverview();
}
function niceStep(v){const power=10**Math.floor(Math.log10(v)),x=v/power;return (x<=1?1:x<=2?2:x<=5?5:10)*power;}
function paintOverview(){const {c,w}=setupCanvas(overview,58);c.fillStyle='#f6f9fc';c.fillRect(0,0,w,58);for(const [slot,y,fill] of [['measured',4,'#7494c1'],['predicted',29,'#66a89f']]){const counts=new Float64Array(Math.ceil(w));for(const t of tracks.filter(t=>t.slot===slot&&t.lane==='thread'))for(const r of t.records){if(!['mpi','sample'].includes(data.labels[r[2]].category))continue;const p=Math.min(counts.length-1,Math.max(0,Math.floor(r[0]/duration*w)));counts[p]++;}const max=Math.max(1,...counts);c.fillStyle=fill;for(let p=0;p<counts.length;p++)c.fillRect(p,y+21-counts[p]/max*20,1,counts[p]/max*20+1);}const a=view.start/duration*w,b=view.end/duration*w;c.fillStyle='#fff9';c.fillRect(0,0,a,58);c.fillRect(b,0,w-b,58);c.strokeStyle='#377889';c.lineWidth=1.3;c.strokeRect(a,1,Math.max(1,b-a),56);}
function hit(event){const box=canvas.getBoundingClientRect(),x=event.clientX-box.left,y=event.clientY-box.top;if(x<geometry.left)return null;const t=tracks.find(t=>y>=t.y&&y<t.y+geometry.row);if(!t)return null;const time=view.start+(x-geometry.left)/(geometry.width-geometry.left-12)*(view.end-view.start);if(data.measurement_axis==='sample'&&t.slot==='measured'){
  const i=lowerBound(t.records,time),nearest=t.records.slice(Math.max(0,i-1),i+1).sort((a,b)=>Math.abs(a[0]-time)-Math.abs(b[0]-time))[0];
  return nearest&&Math.abs(nearest[0]-time)<2*(view.end-view.start)/(geometry.width-geometry.left-12)?{track:t,record:nearest,concurrent:1}:null;
}let i=lowerBound(t.records,time+1e-12)-1,hits=[];for(;i>=0&&t.prefixEnd[i]>=time;i--)if(t.records[i][0]<=time&&t.records[i][1]>=time)hits.push(t.records[i]);if(!hits.length)return null;const r=hits.sort((a,b)=>(a[1]-a[0])-(b[1]-b[0]))[0];return {track:t,record:r,concurrent:hits.length};}
function updateDetail(){if(!$('mt-selection'))return;if(!selection||!data){$('mt-selection').textContent='点击色块，比较同一 rank、同一事件序号的起止位置与耗时。';return;}const {track,record}=selection,l=data.labels[record[2]],key=uid(track.rank,record),a=uidIndex.get('measured:'+key),b=uidIndex.get('predicted:'+key);let html=`<div class="detail-function">${escapeHtml(l.name)} · rank ${track.rank} · 事件 ${record[3]}</div><div class="timing-note">调用上下文 ${escapeHtml(record[4])} · 迭代模板块 ${record[5]} · 消息 ${record[6].toLocaleString()} 字节 · peer ${record[7]}</div><div class="comparison-grid">`;for(const [label,item] of [['实测 · 累计分段时间',a],['预测 · 单条完整调度',b]]){if(!item){html+=`<article class="comparison-box"><h3>${label}</h3>此侧没有该类型的实测记录。</article>`;continue;}const r=item.record;html+=`<article class="comparison-box"><h3>${label}</h3><dl><dt>开始</dt><dd>${seconds(r[0])}</dd><dt>结束</dt><dd>${seconds(r[1])}</dd><dt>持续时间</dt><dd>${milliseconds(r[1]-r[0])}</dd><dt>依赖等待</dt><dd>${r[8]===null?'未拆分记录':milliseconds(r[8])}</dd><dt>关键路径</dt><dd>${item.track.slot==='predicted'?(r[10]?'在该预测关键路径上':'否'):'未从实测轨迹推断'}</dd></dl></article>`;}html+='</div>';if(a&&b){const actual=a.record[1]-a.record[0],pred=b.record[1]-b.record[0];html+=`<p class="timing-note">此事件预测耗时差：${pct(actual?100*(pred/actual-1):NaN)}。该误差只针对选中区段，不能替代独立参考的整体精度检查。</p>`;}if(track.lane==='transfer')html+='<p class="timing-note">这是模型推导的传输区间；实测文件没有消息起止记录。此消息轨道可包含并发传输。</p>';$('mt-selection').innerHTML=html;}
function clampView(){let span=Math.min(duration,Math.max(.00002,view.end-view.start));view.start=Math.max(0,Math.min(duration-span,view.start));view.end=view.start+span;}
function zoom(factor,anchor=.5){const span=view.end-view.start,center=view.start+span*anchor,newSpan=span*factor;view.start=center-newSpan*anchor;view.end=view.start+newSpan;clampView();schedule();}
function findNext(){if(!data)return;const query=$('mt-search').value.trim().toLowerCase();if(!query)return;const matches=[];for(const t of tracks.filter(t=>t.lane==='thread'))for(const r of t.records)if((data.labels[r[2]].name+' '+r[4]).toLowerCase().includes(query))matches.push({track:t,record:r});if(!matches.length){status('没有匹配的事件：'+query);return;}let index=0;if(lastSearch===query&&selection){const current=matches.findIndex(m=>m.track.slot===selection.track.slot&&m.track.rank===selection.track.rank&&m.record===selection.record);index=(current+1)%matches.length;}selection=matches[index];lastSearch=query;const r=selection.record,span=Math.max(.02,(r[1]-r[0])*8);view={start:(r[0]+r[1])/2-span/2,end:(r[0]+r[1])/2+span/2};clampView();updateDetail();schedule();}
function perfettoTrace(){
  if(!data)return {traceEvents:[]};
  const events=[],nodes=new Map(),meta=(pid,tid,name)=>events.push({name:'thread_name',ph:'M',pid,tid,args:{name}});
  for(const [slot,source,pid] of [['measured',currentMeasurement().tracks,10],['predicted',data.prediction.tracks,20]]){
    events.push({name:'process_name',ph:'M',pid,args:{name:slot==='measured'?'实测：累计分段轴，observer剔除':'冻结模型：固定种子单轨迹'}});
    for(const t of source){
      meta(pid,t.rank*2,'rank '+t.rank);
      for(const r of t.records){
        const label=data.labels[r[2]],e={name:label.name,cat:label.category,ph:'X',pid,tid:t.rank*2,ts:r[0]*1e6,dur:(r[1]-r[0])*1e6,
          args:{event:r[3],site:r[4],block:r[5],bytes:r[6],peer:r[7],predicted_dependency_wait_s:r[8],critical_path:slot==='predicted'?r[10]:null,
            time_axis:slot==='measured'?'cumulative recorded partitions, not raw wall timestamps':'model schedule'}};
        events.push(e);if(slot==='predicted')nodes.set(r[9],e);
      }
    }
  }
  // Give overlapping transfers separate logical lanes in Chrome JSON. They
  // are concurrent messages, not nested calls on a real application thread.
  for(const t of data.prediction.transfers){
    const ends=[];
    for(const r of t.records){
      let lane=ends.findIndex(end=>end<=r[0]+1e-12);
      if(lane<0){lane=ends.length;ends.push(0);meta(20,10000+t.rank*100+lane,`rank ${t.rank} 消息通道 ${lane+1}（模型）`);}
      ends[lane]=r[1];
      const e={name:'模型消息传输',cat:'transfer',ph:'X',pid:20,tid:10000+t.rank*100+lane,ts:r[0]*1e6,dur:(r[1]-r[0])*1e6,
        args:{bytes:r[6],source_rank:r[7],critical_path:r[10]}};
      events.push(e);nodes.set(r[9],e);
    }
  }
  for(let i=0;i<data.prediction.links.length;i++){
    const [from,to,reason]=data.prediction.links[i],a=nodes.get(from),b=nodes.get(to);
    if(a&&b){events.push({name:reason,cat:'dependency',ph:'s',id:i,pid:a.pid,tid:a.tid,ts:a.ts+a.dur});events.push({name:reason,cat:'dependency',ph:'f',bp:'e',id:i,pid:b.pid,tid:b.tid,ts:b.ts+b.dur});}
  }
  return {traceEvents:events,metadata:{model:data.model,costs:data.costs,limitations:data.limitations}};
}
if($('mt-load'))$('mt-load').onclick=loadDemo;$('mt-case').onchange=loadDemo;if($('mt-repetition'))$('mt-repetition').onchange=()=>{selection=null;rebuild(true);};$('mt-rank').onchange=()=>rebuild();for(const id of ['mt-transfers','mt-waits','mt-critical','mt-links'])$(id).onchange=()=>rebuild();$('mt-fit').onclick=()=>{view={start:0,end:duration};schedule();};$('mt-plus').onclick=()=>zoom(.65);$('mt-minus').onclick=()=>zoom(1.5);$('mt-next').onclick=findNext;$('mt-search').onkeydown=e=>{if(e.key==='Enter')findNext();};
canvas.addEventListener('wheel',e=>{if(!data)return;e.preventDefault();const box=canvas.getBoundingClientRect();zoom(Math.exp(e.deltaY*.002),Math.max(0,Math.min(1,(e.clientX-box.left-geometry.left)/(geometry.width-geometry.left-12))));},{passive:false});canvas.onpointerdown=e=>{drag={kind:'pan',x:e.clientX,start:view.start,end:view.end,moved:false};canvas.setPointerCapture(e.pointerId);};canvas.onpointermove=e=>{if(drag?.kind==='pan'){const delta=e.clientX-drag.x;if(Math.abs(delta)>3)drag.moved=true;const shift=-delta/(geometry.width-geometry.left-12)*(drag.end-drag.start);view={start:drag.start+shift,end:drag.end+shift};clampView();schedule();return;}const h=hit(e),tip=$('mt-tooltip');if(!h){tip.style.display='none';return;}tip.textContent=data.measurement_axis==='sample-bands'&&h.track.slot==='measured'?`实测采样重建 · rank ${h.track.rank} · ${data.labels[h.record[2]].name}\n估计区间 ${seconds(h.record[0])} → ${seconds(h.record[1])}`:data.labels[h.record[2]].category==='sample'?`采样 · rank ${h.track.rank} · ${seconds(h.record[0])} · ${data.labels[h.record[2]].name}`:`${h.track.slot==='measured'?'实测累计分段':'预测'} · rank ${h.track.rank}\n${data.labels[h.record[2]].name}\n${seconds(h.record[0])} → ${seconds(h.record[1])} · ${milliseconds(h.record[1]-h.record[0])}${h.concurrent>1?'\n同一时刻有 '+h.concurrent+' 条模型消息':''}`;tip.style.display='block';tip.style.left=Math.min(innerWidth-310,e.clientX+14)+'px';tip.style.top=Math.min(innerHeight-115,e.clientY+14)+'px';};canvas.onpointerup=e=>{if(drag&&!drag.moved){selection=hit(e);updateDetail();schedule();}drag=null;};canvas.onpointerleave=()=>{$('mt-tooltip').style.display='none';};overview.onpointerdown=e=>{drag={kind:'overview',x:e.clientX};overview.setPointerCapture(e.pointerId);};overview.onpointerup=e=>{if(drag?.kind!=='overview')return;const box=overview.getBoundingClientRect(),a=(drag.x-box.left)/box.width*duration,b=(e.clientX-box.left)/box.width*duration;if(Math.abs(a-b)>.00002){view={start:Math.min(a,b),end:Math.max(a,b)};clampView();schedule();}drag=null;};
document.addEventListener('keydown',e=>{if(/INPUT|SELECT|TEXTAREA/.test(e.target.tagName)||!data)return;const key=e.key.toLowerCase();if(key==='f')$('mt-fit').click();if(key==='w')zoom(.7);if(key==='s')zoom(1.4);if(key==='a'||key==='d'){const shift=(view.end-view.start)*.2*(key==='a'?-1:1);view.start+=shift;view.end+=shift;clampView();schedule();}});window.addEventListener('resize',schedule);
if($('mt-file'))$('mt-file').onchange=async e=>{try{const files=[...e.target.files],payloadFile=files.find(f=>!f.name.endsWith('.metrics.json'));if(!payloadFile)return;const bytes=await payloadFile.arrayBuffer(),next=await decode(bytes,payloadFile.name.endsWith('.gz'));validPayload(next);const metrics=files.find(f=>f.name.endsWith('.metrics.json'));if(metrics){const record=JSON.parse(await metrics.text());if(record.sha256!==await sha(bytes))throw Error('导出计时记录与数据 SHA256 不符');next.costs.export_measurement=record;}install(next);status('已导入对照文件。实测累计分段轴与预测模型时序分别展示。');}catch(error){status('导入失败：'+error.message,true);}};
if($('mt-export'))$('mt-export').onclick=()=>{if(!data)return;const blob=new Blob([JSON.stringify(perfettoTrace())],{type:'application/json'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`perflow-${data.application.toLowerCase()}-measured-predicted.perfetto.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
const query=new URLSearchParams(location.search).get('model');if(query&&[...$('mt-case').options].some(o=>o.value===query))$('mt-case').value=query;loadDemo();
