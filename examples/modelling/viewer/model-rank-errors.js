/* Paired per-rank partition diagnostics; never interpret clock offsets as work. */
(() => {
  const get = id => document.getElementById(id);
  let payload = null, measurement = null, paired = [], activeRank = 'all', bars = [];
  const valid = value => Number.isFinite(value);
  const fmt = (value, digits = 3) => valid(value) ? value.toFixed(digits) : '—';
  const difference = (actual, predicted) => ({actual, predicted, seconds: predicted - actual,
    percent: actual > 0 ? 100 * (predicted / actual - 1) : null});
  function totals(track, labels) {
    let compute = 0, mpi = 0;
    for (const record of track.records) {
      const value = record[1] - record[0];
      if (labels[record[2]].category === 'compute') compute += value;
      else if (labels[record[2]].category === 'mpi') mpi += value;
    }
    return {compute, mpi, total: compute + mpi};
  }
  function currentRows() {
    const metric = get('mt-error-metric').value, unit = get('mt-error-unit').value;
    const rows = paired.map(pair => ({rank: pair.rank, ...pair[metric]}));
    for (const row of rows) row.value = unit === 'percent' ? row.percent : row.seconds * 1000;
    return rows.sort(get('mt-error-sort').value === 'rank' ? (a, b) => a.rank - b.rank :
      (a, b) => (valid(b.value) ? Math.abs(b.value) : -1) - (valid(a.value) ? Math.abs(a.value) : -1) || a.rank - b.rank);
  }
  function render() {
    if (!payload) return;
    const rows = currentRows(), unit = get('mt-error-unit').value;
    const metric = get('mt-error-metric').selectedOptions[0].textContent;
    const finite = rows.map(row => row.percent).filter(valid);
    const maximum = finite.length ? Math.max(...finite.map(Math.abs)) : null;
    get('mt-error-summary').textContent = payload.application + ' · 实测第 ' + measurement.repetition + ' 组 · ' +
      '可配对 rank ' + paired.length + ' / 全部 ' + payload.processes + '（仅已导出范围） · ' + metric +
      ' · 最大绝对相对误差 ' + fmt(maximum, 2) + (maximum === null ? '' : '%') +
      (activeRank === 'all' ? '' : ' · Timeline 当前筛选 rank ' + activeRank) + '。实测耗时为零时相对误差留空，可切换耗时差查看。';
    const table = get('mt-error-table'); table.replaceChildren();
    const header = table.createTHead().insertRow();
    for (const title of ['rank', '实测区段合计(s)', '预测区段合计(s)', '预测－实测(ms)', '相对误差(%)']) {
      const th = document.createElement('th'); th.scope = 'col'; th.textContent = title; header.appendChild(th);
    }
    const body = table.createTBody();
    for (const row of rows) {
      const tr = body.insertRow(); tr.dataset.rank = row.rank;
      tr.classList.toggle('selected', String(row.rank) === activeRank);
      const button = document.createElement('button'); button.textContent = 'rank ' + row.rank;
      button.onclick = () => window.selectModelErrorRank(row.rank);
      tr.insertCell().appendChild(button);
      for (const value of [fmt(row.actual, 6), fmt(row.predicted, 6), fmt(row.seconds * 1000), fmt(row.percent, 2)])
        tr.insertCell().textContent = value;
    }
    const node = get('mt-error-canvas'), width = node.getBoundingClientRect().width || 800;
    const height = Math.max(90, 38 + rows.length * 29), ratio = devicePixelRatio || 1;
    node.width = Math.round(width * ratio); node.height = Math.round(height * ratio); node.style.height = height + 'px';
    const ctx = node.getContext('2d'); ctx.scale(ratio, ratio);
    const left = width < 500 ? 62 : 94, right = width < 500 ? 52 : 84, plot = width - left - right;
    const center = left + plot / 2, maximumValue = Math.max(1e-9, ...rows.map(row => valid(row.value) ? Math.abs(row.value) : 0));
    const x = value => center + value / maximumValue * plot * .44;
    ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, width, height); ctx.font = '10px Segoe UI';
    ctx.textBaseline = 'middle'; ctx.fillStyle = '#708492';
    for (const value of [-maximumValue, 0, maximumValue]) {
      const px = value === 0 ? center : x(value);
      ctx.strokeStyle = value === 0 ? '#91a7b4' : '#e4ebf0'; ctx.beginPath(); ctx.moveTo(px, 25); ctx.lineTo(px, height - 4); ctx.stroke();
      ctx.textAlign = 'center';
      ctx.fillText(fmt(value, Math.abs(value) < .1 && value !== 0 ? 4 : 2) + (unit === 'percent' ? '%' : ' ms'), px, 12);
    }
    bars = rows.map((row, index) => {
      const y = 30 + index * 29;
      if (String(row.rank) === activeRank) { ctx.fillStyle = '#edf5f7'; ctx.fillRect(0, y, width, 27); }
      ctx.fillStyle = '#526c7e'; ctx.textAlign = 'left'; ctx.fillText('rank ' + row.rank, 8, y + 13);
      if (valid(row.value)) {
        const end = x(row.value); ctx.fillStyle = row.value >= 0 ? '#c18b65' : '#719dbb';
        ctx.fillRect(Math.min(center, end), y + 5, Math.max(1, Math.abs(end - center)), 16);
        ctx.textAlign = row.value >= 0 ? 'left' : 'right'; ctx.fillStyle = '#526c7e';
        ctx.fillText(fmt(row.value, 2), end + (row.value >= 0 ? 5 : -5), y + 13);
      } else { ctx.fillStyle = '#8897a2'; ctx.textAlign = 'left'; ctx.fillText('无有效基准', center + 6, y + 13); }
      return {rank: row.rank, y};
    });
    node.setAttribute('aria-label', metric + '各 rank 预测误差，' + rows.length + ' 个可配对进程，单位' + (unit === 'percent' ? '百分比' : '毫秒'));
  }
  window.renderModelRankErrors = (next, current, rank = 'all') => {
    activeRank = String(rank);
    if (payload !== next || measurement !== current) {
      payload = next; measurement = current;
      const actual = new Map(current.tracks.map(track => [track.rank, totals(track, next.labels)]));
      paired = next.prediction.tracks.filter(track => actual.has(track.rank)).map(track => {
        const observed = actual.get(track.rank), predicted = totals(track, next.labels), result = {rank: track.rank};
        for (const metric of ['total', 'compute', 'mpi']) result[metric] = difference(observed[metric], predicted[metric]);
        return result;
      });
    }
    render();
  };
  for (const id of ['mt-error-metric', 'mt-error-unit', 'mt-error-sort']) get(id).onchange = render;
  get('mt-error-all').onclick = () => window.selectModelErrorRank('all');
  get('mt-error-canvas').onclick = event => {
    const y = event.clientY - event.currentTarget.getBoundingClientRect().top;
    const bar = bars.find(item => y >= item.y && y < item.y + 29);
    if (bar) window.selectModelErrorRank(bar.rank);
  };
  window.addEventListener('resize', render);
})();
