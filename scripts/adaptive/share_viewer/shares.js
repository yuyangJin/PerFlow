'use strict';
(() => {
  const NS='http://www.w3.org/2000/svg',OTHER='__other__';
  const $=id=>document.getElementById(id),fmt=(n,d=2)=>Number(n).toFixed(d),pct=n=>fmt(n)+'%',
    signed=n=>(n>0?'+':'')+fmt(n),short=name=>name.replace(/\(.*$/,'').slice(0,66),
    esc=value=>String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let data,current,visible=[],selected=null;
  function svgNode(name,attrs={},text){const node=document.createElementNS(NS,name);for(const [key,value]of Object.entries(attrs))node.setAttribute(key,value);if(text!==undefined)node.textContent=text;return node;}
  function validate(value){
    if(value.schema!==1||!Array.isArray(value.cases)||!value.cases.length||!Array.isArray(value.versions)||!value.colors)throw Error('需要由采样占比统计脚本导出的完整 shares.json。');
    const ids=new Set();
    for(const item of value.cases){
      if(ids.has(item.id)||!Array.isArray(item.functions)||!item.functions.length||!['lulesh','amss'].includes(item.app)||!Number.isFinite(item.tv_pct))throw Error('案例为空、重复或应用标识不受支持。');ids.add(item.id);
      const names=new Set();let fixed=0,adaptive=0,tv=0;
      for(const row of item.functions){
        if(typeof row.function!=='string'||names.has(row.function)||!Number.isFinite(row.fixed_pct)||!Number.isFinite(row.adaptive_pct)||row.fixed_pct<0||row.adaptive_pct<0||!Number.isFinite(row.difference_pp)||!Number.isFinite(row.absolute_difference_pp))throw Error('函数占比数据无效。');
        names.add(row.function);fixed+=row.fixed_pct;adaptive+=row.adaptive_pct;tv+=Math.abs(row.adaptive_pct-row.fixed_pct)/2;
      }
      if(Math.abs(fixed-100)>1e-6||Math.abs(adaptive-100)>1e-6||Math.abs(tv-item.tv_pct)>1e-6)throw Error('占比总和或完整函数TV未通过一致性核验。');
    }
  }
  function install(value){
    validate(value);data=value;
    const apps=['lulesh','amss'].filter(app=>data.cases.some(c=>c.app===app));
    $('app').replaceChildren(...apps.map(app=>new Option(app.toUpperCase(),app)));updateVersions('function125');render();
  }
  function updateVersions(preferred){
    const versions=data.versions.filter(v=>data.cases.some(c=>c.app===$('app').value&&c.version===v.id));
    $('version').replaceChildren(...versions.map(row=>new Option(row.label,row.id)));
    $('version').value=versions.some(v=>v.id===preferred)?preferred:versions[0].id;
  }
  function color(name){const value=name===OTHER?'#cbd5e1':data.colors[name];return typeof value==='string'&&CSS.supports('color',value)?value:'#94a3b8';}
  function rowName(row){return row.function===OTHER?'其他 '+row.members+' 个函数':row.function;}
  function grouped(){
    const rows=[...current.functions].sort((a,b)=>Math.max(b.fixed_pct,b.adaptive_pct)-Math.max(a.fixed_pct,a.adaptive_pct)||(a.function<b.function?-1:a.function>b.function?1:0));
    const limit=$('top').value==='all'?rows.length:Number($('top').value),head=rows.slice(0,limit),tail=rows.slice(limit);
    if(tail.length){const f=tail.reduce((sum,r)=>sum+r.fixed_pct,0),a=tail.reduce((sum,r)=>sum+r.adaptive_pct,0);head.push({function:OTHER,members:tail.length,fixed_pct:f,adaptive_pct:a,difference_pp:a-f,absolute_difference_pp:Math.abs(a-f)});}
    return head;
  }
  function piePath(start,end,r){
    const point=a=>[Math.cos(a)*r,Math.sin(a)*r];
    if(end-start>=Math.PI*2-1e-9)return `M0,${-r} A${r},${r} 0 1 1 0,${r} A${r},${r} 0 1 1 0,${-r} Z`;
    const a=point(start),b=point(end);return `M0,0 L${a[0]},${a[1]} A${r},${r} 0 ${end-start>Math.PI?1:0} 1 ${b[0]},${b[1]} Z`;
  }
  function drawPie(root,mode,interactive=true,r=185){
    let angle=-Math.PI/2;
    for(const row of visible){
      const value=row[mode+'_pct'];if(value<=1e-12)continue;
      const end=angle+value/100*Math.PI*2,mid=(angle+end)/2;
      const path=svgNode('path',{d:piePath(angle,end,r),fill:color(row.function),class:'slice','data-function':row.function,
        'data-share':value,'aria-label':rowName(row)+' '+pct(value),tabindex:interactive?'0':'-1',role:interactive?'button':'img'});
      path.append(svgNode('title',{},rowName(row)+'\n'+(mode==='fixed'?'固定':'自适应')+' '+pct(value)));
      if(interactive){
        path.addEventListener('click',()=>toggle(row.function));
        path.addEventListener('keydown',event=>{if(['Enter',' '].includes(event.key)){event.preventDefault();toggle(row.function);}});
        path.addEventListener('pointermove',event=>tooltip(event,row,mode));
        path.addEventListener('pointerleave',()=>{$('tooltip').hidden=true;});
      }
      root.append(path);
      if(value>=6.5)root.append(svgNode('text',{x:Math.cos(mid)*r*.70,y:Math.sin(mid)*r*.70,'text-anchor':'middle','dominant-baseline':'middle',class:'pie-label'},fmt(value,1)+'%'));
      angle=end;
    }
  }
  function tooltip(event,row,mode){
    const tip=$('tooltip');tip.textContent=rowName(row)+'\n固定 '+pct(row.fixed_pct)+' → 自适应 '+pct(row.adaptive_pct)+'\n变化 '+signed(row.adaptive_pct-row.fixed_pct)+' 个百分点';
    tip.hidden=false;tip.style.left=Math.max(8,Math.min(event.clientX+14,innerWidth-370))+'px';tip.style.top=Math.max(8,Math.min(event.clientY+14,innerHeight-tip.offsetHeight-12))+'px';
  }
  function toggle(name){selected=selected===name?null:name;highlight();}
  function highlight(){
    document.querySelectorAll('[data-function]').forEach(node=>{
      const active=node.dataset.function===selected;node.classList.toggle('active',active);
      if(node.classList.contains('slice'))node.classList.toggle('dim',!!selected&&!active);
      if(node.tagName==='BUTTON')node.setAttribute('aria-pressed',String(active));
    });
  }
  function renderTable(){
    let rows=[...visible];if($('sort').value==='difference')rows.sort((a,b)=>b.absolute_difference_pp-a.absolute_difference_pp);
    $('legend').replaceChildren();$('function-table').tBodies[0].replaceChildren();
    for(const row of rows){
      const button=document.createElement('button');button.dataset.function=row.function;button.title=rowName(row);button.type='button';
      button.innerHTML='<span class="swatch" style="background:'+esc(color(row.function))+'"></span>'+esc(row.function===OTHER?rowName(row):short(row.function));
      button.addEventListener('click',()=>toggle(row.function));$('legend').append(button);
      const tr=document.createElement('tr');tr.dataset.function=row.function;tr.title=rowName(row);tr.tabIndex=0;
      tr.innerHTML='<td><span class="swatch" style="background:'+esc(color(row.function))+'"></span>'+esc(row.function===OTHER?rowName(row):short(row.function))+'</td><td>'+pct(row.fixed_pct)+'</td><td>'+pct(row.adaptive_pct)+'</td><td class="'+(row.difference_pp>=0?'positive':'negative')+'">'+signed(row.difference_pp)+'</td><td>'+fmt(row.absolute_difference_pp/2,3)+'</td>';
      tr.addEventListener('click',()=>toggle(row.function));tr.addEventListener('keydown',event=>{if(['Enter',' '].includes(event.key)){event.preventDefault();toggle(row.function);}});
      $('function-table').tBodies[0].append(tr);
    }
    const all=$('top').value==='all';
    $('table-note').textContent=all?'上表保留全部函数，各行对TV贡献之和等于 '+pct(current.tv_pct)+'。':'“其他”内部的一增一减可能相互抵消，因此表中合并后的贡献之和可能小于全部函数TV；切换“全部函数”可逐项查看。';
    highlight();
  }
  function render(){
    current=data.cases.find(row=>row.app===$('app').value&&row.version===$('version').value);
    if(!current)throw Error('当前应用没有该策略的已验证数据。');
    const version=data.versions.find(row=>row.id===current.version);visible=grouped();
    if(!visible.some(row=>row.function===selected))selected=null;
    for(const mode of ['fixed','adaptive']){
      const root=$(mode+'-pie');root.replaceChildren();drawPie(root,mode);
      $(mode+'-count').textContent='原始样本 '+current[mode].raw_samples.toLocaleString()+'\n加权样本 '+current[mode].weighted_samples.toLocaleString();
    }
    $('tv').textContent=pct(current.tv_pct);$('overhead').textContent=pct(current.production.application_overhead_pct);$('reduction').textContent=pct(current.raw_rate_reduction_pct);
    const config=current.configuration||{},size=config.size??config.cells,steps=config.steps;
    $('status').classList.remove('error');$('status').textContent=current.app.toUpperCase()+' · '+(size?((current.app==='lulesh'?'局部':'全局')+size+'³'):'规模见来源')+' · '+(steps?steps+'步':'步数见来源')+' · '+(config.nodes??1)+'节点 '+current.rank_count+'进程 · 采集作业 '+current.collection_job+' · 完整函数占比与原分析TV已核验一致';
    const other=visible.find(row=>row.function===OTHER);
    $('group-note').textContent=other?'按两侧较大的占比共同选取主要'+(visible.length-1)+'个函数，其余'+other.members+'个函数在两张图中使用同一“其他”分组。':'显示全部 '+visible.length+' 个函数，两张图的切片顺序和颜色保持一致。';
    $('case-note').textContent=version.note;
    $('timing-note').textContent='同版本普通采集：应用区间开销 '+signed(current.production.application_overhead_pct)+'%；启动至退出开销 '+signed(current.production.launch_overhead_pct)+'%。'+(current.diagnostic?' 当前饼图来自带时间线诊断的独立固定/自适应对照。':' 当前饼图来自原预算版固定/自适应对照。');
    $('provenance').textContent=JSON.stringify({collection_job:current.collection_job,analysis_job:data.job_id,source:current.source,binary:current.binary,binary_sha256:current.binary_sha256,
      fixed:current.fixed,adaptive:current.adaptive,full_function_count:current.functions.length,full_tv_pct:current.tv_pct,original_validated_tv_pct:current.original_tv_pct,evidence:current.evidence},null,2);
    $('png-download').href='figures/'+encodeURIComponent(current.app+'-'+current.version)+'.png';
    renderTable();
    window.ShareCompare={data,get current(){return current;},get visible(){return visible;},get selected(){return selected;},exportSVG};
  }
  function download(text,name,type){const url=URL.createObjectURL(new Blob([text],{type})),link=document.createElement('a');link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
  function exportSVG(){
    const height=650+visible.length*28,root=svgNode('svg',{xmlns:NS,width:1280,height,viewBox:'0 0 1280 '+height});
    root.append(svgNode('rect',{width:1280,height,fill:'#fff'}));
    root.append(svgNode('style',{},'.slice{stroke:#fff;stroke-width:1.5px}.pie-label{font:bold 15px system-ui;fill:#173447;paint-order:stroke;stroke:#fff;stroke-width:3px}text{font-family:system-ui,Microsoft YaHei,sans-serif;fill:#173447}'));
    root.append(svgNode('text',{x:55,y:48,'font-size':26},current.app.toUpperCase()+' · '+data.versions.find(v=>v.id===current.version).label));
    root.append(svgNode('text',{x:55,y:82,'font-size':16},'全部函数占比分布 TV '+pct(current.tv_pct)+' · 8 rank · 加权样本占比'));
    ['fixed','adaptive'].forEach((mode,i)=>{const x=345+i*590;root.append(svgNode('text',{x,y:133,'text-anchor':'middle','font-size':21},mode==='fixed'?'固定1000Hz':'自适应频率'));const group=svgNode('g',{transform:'translate('+x+',350)'});drawPie(group,mode,false,185);root.append(group);});
    root.append(svgNode('text',{x:55,y:580,'font-size':14},'函数 / 固定占比 / 自适应占比 / 变化百分点（相同颜色表示相同函数）'));
    visible.forEach((row,index)=>{const y=615+index*28;root.append(svgNode('rect',{x:55,y:y-13,width:13,height:13,rx:2,fill:color(row.function)}));root.append(svgNode('text',{x:80,y,'font-size':14},(row.function===OTHER?rowName(row):short(row.function))+'  ·  '+pct(row.fixed_pct)+'  /  '+pct(row.adaptive_pct)+'  /  '+signed(row.difference_pp)+' pp'));});
    root.append(svgNode('text',{x:55,y:height-24,'font-size':12},'固定与自适应为独立运行；TV使用完整函数分布，“其他”合并可能隐藏内部差异。'));
    return new XMLSerializer().serializeToString(root);
  }
  function safeRender(){try{render();}catch(error){$('status').classList.add('error');$('status').textContent=error.message;}}
  $('app').addEventListener('change',()=>{updateVersions($('version').value);selected=null;safeRender();});
  for(const id of ['version','top'])$(id).addEventListener('change',()=>{selected=null;safeRender();});
  $('sort').addEventListener('change',renderTable);$('clear').addEventListener('click',()=>{selected=null;highlight();});
  $('svg-download').addEventListener('click',()=>download(exportSVG(),current.app+'-'+current.version+'-comparison.svg','image/svg+xml;charset=utf-8'));
  $('json-download').addEventListener('click',()=>download(JSON.stringify(data,null,2),'sampling-shares.json','application/json'));
  $('import').addEventListener('change',async event=>{try{install(JSON.parse(await event.target.files[0].text()));}catch(error){$('status').classList.add('error');$('status').textContent=error.message;}event.target.value='';});
  try{install(window.PERFLOW_SHARES);}catch(error){$('status').classList.add('error');$('status').textContent=error.message;}
})();
