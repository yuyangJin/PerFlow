(() => {
  const el = id => document.getElementById(id);
  const modes = {balance:'均衡性', strong:'强可扩展性', weak:'弱可扩展性'};
  const tabs = [...document.querySelectorAll('[data-tab]')];
  const mode = r => r.scaling?.mode || r.protocol?.scaling || 'single';
  let reports=[], tab='balance', root, selected, expanded, report, point, balances;
  const fmt = v => Number.isFinite(v) ? v.toLocaleString('zh-CN',{maximumFractionDigits:5}) : '—';
  const options = (id, pairs) => el(id).replaceChildren(...pairs.map(([text,value])=>new Option(text,value)));
  function message(text){el('status').textContent=text;el('status').hidden=!text}
  function install(data){
    const rows=data.applications || [data];
    if(!rows.length || rows.some(r=>!r.scales?.length || !r.scales[0].calltree))throw Error('文件缺少调用树数据');
    reports=rows;
    options('app',[...new Set(rows.map(r=>r.application))].map(n=>[n.toUpperCase(),n]));
    selectApp();
  }
  const appReports=()=>reports.filter(r=>r.application===el('app').value);
  function selectApp(){
    const rows=appReports();
    options('series',rows.map((r,i)=>[mode(r)==='single'?'单次采集':modes[mode(r)]+'系列',i]));
    tabs.forEach(b=>b.disabled=b.dataset.tab!=='balance'&&!rows.some(r=>mode(r)===b.dataset.tab&&r.sample_scalability?.tree));
    openTab('balance');
  }
  function openTab(next){
    tab=next;
    tabs.forEach(b=>{if(b.dataset.tab===tab)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current')});
    el('controls').hidden=tab!=='balance';
    el('series').hidden=appReports().length===1;
    report=tab==='balance'?appReports()[Number(el('series').value)]:appReports().find(r=>mode(r)===tab);
    if(tab==='balance'){
      options('scale',report.scales.map((p,i)=>[p.processes+' 进程',i]));
      el('scale').selectedIndex=report.scales.length-1;
    }
    loadTree();
  }
  function loadTree(){
    point=report.scales[Number(el('scale').value)||0];
    balances=new Map((point.sample_balance?.items||[]).map(row=>[row.node_id,row.pct_nonzero]));
    root=tab==='balance'?point.calltree:report.sample_scalability.tree;
    expanded=new Set();let n=root;
    while(n){expanded.add(n);n=n.children?.length===1?n.children[0]:null}
    rankings();selected=root;el('scope').value='total_samples';message('');renderTree();details([root.name]);
  }
  function rankings(){
    el('ranked').hidden=tab==='balance';el('ranking').replaceChildren();
    if(tab==='balance')return;
    const nodes=new Map();
    function index(n,chain){
      const next=[...chain,n];
      nodes.set(JSON.stringify([next.slice(1).map(x=>x.name),n.library||'']),next);
      (n.children||[]).forEach(c=>index(c,next));
    }
    index(root,[]);
    for(const item of report.sample_scalability.bottlenecks||[]){
      if(!item.significant)continue;
      const path=item.path[0]==='[root]'?item.path.slice(1):item.path;
      const chain=nodes.get(JSON.stringify([path,item.library||'']));
      const b=document.createElement('button');b.textContent=item.name+' · '+fmt(item.loss_s)+' 核秒';b.title=path.join(' → ');b.disabled=!chain;
      b.onclick=()=>{chain.forEach(n=>expanded.add(n));selected=chain.at(-1);renderTree();details(chain.map(n=>n.name));el('tree').querySelector('.active')?.scrollIntoView({block:'nearest'})};
      el('ranking').append(b);
    }
    if(!el('ranking').childElementCount)el('ranking').textContent='此系列未检出显著瓶颈';
  }  function renderTree(){
    const fragment=document.createDocumentFragment();
    function visit(node,path,depth){
      const row=document.createElement('div');row.className='row'+(selected===node?' active':'');row.style.setProperty('--d',depth);
      const children=node.children||[],toggle=document.createElement(children.length?'button':'span');
      toggle.className=children.length?'toggle':'leaf';
      if(children.length){
        toggle.textContent=expanded.has(node)?'▾':'▸';toggle.setAttribute('aria-expanded',expanded.has(node));toggle.setAttribute('aria-label','展开或折叠 '+node.name);
        toggle.onclick=()=>{if(expanded.has(node))expanded.delete(node);else expanded.add(node);renderTree()};
      }
      const name=document.createElement('button');name.className='fn';name.textContent=depth?node.name:'全程序';name.title=path.join(' → ');
      name.onclick=()=>{selected=node;if(children.length)expanded.add(node);renderTree();details(path)};
      const metric=document.createElement('span');metric.className='value';
      metric.textContent=tab==='balance'?fmt(node.total_pct)+'% 样本':fmt(depth?node.total_loss_s:report.sample_scalability.summary?.total_loss_s)+' 核秒损失';
      row.append(toggle,name,metric);fragment.append(row);
      if(expanded.has(node))children.forEach(c=>visit(c,[...path,c.name],depth+1));
    }
    visit(root,[root.name],0);el('tree').replaceChildren(fragment);
  }
  function table(head,rows){
    const t=document.createElement('table'),h=t.createTHead().insertRow(),body=t.createTBody();
    head.forEach(v=>{const cell=document.createElement('th');cell.textContent=v;h.append(cell)});
    rows.forEach(values=>{const r=body.insertRow();values.forEach(v=>r.insertCell().textContent=v)});
    el('table').replaceChildren(t);
  }
  function plot(xs,series,unit,bars){
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    const w=Math.max(320,el('chart').clientWidth),h=216,left=64,right=22,top=16,base=h-30;
    svg.setAttribute('viewBox',`0 0 ${w} ${h}`);svg.setAttribute('role','img');svg.setAttribute('aria-label',el('title').textContent);
    function add(tag,attrs,text){const e=document.createElementNS(svg.namespaceURI,tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);if(text!==undefined)e.textContent=text;svg.append(e);return e}
    const width=w-left-right,step=width/xs.length,x=i=>left+step*(i+.5);
    const max=Math.max(...series.flatMap(s=>s.values.filter(Number.isFinite)),0)||1;
    const y=v=>base-(base-top)*v/max;
    for(let i=0;i<=4;i++){const v=max*i/4;add('line',{x1:left,x2:w-right,y1:y(v),y2:y(v),stroke:'#dfE7eb'});add('text',{x:left-6,y:y(v)+4,'text-anchor':'end'},fmt(v)+unit)}
    xs.forEach((v,i)=>{if(i%Math.max(1,Math.ceil(xs.length/(width/48)))===0||i===xs.length-1)add('text',{x:x(i),y:base+19,'text-anchor':'middle'},v)});
    const legend=document.createElement('div');legend.className='legend';
    series.forEach(({label,color,values},s)=>{
      const text=document.createElement('span');text.textContent=(s?'┄ ':'━ ')+label;text.style.color=color;legend.append(text);
      let path='',connected=false;
      values.forEach((v,i)=>{if(!Number.isFinite(v)){connected=false;return}
        if(bars)add('rect',{x:x(i)-step*.32,y:y(v),width:step*.64,height:base-y(v),fill:color});
        else{path+=(connected?'L':'M')+x(i)+' '+y(v);connected=true;add('circle',{cx:x(i),cy:y(v),r:3,fill:color})}
      });
      if(!bars)add('path',{d:path,fill:'none',stroke:color,'stroke-width':2,'stroke-dasharray':s?'6 4':'none'});
    });
    el('chart').replaceChildren(svg,legend);
  }
  let lastPath=[];
  function details(path){
    lastPath=path;const name=selected===root?'全程序':selected.name;
    el('path').textContent=path.slice(1).join(' → ');
    el('scope').hidden=tab==='balance'||selected===root;
    if(tab==='balance'){
      el('title').textContent=name+' · 各 rank 样本占比';
      if(!balances.has(selected.node_id)){el('chart').textContent='此节点缺少逐 rank 数据';el('table').replaceChildren();return}
      const ranks=Array.from({length:point.sample_balance.num_ranks},(_,i)=>i),sparse=new Map(balances.get(selected.node_id));
      const values=ranks.map(i=>sparse.get(i)||0);
      plot(ranks,[{label:'占各 rank 总样本的比例',color:'#387b94',values}], '%',true);
      table(['Rank','样本占比'],ranks.map((r,i)=>[r,fmt(values[i])+'%']));return;
    }
    const sc=report.sample_scalability,whole=selected===root,points=report.scaling?.points||[];
    const procs=whole?points.map(p=>p.processes):sc.scales.map(s=>s.procs);
    const times=whole?points.map(p=>p.baseline_s):sc.scales.map((s,i)=>{
      const samples=selected[el('scope').value]?.[i];return Number.isFinite(samples)&&Number.isFinite(s.seconds_per_sample)?samples*s.seconds_per_sample/s.procs:null});
    const ideal=whole?points.map(p=>p.ideal_s):procs.map(p=>times[0]>0?times[0]*(tab==='strong'?procs[0]/p:1):null);
    el('title').textContent=name+' · '+modes[tab]+'趋势';
    if(!procs.length){el('chart').textContent='此报告缺少无采集基线';el('table').replaceChildren();return}
    plot(procs.map(p=>'P'+p),[{label:whole?'无采集基线':'函数耗时估计（每进程）',color:'#26758a',values:times},{label:'理想耗时',color:'#a36b30',values:ideal}],'s',false);
    const heads=['进程数',whole?'基线耗时 / s':'函数耗时 / s','理想耗时 / s'];
    if(whole)heads.push('并行效率','重复范围 / s');
    table(heads,procs.map((p,i)=>{const row=[p,fmt(times[i]),fmt(ideal[i])];if(whole)row.push(fmt(points[i].efficiency*100)+'%',(points[i].baseline_range_s||[]).map(fmt).join(' – '));return row}));
  }
  tabs.forEach(b=>b.onclick=()=>openTab(b.dataset.tab));
  el('app').onchange=selectApp;el('series').onchange=()=>openTab('balance');el('scale').onchange=loadTree;el('scope').onchange=()=>details(lastPath);
  window.addEventListener('resize',()=>{if(selected)details(lastPath)});
  el('file').onchange=async e=>{try{install(JSON.parse(await e.target.files[0].text()))}catch(err){message(err.message)}};
  if(window.PERFLOW_REPORT_BUNDLE)install(window.PERFLOW_REPORT_BUNDLE);else message('请选择 bottlenecks.json');
})();
