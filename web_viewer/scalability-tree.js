/* Display the backend's multi-scale tree without merging it with a single run. */
(() => {
  const byId = id => document.getElementById(id);
  let source = null;
  let expanded = new Set();
  let entries = [];
  let rootEntry = null;
  const number = value => typeof value === 'number' && Number.isFinite(value) ? value.toFixed(3) : '—';
  const cell = (row, text, className = '') => {
    const td = document.createElement('td');
    td.textContent = text;
    td.className = className;
    row.appendChild(td);
    return td;
  };
  const filteredChildren = entry => byId('scalTreeSignificant').checked
    ? entry.children.filter(child => child.significantBranch) : entry.children;

  function index(node, key, path) {
    const entry = {node, key, path: [...path, node.name || '[unknown]'], children: []};
    entries.push(entry);
    entry.children = (node.children || []).map((child, i) => index(child, key + '/' + i, entry.path));
    entry.children.sort((a, b) => Math.abs(b.node.total_loss_s || 0) - Math.abs(a.node.total_loss_s || 0));
    entry.significantBranch = !!node.bottleneck || entry.children.some(child => child.significantBranch);
    return entry;
  }

  function render() {
    const table = byId('scalTreeTable');
    table.replaceChildren();
    const hint = byId('scalTreeHint');
    if (!source?.tree) {
      hint.textContent = '当前报告没有 tree 字段，可继续查看下方瓶颈排名；请导入包含多规模调用树的报告以展开。';
      return;
    }
    const head = table.createTHead().insertRow();
    const titles = ['函数 / 调用路径', '含子调用损失(核秒)', '自身损失(核秒)', ...source.scales.map(scale => 'P=' + scale.procs + ' 含子调用(s/进程)')];
    for (const [i, title] of titles.entries()) {
      const th = document.createElement('th');
      th.textContent = title;
      if (!i) th.className = 'l';
      th.scope = 'col';
      head.appendChild(th);
    }
    const body = table.createTBody();
    let visible = 0;
    function append(entry, depth) {
      const {node} = entry;
      const children = filteredChildren(entry);
      const row = body.insertRow();
      row.dataset.key = entry.key;
      window.bindScalabilityTrendRow?.(row, {name: node.name, library: node.library,
        path: entry.path, scope: 'inclusive'});
      const name = cell(row, '', 'l scal-tree-name');
      const label = document.createElement('div');
      label.className = 'scal-tree-label';
      label.style.setProperty('--depth', depth);
      if (children.length) {
        const toggle = document.createElement('button');
        const open = expanded.has(entry.key);
        toggle.textContent = open ? '▾' : '▸';
        toggle.setAttribute('aria-expanded', String(open));
        toggle.setAttribute('aria-label', (open ? '折叠 ' : '展开 ') + node.name);
        toggle.onclick = event => {
          event.stopPropagation();
          if (open) expanded.delete(entry.key); else expanded.add(entry.key);
          render();
          // Keep keyboard focus on the same function after rebuilding rows.
          table.querySelector('tr[data-key="' + entry.key + '"] button')?.focus({preventScroll: true});
        };
        label.appendChild(toggle);
      } else {
        const leaf = document.createElement('span');
        leaf.className = 'scal-tree-leaf';
        leaf.textContent = '·';
        label.appendChild(leaf);
      }
      const text = document.createElement('div');
      const fn = document.createElement('button');
      fn.type = 'button';
      fn.className = 'scal-tree-function scal-trend-pick ' + node.category;
      fn.textContent = node.name || '[unknown]';
      fn.title = entry.path.join(' → ');
      text.appendChild(fn);
      if (node.bottleneck) {
        const badge = document.createElement('span');
        badge.className = 'scal-tree-badge';
        badge.textContent = '显著瓶颈';
        text.appendChild(badge);
      }
      if (node.library) {
        const library = document.createElement('div');
        library.className = 'scal-tree-library';
        library.textContent = node.library;
        text.appendChild(library);
      }
      label.appendChild(text);
      name.appendChild(label);
      // The exported synthetic root does not carry an inclusive loss value.
      const totalLoss = depth === 0 ? source.summary?.total_loss_s : node.total_loss_s;
      const total = cell(row, number(totalLoss), totalLoss > 0 ? 'scal-tree-loss' : totalLoss < 0 ? 'scal-tree-gain' : '');
      if (depth === 0) total.title = '全程序损失，取自原报告 summary.total_loss_s';
      cell(row, number(node.self_loss_s), node.self_loss_s > 0 ? 'scal-tree-loss' : node.self_loss_s < 0 ? 'scal-tree-gain' : '');
      for (const [i, scale] of source.scales.entries()) {
        const samples = node.total_samples?.[i];
        const valid = typeof samples === 'number' && typeof scale.seconds_per_sample === 'number' && scale.procs > 0;
        cell(row, number(valid ? samples * scale.seconds_per_sample / scale.procs : null));
      }
      visible++;
      if (expanded.has(entry.key)) children.forEach(child => append(child, depth + 1));
    }
    append(rootEntry, 0);
    hint.textContent = '当前显示 ' + visible + ' / ' + entries.length + ' 个调用节点。负损失表示相对理想扩展的时间减少；“显著瓶颈”沿用原报告判定。';
  }

  window.renderScalabilityTree = report => {
    if (source !== report) {
      source = report;
      entries = [];
      expanded = new Set();
      rootEntry = report.tree ? index(report.tree, 'root', []) : null;
      // Open the startup chain to the first branching level, while keeping folds user controlled.
      let cursor = rootEntry;
      while (cursor) {
        expanded.add(cursor.key);
        const children = filteredChildren(cursor);
        cursor = children.length === 1 ? children[0] : null;
      }
    }
    render();
  };
  window.revealScalabilityTree = item => {
    const canonical = path => path?.[0] === '[root]' ? path.slice(1) : (path || []);
    const path = JSON.stringify(canonical(item.path));
    const entry = entries.find(candidate => JSON.stringify(canonical(candidate.path)) === path &&
      (candidate.node.library || '') === (item.library || ''));
    if (!entry) return false;
    // A ranked item below the significance threshold must also be revealable.
    if (!entry.significantBranch) byId('scalTreeSignificant').checked = false;
    const ancestors = entry.key.split('/');
    for (let i = 1; i < ancestors.length; i++) expanded.add(ancestors.slice(0, i).join('/'));
    render();
    const row = byId('scalTreeTable').querySelector('tr[data-key="' + entry.key + '"]');
    if (row) {
      const container = row.closest('.scal-tree-scroll');
      container.scrollTop += row.getBoundingClientRect().top - container.getBoundingClientRect().top - container.clientHeight * .3;
      byId('scalTreeHint').textContent = '已定位：' + entry.node.name + '。' + byId('scalTreeHint').textContent;
    }
    return !!row;
  };
  byId('scalTreeExpand').onclick = () => { expanded = new Set(entries.map(entry => entry.key)); render(); };
  byId('scalTreeCollapse').onclick = () => { expanded.clear(); render(); };
  byId('scalTreeSignificant').onchange = render;
})();
