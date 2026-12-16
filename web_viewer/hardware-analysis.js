/* Hardware evidence extends the original call-tree viewer; no replacement UI. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const viewer = window.PerFlowCallTreeViewer;
  const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const valid = value => typeof value === 'number' && Number.isFinite(value);
  const format = (value, digits = 3) => valid(value) ? value.toLocaleString('zh-CN', {maximumFractionDigits:digits}) : '—';
  const percent = value => valid(value) ? format(value * 100, 2) + '%' : '—';
  const fields = {
    ipc:['IPC','指令 / 周期',3], cache_mpki:['MPKI','未命中 / 千指令',3],
    instructions:['退休指令数','指令',0], cycles:['CPU 周期数','周期',0],
    cache_misses:['通用缓存未命中','次',0], instruction_cost_ns:['每指令计算成本','ns / 指令',4],
    compute_s:['MPI 外计算区间','秒',4], mpi_s:['MPI 调用时间（含等待）','秒',4]
  };
  let reports = [], applications = [], report = null, point = null, rank = 'all', node = null;
  const modeOf = item => item.scaling?.mode || item.protocol?.scaling || 'unknown';
  const modeName = mode => ({strong:'强扩展 · 总问题规模固定',weak:'弱扩展 · 每进程工作量固定',unknown:'已有 trace'})[mode] || mode;
  const workName = unit => ({elements:'网格单元',rows:'矩阵行',atoms:'原子','grid cells':'网格单元'})[unit] || unit;

  function treeIdentity(root) {
    const values = [];
    function walk(item, path) {
      const next = [...path, item.name, item.library];
      values.push([next, item.node_id, item.self_samples, item.total_samples]);
      for (const child of item.children || []) walk(child, next);
    }
    if (root) walk(root, []);
    return JSON.stringify(values);
  }
  function validate(value) {
    const incoming = value?.applications || [value];
    if (!Array.isArray(incoming) || !incoming.length) throw Error('报告中没有应用数据。');
    const keys=new Set();
    for (const item of incoming) {
      if (item?.schema !== 1 || !item.application || !Array.isArray(item.scales) || !item.scales.length) throw Error('请导入脚本输出的 bottlenecks.json。');
      const key=JSON.stringify([item.application,modeOf(item)]);
      if(keys.has(key))throw Error('同一应用、同一扩展方式存在重复报告。');
      keys.add(key);
      for (const scale of item.scales) {
        if (!Number.isInteger(scale.processes) || scale.processes < 1 || !scale.calltree || !scale.sample_balance) throw Error('报告缺少调用树、进程数或节点均衡性数据。');
        if (scale.sample_balance.num_ranks !== scale.processes) throw Error('报告中的调用树 rank 数与进程规模不一致。');
        if (scale.metrics) {
          const rows = scale.metrics.ranks;
          if (!Array.isArray(rows) || rows.length !== scale.processes || new Set(rows.map(row => row.rank)).size !== scale.processes || rows.some(row => !Number.isInteger(row.rank) || row.rank < 0 || row.rank >= scale.processes || !valid(row.ipc) || !valid(row.cache_mpki) || !valid(row.coverage) || row.coverage < .99)) throw Error('硬件计数 rank 集合、指标或有效覆盖率不完整。');
        }
      }
    }
    return incoming;
  }
  function populateModes(preferred) {
    const app=applications[Number($('hardwareApp').value)||0];
    const candidates=reports.filter(item=>item.application===app);
    const modes=[...new Set(candidates.map(modeOf))].sort();
    $('hardwareScaling').innerHTML=modes.map(mode=>`<option value="${escape(mode)}">${escape(modeName(mode))}</option>`).join('');
    if(modes.includes(preferred))$('hardwareScaling').value=preferred;
    $('hardwareScaling').disabled=modes.length<2;
    $('scalModeSelect').innerHTML=$('hardwareScaling').innerHTML;
    $('scalModeSelect').disabled=$('hardwareScaling').disabled;
    report=candidates.find(item=>modeOf(item)===$('hardwareScaling').value);
    populateScales();
  }
  function changeMode(mode) {
    $('hardwareScaling').value=mode;
    report=reports.find(item=>item.application===applications[Number($('hardwareApp').value)||0]&&modeOf(item)===mode);
    populateScales();apply();
  }
  function populateScales() {
    $('hardwareScale').innerHTML = report.scales.map((scale, index) => `<option value="${index}">P${scale.processes}</option>`).join('');
    $('hardwareScale').disabled = report.scales.length === 1;
    const preferred=report.scales.findIndex(scale=>scale.processes===8);
    if(preferred>=0)$('hardwareScale').value=String(preferred);
  }
  function apply(options = {}) {
    const next = report.scales[Number($('hardwareScale').value) || 0];
    if (options.preserveTree && treeIdentity(viewer.state.calltree) !== treeIdentity(next.calltree)) throw Error('调用树与硬件报告中的调用树不同，拒绝混用。请单独导入完整报告。');
    if (options.preserveTree && viewer.state.nodeImbalance && viewer.state.nodeImbalance.num_ranks !== next.processes) throw Error('节点均衡性与硬件报告的 rank 数不同。');
    point = next; rank = 'all'; node = null;
    $('hardwareRank').innerHTML = '<option value="all">所有进程</option>' + Array.from({length:point.processes}, (_, i) => `<option value="${i}">${i}</option>`).join('');
    const metadata = report.sample_scalability;
    viewer.load({calltree:point.calltree, nodeImbalance:point.sample_balance,
      scalability:metadata?.scales?.length >= 2 ? metadata : null}, options);
    render();
  }
  function load(value, options = {}) {
    const incoming = validate(value);
    reports = incoming; report = reports[0];applications=[...new Set(reports.map(item=>item.application))];
    if(options.preserveTree){
      const identity=treeIdentity(viewer.state.calltree);
      report=reports.find(item=>item.scales.some(scale=>treeIdentity(scale.calltree)===identity))||report;
    }
    $('hardwareApp').innerHTML = applications.map((name, index) => `<option value="${index}">${escape(name)}</option>`).join('');
    $('hardwareApp').disabled = applications.length === 1;
    $('hardwareApp').value=String(applications.indexOf(report.application));
    populateModes(modeOf(report));
    if(options.preserveTree){
      const identity=treeIdentity(viewer.state.calltree);
      const matching=report.scales.findIndex(scale=>treeIdentity(scale.calltree)===identity);
      if(matching>=0)$('hardwareScale').value=String(matching);
    }
    try { apply(options); $('hardwareErr').textContent = ''; }
    catch (error) { clear(); throw error; }
  }
  function clear() {
    reports = [];applications=[]; report = point = node = null; rank = 'all';
    $('hardwareContent').hidden = true; $('hardwareEmpty').hidden = false;
    $('hardwareEmpty').textContent = '尚未导入硬件分析数据。原调用树、节点详情及均衡图可独立使用。';
    $('hardwareApp').innerHTML = ''; $('hardwareScale').innerHTML = '';
    $('hardwareApp').disabled = $('hardwareScale').disabled = $('hardwareExport').disabled = true;
    for(const id of ['hardwareScaling','scalModeSelect']){$(id).innerHTML='';$(id).disabled=true;}
    $('scalModeHint').textContent='';$('scalBaselineChart').innerHTML='';
    $('scalModeComparison').hidden=true;$('scalModeComparison').innerHTML='';
    $('hardwareRank').innerHTML = '<option value="all">所有进程</option>';
    $('hardwareSource').textContent = '可导入 bottlenecks.json，显示已有硬件计数及分析依据。';
    $('hardwareErr').textContent = '';
    $('scalBaselineBox').hidden=true;$('scalBaselineTable').innerHTML='';
    $('reportCoverage').textContent='';
  }
  function context() {
    const target = $('hardwareNodeContext');
    const scope = rank === 'all' ? '全部 rank' : `rank ${rank}`;
    target.textContent = (node ? `当前调用树节点：${node.name}。` : '可在上方选择调用树节点。') +
      `硬件图表当前范围：${scope}。这些 PMU 数据覆盖主线程在已包装 MPI 调用之外的区间；不是逐函数计数，不能将进程 IPC/MPKI 回填为所选函数的指标。`;
  }
  function chart(rows) {
    const key = $('hardwareMetric').value, [title, unit] = fields[key];
    $('hardwareChartTitle').textContent = `各 rank 的 ${title} · ${unit}`;
    const width = 640, height = 250, left = 66, right = 20, top = 25, bottom = 37;
    let reference = null;
    if (key === 'ipc') reference = report.calibration?.compute?.ipc;
    if (key === 'cache_mpki') reference = report.calibration?.compute?.cache_mpki;
    const values = rows.map(row => row[key]).filter(valid);
    const maximum = Math.max(...values, valid(reference) ? reference : 0, .0001) * 1.15;
    const y = value => height - bottom - value / maximum * (height - top - bottom);
    const compact = value => value >= 1e9 ? format(value / 1e9, 1) + 'G' : value >= 1e6 ? format(value / 1e6, 1) + 'M' : value >= 1e3 ? format(value / 1e3, 1) + 'k' : format(value, 2);
    let body = '';
    for (let i = 0; i <= 4; i++) {
      const value = maximum * i / 4;
      body += `<line class="hw-gridline" x1="${left}" x2="${width-right}" y1="${y(value)}" y2="${y(value)}"/><text x="${left-8}" y="${y(value)+4}" text-anchor="end">${escape(compact(value))}</text>`;
    }
    const step = (width - left - right) / rows.length;
    rows.forEach((row, index) => {
      const value = valid(row[key]) ? row[key] : 0;
      const selected = rank === 'all' || Number(rank) === row.rank;
      body += `<rect data-rank="${row.rank}" x="${left+(index+.16)*step}" y="${y(value)}" width="${Math.max(step*.68,1)}" height="${height-bottom-y(value)}" rx="2" fill="${selected?'#6ee7ff':'#3d5971'}"><title>rank ${row.rank} · ${escape(title)}: ${escape(format(row[key],6))} ${escape(unit)}</title></rect>`;
      if (rows.length <= 32 || index % Math.ceil(rows.length/32) === 0) body += `<text x="${left+(index+.5)*step}" y="${height-14}" text-anchor="middle">${row.rank}</text>`;
    });
    if (valid(reference)) body += `<line x1="${left}" x2="${width-right}" y1="${y(reference)}" y2="${y(reference)}" stroke="#a78bfa" stroke-dasharray="5 4"><title>同平台计算对照: ${escape(format(reference,6))}</title></line>`;
    $('hardwareChart').innerHTML = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${escape(title)} 各 rank 分布">${body}</svg>`;
    $('hardwareChart').querySelectorAll('[data-rank]').forEach(bar => bar.onclick = () => selectRank(bar.dataset.rank));
  }
  function selectRank(value) {
    rank = String(value); $('hardwareRank').value = rank;
    viewer.selectRank(rank === 'all' ? null : Number(rank));
    render();
  }
  function render() {
    if (!report || !point) return;
    const batch=report.protocol?.source_batches?.find(item=>item.scales.includes(point.processes));
    $('scalModeSelect').value=modeOf(report);
    $('scalModeHint').textContent=report.application+' · '+modeName(modeOf(report));
    const experiments=reports.filter(item=>item.application===report.application);
    $('scalModeComparison').hidden=experiments.length<2;
    if(experiments.length>=2){
      $('scalModeComparison').innerHTML='<table class="hw-table"><thead><tr><th>实验</th><th>进程规模</th><th>工作量约束</th><th>最大规模效率</th></tr></thead><tbody>'+experiments.map(item=>{
        const mode=modeOf(item),first=item.scales[0].problem,last=item.scaling?.points?.at(-1);
        const units=mode==='strong'?first?.work_units:first?.work_units_per_process;
        const work=first?format(units,0)+' '+workName(first.work_unit)+(mode==='weak'?' / 进程':'，总量固定'):'见各规模输入';
        return `<tr><td><button type="button" data-scaling-mode="${escape(mode)}" aria-pressed="${mode===modeOf(report)}">${mode==='strong'?'强扩展':'弱扩展'}</button></td><td>${item.scales.map(point=>point.processes).join(' → ')}</td><td>${escape(work)}</td><td>${percent(last?.efficiency)}</td></tr>`;
      }).join('')+'</tbody></table><p class="hint">点击实验切换下方完整分析。效率分别相对各系列最小进程数计算；两种实验的基准输入可能不同。</p>';
      $('scalModeComparison').querySelectorAll('[data-scaling-mode]').forEach(button=>button.onclick=()=>changeMode(button.dataset.scalingMode));
    }
    $('hardwareSource').textContent = `${report.application} · ${modeName(modeOf(report))} · P${point.processes} · 采集 ${batch?.collection_job ?? report.collection_job ?? '已有 trace'} · 分析 ${report.analysis_job ?? '—'}`;
    const baseline=report.scaling;
    const scalePoints=report.sample_scalability?.scales;
    $('reportCoverage').textContent=Array.isArray(scalePoints)&&scalePoints.length>=2
      ? `${report.application} · ${modeName(modeOf(report))}：可扩展性已加载 ${scalePoints.length} 个规模（${scalePoints.map(item=>item.procs).join(' → ')} 进程）；当前调用树 P${point.processes}。`
      : `${report.application}：当前调用树 P${point.processes}；本报告尚未提供可比的多规模采样数据。`;
    $('scalBaselineBox').hidden=!(baseline?.points?.length>=2&&baseline.available!==false);
    if(!$('scalBaselineBox').hidden){
      $('scalBaselineNote').textContent=(baseline.mode==='weak'?'弱扩展，局部问题规模固定。':'强扩展，全局问题规模固定。')+'仅使用未加载采集器的基线；范围为重复运行的实测范围。下方调用路径分析仍使用采集运行的归一化估计。'+(report.protocol?.hpcg_quick_path?'HPCG quick path 使用完整 MPI 启动至退出墙钟，包含启动成本，不是正式 HPCG 评分。':'');
      $('scalBaselineTable').innerHTML='<thead><tr>'+['进程数','总工作量','每进程工作量','无采样基线 / s','重复范围 / s','理想时间 / s','程序扩展效率'].map(value=>`<th>${escape(value)}</th>`).join('')+'</tr></thead><tbody>'+baseline.points.map(item=>{
        const problem=report.scales.find(scale=>scale.processes===item.processes)?.problem;
        return '<tr>'+[item.processes,problem?format(problem.work_units,0)+' '+workName(problem.work_unit):'—',problem?format(problem.work_units_per_process,2):'—',format(item.baseline_s,5),(item.baseline_range_s||[]).map(value=>format(value,5)).join(' – '),format(item.ideal_s,5),percent(item.efficiency)].map(value=>`<td>${escape(value)}</td>`).join('')+'</tr>';
      }).join('')+'</tbody>';
      baselineChart(baseline);
    }else{
      $('scalBaselineChart').innerHTML='';
    }
    const metrics = point.metrics, rows = metrics?.ranks || [];
    $('hardwareEmpty').hidden = !!rows.length; $('hardwareContent').hidden = !rows.length; $('hardwareExport').disabled = !rows.length;
    if (!rows.length) {
      $('hardwareEmpty').textContent = '本次输入只有调用栈采样，未提供 instructions/cycles/cache-misses。调用树、均衡性和原有交互已加载；需要硬件分析时，请导入带 PMU 计数的完整报告，或在分析脚本中指定已有 --counter-trace。';
      return;
    }
    const selected = rank === 'all' ? null : rows.find(row => row.rank === Number(rank));
    const entries = [
      ['IPC',format(selected?.ipc ?? metrics.ipc)], ['缓存 MPKI',format(selected?.cache_mpki ?? metrics.cache_mpki)],
      ['指令工作量 CV',selected ? '—' : percent(metrics.instruction_cv)],
      ['单位指令成本 CV',selected ? '—' : percent(metrics.unit_cost_cv)],
      ['PMU 最低有效覆盖',percent(selected?.coverage ?? Math.min(...rows.map(row => row.coverage)))]
    ];
    $('hardwareSummary').innerHTML = entries.map(([label,value]) => `<div class="hw-stat"><span>${escape(label)}</span><strong>${escape(value)}</strong></div>`).join('');
    chart(rows);
    const diagnosis = (point.diagnoses || []).filter(item => ['memory','balance'].includes(item.kind));
    const status = {candidate:'压力候选',detected:'检测到',not_detected:'未触发判据',insufficient_evidence:'证据不足'};
    $('hardwareDiagnosis').innerHTML = '<p class="hint">诊断按当前规模汇总；rank 选择改变图表高亮、单进程摘要和调用树展示。</p>' + diagnosis.map(item => `<article class="hw-diagnosis" data-status="${escape(item.status)}"><strong>${escape(item.title)}</strong><span class="hw-badge">${escape(status[item.status] || item.status)}</span><p>${escape(item.limitation)}</p><details><summary>实测证据、判据与建议</summary><pre>${escape(JSON.stringify(item.evidence,null,2))}</pre><p>${escape(item.suggestion)}</p></details></article>`).join('');
    const headers = ['Rank','CPU','IPC','MPKI','指令 / 10⁹','计算 / s','MPI / s','成本 ns/指令','PMU 覆盖'];
    const html = rows.map(row => `<tr data-rank="${row.rank}" class="${Number(rank)===row.rank&&rank!=='all'?'hw-selected':''}">${[row.rank,row.cpu,format(row.ipc),format(row.cache_mpki),format(row.instructions/1e9),format(row.compute_s,4),format(row.mpi_s,4),format(row.instruction_cost_ns,4),percent(row.coverage)].map(value => `<td>${escape(value)}</td>`).join('')}</tr>`).join('');
    $('hardwareTable').innerHTML = `<thead><tr>${headers.map(value=>`<th>${escape(value)}</th>`).join('')}</tr></thead><tbody>${html}</tbody>`;
    $('hardwareTable').querySelectorAll('[data-rank]').forEach(row => row.onclick = () => selectRank(row.dataset.rank));
    context();
    const calibration = report.calibration;
    const evidence = [
      `范围：${point.metrics.scope || '主线程，用户态，已包装 MPI 调用之外的计算区间。'}`,
      report.input_kind==='raw_trace' ? '图表及表格来自显式导入的已有 PMU/MPI 伴随记录；它可能是独立计数运行，未给调用树节点合成硬件计数。' : '图表和表格为第 1 轮各 rank；全局摘要与诊断使用报告中的重复汇总。',
      calibration ? `同平台计算对照作业 ${calibration.job_id}：IPC ${format(calibration.compute?.ipc,6)}，MPKI ${format(calibration.compute?.cache_mpki,6)}。紫色虚线表示相应参考值。` : '未导入同平台校准，展示实测硬件指标，硬件归因保留证据不足。',
      '通用 cache-misses 的映射由 CPU/内核决定；不直接等同于 LLC 缺失或已证实的 DRAM 带宽饱和。MPI 时间含等待，不能当作网络纯服务时间。',
      `原始输入：${report.collected_directory || '—'}`,
      `分析工具：${report.analysis_tools?.post || report.source_manifest?.post || '见分析记录'}；原始证据清单 ${report.evidence?.length ?? 0} 项。`
    ];
    $('hardwareEvidence').innerHTML = evidence.map(value => `<p>${escape(value)}</p>`).join('');
  }
  function exportCsv() {
    if (!point?.metrics) return;
    const columns = ['rank','host','cpu','ipc','cache_mpki','instructions','cycles','cache_misses','compute_s','mpi_s','instruction_cost_ns','coverage'];
    const quote = value => '"' + String(value ?? '').replace(/"/g,'""') + '"';
    const text = '\uFEFF' + [columns.join(','),...point.metrics.ranks.map(row => columns.map(key => quote(row[key])).join(','))].join('\r\n');
    const url = URL.createObjectURL(new Blob([text],{type:'text/csv;charset=utf-8'}));
    const anchor = document.createElement('a'); anchor.href=url; anchor.download=`hardware-P${point.processes}.csv`;anchor.click();setTimeout(()=>URL.revokeObjectURL(url),5000);
  }
  function baselineChart(baseline){
    const points=baseline.points,width=680,height=260,left=64,right=25,top=25,bottom=42;
    const logs=points.map(item=>Math.log2(item.processes)),lo=Math.min(...logs),hi=Math.max(...logs);
    const max=Math.max(...points.flatMap(item=>[item.baseline_s,item.ideal_s,...(item.baseline_range_s||[])])) * 1.12;
    const x=p=>left+(Math.log2(p)-lo)/(hi-lo||1)*(width-left-right);
    const y=t=>height-bottom-t/max*(height-top-bottom);
    let body='';
    for(let i=0;i<=4;i++){
      const value=max*i/4;
      body+=`<line class="hw-gridline" x1="${left}" x2="${width-right}" y1="${y(value)}" y2="${y(value)}"/><text x="${left-8}" y="${y(value)+4}" text-anchor="end">${format(value,2)}</text>`;
    }
    for(const [field,color,dash] of [['ideal_s','#a78bfa','6 4'],['baseline_s','#6ee7ff','']]){
      body+=`<polyline points="${points.map(item=>`${x(item.processes)},${y(item[field])}`).join(' ')}" fill="none" stroke="${color}" stroke-width="2" stroke-dasharray="${dash}"/>`;
    }
    points.forEach(item=>{
      const range=item.baseline_range_s||[item.baseline_s,item.baseline_s];
      body+=`<line x1="${x(item.processes)}" x2="${x(item.processes)}" y1="${y(range[0])}" y2="${y(range[1])}" stroke="#6ee7ff"/><circle cx="${x(item.processes)}" cy="${y(item.baseline_s)}" r="4" fill="#6ee7ff"><title>P${item.processes}：${format(item.baseline_s,6)} s；效率 ${percent(item.efficiency)}</title></circle><text x="${x(item.processes)}" y="${height-20}" text-anchor="middle">${item.processes}</text>`;
    });
    body+=`<text x="${left}" y="14">耗时 / s</text><text x="${width-right}" y="${height-2}" text-anchor="end">进程数（对数间距）</text>`;
    $('scalBaselineChart').innerHTML=`<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="无采样基线与理想扩展耗时">${body}</svg><p class="hint">青色：无采样器实测基线（竖线为重复范围） · 紫色虚线：当前扩展方式的理想耗时。效率参考各自系列最小进程数，两种实验的输入不同，不能直接把耗时相除。</p>`;
  }
  $('hardwareApp').onchange = () => { populateModes(modeOf(report)); apply(); };
  $('hardwareScaling').onchange=() => changeMode($('hardwareScaling').value);
  $('scalModeSelect').onchange=() => changeMode($('scalModeSelect').value);
  $('hardwareScale').onchange = () => apply();
  $('hardwareMetric').onchange = render;
  $('hardwareRank').onchange = () => selectRank($('hardwareRank').value);
  $('hardwareExport').onclick = exportCsv;
  $('hardwareReportFile').onchange = async event => {
    const file = event.target.files?.[0];if (!file) return;
    try { load(JSON.parse(await file.text())); }
    catch(error) { $('hardwareErr').textContent=error.message; }
  };
  window.PerFlowHardware = {load,clear,selectionChanged(value){ node=value; if(report&&point)context(); },get report(){return report;},get point(){return point;},get rank(){return rank;}};
  if (window.PERFLOW_REPORT_BUNDLE) {
    try { load(window.PERFLOW_REPORT_BUNDLE); }
    catch(error) { $('hardwareErr').textContent=error.message; }
  }
})();
