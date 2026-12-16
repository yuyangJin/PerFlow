/* Function trends use the selected call path and the report's existing times. */
(() => {
  const get = id => document.getElementById(id);
  const valid = value => typeof value === 'number' && Number.isFinite(value) && value >= 0;
  const format = value => valid(value) ? value.toFixed(6) : '—';
  const canonical = path => path?.[0] === '[root]' ? path.slice(1) : (path || []);
  const keyOf = item => JSON.stringify([canonical(item.path), item.library || '']);
  let report = null;
  let selected = null;
  let nodes = new Map();
  let ranked = new Map();
  let lastWidth = 0;

  function highlight() {
    const key = selected ? keyOf(selected) : null;
    document.querySelectorAll('[data-scal-trend-key]').forEach(row => {
      row.classList.toggle('scal-trend-selected', row.dataset.scalTrendKey === key);
    });
  }

  function calibrated(samples) {
    return report.scales.map((scale, i) => valid(samples?.[i]) &&
      valid(scale.seconds_per_sample) && scale.procs > 0
      ? samples[i] * scale.seconds_per_sample / scale.procs : null);
  }

  function values() {
    const key = keyOf(selected);
    const node = nodes.get(key);
    const item = ranked.get(key);
    if (selected.scope === 'self' && item?.time_per_proc_s) {
      return report.scales.map((_, i) => valid(item.time_per_proc_s[i]) ? item.time_per_proc_s[i] : null);
    }
    return calibrated(selected.scope === 'self' ? node?.self_samples : node?.total_samples);
  }

  function legend(items) {
    get('scalTrendLegend').replaceChildren();
    for (const [text, color] of items) {
      const item = document.createElement('span');
      item.className = 'legend-item';
      const swatch = document.createElement('span');
      swatch.className = 'swatch';
      swatch.style.background = color;
      item.append(swatch, document.createTextNode(text));
      get('scalTrendLegend').appendChild(item);
    }
  }

  function table(headers, rows) {
    const host = get('scalScaleTable');
    host.replaceChildren();
    const head = host.createTHead().insertRow();
    headers.forEach(text => {
      const cell = document.createElement('th');
      cell.scope = 'col';
      cell.textContent = text;
      head.appendChild(cell);
    });
    const body = host.createTBody();
    rows.forEach(values => {
      const row = body.insertRow();
      values.forEach(value => { row.insertCell().textContent = value; });
    });
  }

  function drawFunction(times, ideal) {
    const canvas = get('scalChart');
    const dpr = window.devicePixelRatio || 1;
    const width = canvas.clientWidth || 440;
    const height = Math.round(width * 230 / 440);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const left = 64, right = 16, top = 20, bottom = 36;
    const plotWidth = width - left - right, plotHeight = height - top - bottom;
    const maximum = Math.max(...times.filter(valid), ...ideal.filter(valid)) * 1.18 || 1;
    const x = i => left + plotWidth * (i + .5) / times.length;
    const y = value => top + plotHeight * (1 - value / maximum);
    ctx.font = '11px ui-monospace, Menlo, Consolas, monospace';
    for (let i = 0; i <= 4; i++) {
      const value = maximum * i / 4;
      ctx.strokeStyle = '#213047';
      ctx.beginPath(); ctx.moveTo(left, y(value)); ctx.lineTo(width - right, y(value)); ctx.stroke();
      ctx.fillStyle = '#8aa0b6'; ctx.textAlign = 'right'; ctx.textBaseline = 'middle';
      ctx.fillText((value !== 0 && value < .01 ? value.toExponential(1) : value.toFixed(value < 1 ? 3 : 1)) + 's', left - 6, y(value));
    }
    function line(series, color, dashed) {
      ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.setLineDash(dashed ? [5, 4] : []);
      ctx.beginPath();
      let connected = false;
      series.forEach((value, i) => {
        if (!valid(value)) { connected = false; return; }
        if (connected) ctx.lineTo(x(i), y(value)); else ctx.moveTo(x(i), y(value));
        connected = true;
      });
      ctx.stroke(); ctx.setLineDash([]);
    }
    line(ideal, '#e8c785', true);
    const color = selected.category === 'communication' ? '#f2b987' : '#a8c8ef';
    line(times, color, false);
    times.forEach((value, i) => {
      ctx.textAlign = 'center'; ctx.textBaseline = 'top'; ctx.fillStyle = '#cbd8eb';
      ctx.fillText('P=' + report.scales[i].procs, x(i), top + plotHeight + 8);
      if (!valid(value)) return;
      ctx.fillStyle = color;
      ctx.beginPath(); ctx.arc(x(i), y(value), 4, 0, Math.PI * 2); ctx.fill();
      ctx.textBaseline = 'bottom';
      ctx.fillText(value < .01 ? value.toExponential(1) + 's' : value.toFixed(3) + 's', x(i), y(value) - 7);
    });
    canvas.setAttribute('aria-label', selected.name + ' · ' + (selected.scope === 'self' ? '自身' : '含子调用') + '每进程耗时趋势');
  }

  function render() {
    if (!report) return;
    const scope = get('scalTrendScope');
    scope.disabled = !selected;
    get('scalTrendReset').disabled = !selected;
    if (!selected) {
      get('scalTrendTitle').textContent = '各规模概览 · 全程序';
      get('scalTrendPath').textContent = '点击右侧函数或上方调用树，查看该调用路径的耗时趋势。';
      get('scalTrendNote').textContent = '当前显示全程序；上方概览指标始终对应全程序。';
      legend([['计算', '#6ee7ff'], ['通信', '#fb7185'], ['并行效率', '#fbbf24'], ['虚线：理想效率 100%', '#a48d47']]);
      drawScalabilityChart(get('scalChart'), report);
      get('scalChart').setAttribute('aria-label', '全程序每进程时间与并行效率');
      table(['进程数', '每进程时间', '总核时', '并行效率', '通信占比'], report.scales.map(scale => [
        scale.procs, fmtNum(scale.time_per_proc_s, 3) + ' s', fmtNum(scale.core_time_s, 1) + ' s',
        fmtNum(100 * scale.efficiency, 1) + '%', fmtNum(scale.comm_pct, 1) + '%']));
    } else {
      const node = nodes.get(keyOf(selected));
      scope.querySelector('[value="inclusive"]').disabled = !node?.total_samples;
      scope.value = selected.scope;
      const times = values();
      const base = times[0];
      const comparable = valid(base) && base > 0;
      const ideal = report.scales.map(scale => comparable ? base * (report.mode === 'strong' ? report.scales[0].procs / scale.procs : 1) : null);
      get('scalTrendTitle').textContent = '函数趋势 · ' + selected.name;
      get('scalTrendPath').textContent = canonical(selected.path).join(' → ') + (selected.library ? ' · ' + selected.library : '');
      const scopeText = selected.scope === 'self' ? '自身耗时' : '含子调用耗时';
      const basis = report.mode === 'strong' ? '按进程数反比下降' : '每进程耗时不变';
      get('scalTrendNote').textContent = '当前为所选调用路径的' + scopeText + '，按报告采样权重校准；' +
        (comparable ? '虚线以首规模为基准，理想' + (report.mode === 'strong' ? '强' : '弱') + '扩展应' + basis + '。' : '首规模耗时为零或缺失，暂不绘制理想线及基准倍数。') +
        ' 上方概览指标仍对应全程序。';
      legend([[scopeText + '（每进程）', selected.category === 'communication' ? '#f2b987' : '#a8c8ef'], ['理想扩展耗时（虚线）', '#e8c785']]);
      drawFunction(times, ideal);
      table(['进程数', '所选函数(s/进程)', '理想耗时(s)', '相对首规模'], report.scales.map((scale, i) => [
        scale.procs, format(times[i]), format(ideal[i]), comparable && valid(times[i]) ? (times[i] / base).toFixed(3) + '×' : '—']));
    }
    highlight();
  }

  window.renderScalabilityTrend = next => {
    if (report !== next) {
      report = next; selected = null; nodes = new Map(); ranked = new Map();
      function visit(node, path) {
        const current = [...path, node.name];
        nodes.set(keyOf({path: current, library: node.library}), node);
        (node.children || []).forEach(child => visit(child, current));
      }
      if (report.tree) visit(report.tree, []);
      (report.bottlenecks || []).forEach(item => ranked.set(keyOf(item), item));
    }
    render();
  };
  window.bindScalabilityTrendRow = (row, item) => {
    row.dataset.scalTrendKey = keyOf(item);
    row.classList.toggle('scal-trend-selected', !!selected && keyOf(selected) === keyOf(item));
    row.onclick = () => {
      if (!report) return;
      if (!canonical(item.path).length) { selected = null; render(); return; }
      const node = nodes.get(keyOf(item));
      selected = {...item, category: node?.category || item.category};
      render();
      if (item.scope === 'self') window.revealScalabilityTree?.(item);
    };
  };
  get('scalTrendReset').onclick = () => { selected = null; render(); };
  get('scalTrendScope').onchange = () => {
    if (selected) { selected.scope = get('scalTrendScope').value; render(); }
  };
  new ResizeObserver(() => {
    const width = get('scalChart').clientWidth;
    if (width !== lastWidth && width > 0) { lastWidth = width; render(); }
  }).observe(get('scalChart').parentElement);
})();
