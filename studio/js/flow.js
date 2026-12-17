/* Blueprint Studio — ELT Data Flow Visual Editor */
(function () {
  'use strict';
  const BP = window.BP;
  const U = BP.util;
  const F = (BP.flow = {});

  const KIND_META = {
    extract:   { label: 'Extract',   color: '#0EA5E9' },
    transform: { label: 'Transform', color: '#6366F1' },
    quality:   { label: 'Quality',   color: '#F59E0B' },
    load:      { label: 'Load',      color: '#10B981' },
    publish:   { label: 'Publish',   color: '#EC4899' }
  };

  const OPS = [
    // Extract
    { kind: 'extract', op: 'csv',       label: 'CSV file',     icon: 'file',     def: () => ({ path: 'data/input.csv', delimiter: ',', header: true }) },
    { kind: 'extract', op: 'parquet',   label: 'Parquet',      icon: 'database', def: () => ({ path: 'data/*.parquet' }) },
    { kind: 'extract', op: 'excel',     label: 'Excel sheet',  icon: 'sheet',    def: () => ({ path: 'data/input.xlsx', sheet: '' }) },
    { kind: 'extract', op: 'json',      label: 'JSON file',    icon: 'file-code',def: () => ({ path: 'data/input.json' }) },
    { kind: 'extract', op: 'duckdb',    label: 'DuckDB query', icon: 'database', def: () => ({ database: 'data/warehouse.duckdb', table: 'my_table', query: '' }) },
    { kind: 'extract', op: 'sql_db',    label: 'SQL database', icon: 'database', def: () => ({ connection: 'env:DATABASE_URL', query: 'SELECT * FROM table_name' }) },
    { kind: 'extract', op: 'http_json', label: 'HTTP JSON',    icon: 'globe',    def: () => ({ url: 'https://api.example.com/items', recordPath: '' }) },
    { kind: 'extract', op: 'inline',    label: 'Inline sample',icon: 'table',    def: () => ({ columns: ['id', 'category', 'value'], rows: [[1, 'A', 100], [2, 'B', 200]] }) },
    // Transform
    { kind: 'transform', op: 'sql',       label: 'DuckDB SQL', icon: 'code',     def: () => ({ sql: 'SELECT * FROM {{input}}' }) },
    { kind: 'transform', op: 'filter',    label: 'Filter rows',icon: 'filter',   def: () => ({ where: 'value > 0' }) },
    { kind: 'transform', op: 'select',    label: 'Select cols',icon: 'columns',  def: () => ({ columns: '*' }) },
    { kind: 'transform', op: 'join',      label: 'Join',       icon: 'merge',    def: () => ({ how: 'left', on: 'l.id = r.id' }) },
    { kind: 'transform', op: 'aggregate', label: 'Aggregate',  icon: 'sigma',    def: () => ({ groupBy: 'category', measures: 'COUNT(*) AS n, SUM(value) AS total' }) },
    { kind: 'transform', op: 'group_by',  label: 'Group By',   icon: 'group',    def: () => ({ groupBy: '', summaries: [{ fn: 'count', column: '', alias: 'n' }], sortDescBy: '' }) },
    { kind: 'transform', op: 'dedupe',    label: 'Deduplicate',icon: 'copy-x',   def: () => ({ keys: 'id' }) },
    { kind: 'transform', op: 'python',    label: 'Python fn',  icon: 'file-code',def: () => ({ code: 'def transform(df, params):\n    return df\n' }) },
    // Quality
    { kind: 'quality', op: 'validate',  label: 'Validate',     icon: 'shield',   def: () => ({ rules: [{ column: 'id', check: 'not_null', arg: '' }], onFail: 'warn' }) },
    // Load
    { kind: 'load', op: 'write_csv',     label: 'Write CSV',     icon: 'save',     def: () => ({ path: 'out/result.csv' }) },
    { kind: 'load', op: 'write_parquet', label: 'Write Parquet', icon: 'save',     def: () => ({ path: 'out/result.parquet' }) },
    { kind: 'load', op: 'write_excel',   label: 'Write Excel',   icon: 'sheet',    def: () => ({ path: 'out/result.xlsx' }) },
    { kind: 'load', op: 'write_duckdb',  label: 'Write DuckDB',  icon: 'database', def: () => ({ database: 'out/warehouse.duckdb', table: 'result', mode: 'replace' }) },
    { kind: 'load', op: 'write_db',      label: 'Write SQL DB',  icon: 'database', def: () => ({ connection: 'env:DATABASE_URL', table: 'result', mode: 'replace' }) },
    // Publish
    { kind: 'publish', op: 'dataset',   label: 'Publish dataset',icon: 'link',     def: () => ({}) }
  ];

  const opMeta = (op) => OPS.find(o => o.op === op) || OPS[0];
  const pipe = () => BP.state.doc.pipeline;

  let drawerTab = 'code';
  let selEdgeId = null;
  let generatedCode = '';
  let pinnedCode = '';
  let lastRun = null;

  // Data Flow selection: flowSel is the primary/edited card, flowSelSet is the
  // full multi-selection (Ctrl/Cmd-click toggles). Keep them in sync here.
  function flowSelectedIds() {
    const ui = BP.state.ui;
    if (!Array.isArray(ui.flowSelSet)) ui.flowSelSet = [];
    const nodes = pipe().nodes || [];
    const valid = ui.flowSelSet.filter(id => nodes.some(n => n.id === id));
    if (valid.length !== ui.flowSelSet.length) ui.flowSelSet = valid;
    if (ui.flowSel && !valid.includes(ui.flowSel)) ui.flowSel = valid[valid.length - 1] || null;
    return valid;
  }

  function setFlowSelection(ids, primary) {
    const nodes = pipe().nodes || [];
    const valid = Array.from(new Set(ids || [])).filter(id => nodes.some(n => n.id === id));
    BP.state.ui.flowSelSet = valid;
    BP.state.ui.flowSel = primary != null && valid.includes(primary) ? primary : (valid[valid.length - 1] || null);
  }

  function clearFlowSelection() {
    BP.state.ui.flowSel = null;
    BP.state.ui.flowSelSet = [];
  }

  function toggleFlowSelection(id) {
    const cur = flowSelectedIds();
    if (cur.includes(id)) setFlowSelection(cur.filter(x => x !== id), BP.state.ui.flowSel === id ? null : BP.state.ui.flowSel);
    else setFlowSelection([...cur, id], id);
  }

  function summaryText(n) {
    const c = n.config || {};
    const suffix = n.kind === 'extract' && c.clean_names ? ' · clean_names' : '';
    if (c.path) return c.path + suffix;
    if (c.database) return c.database + (c.table ? ' · ' + c.table : '') + suffix;
    if (c.table) return c.table + suffix;
    if (c.url) return c.url + suffix;
    if (n.op === 'group_by') {
      const gb = String(c.groupBy || '').trim();
      const sc = Array.isArray(c.summaries) ? c.summaries.length : 0;
      return (gb ? 'BY ' + gb : 'ALL ROWS') + (sc ? ' · ' + sc + (sc === 1 ? ' summary' : ' summaries') : '');
    }
    if (c.where) return 'WHERE ' + c.where;
    if (c.groupBy) return 'BY ' + c.groupBy;
    if (c.on) return (c.how || 'left').toUpperCase() + ' ON ' + c.on;
    if (c.sql) return c.sql.replace(/\s+/g, ' ').slice(0, 40) + suffix;
    if (n.op === 'validate') return `${(c.rules || []).length} rule(s) · ${c.onFail || 'warn'}`;
    if (n.op === 'inline') return `${(c.rows || []).length} rows${suffix}`;
    if (n.op === 'dataset') return 'Bound dataset';
    return (n.note || n.op) + suffix;
  }

  F.mermaid = function () {
    const p = pipe();
    const lines = ['flowchart LR'];
    (p.nodes || []).forEach(n => {
      const id = U.ident(n.id);
      const lbl = `${n.name} (${n.op})`.replace(/"/g, "'");
      if (n.kind === 'extract') lines.push(`  ${id}[("${lbl}")]`);
      else if (n.kind === 'publish' || n.kind === 'load') lines.push(`  ${id}(["${lbl}"])`);
      else if (n.kind === 'quality') lines.push(`  ${id}{{"${lbl}"}}`);
      else lines.push(`  ${id}["${lbl}"]`);
    });
    (p.edges || []).forEach(e => {
      lines.push(`  ${U.ident(e.from)} --> ${U.ident(e.to)}`);
    });
    return lines.join('\n');
  };

  /** Client-side fallback pipeline.py preview when Python engine is offline. */
  F.fallbackCode = function () {
    const p = pipe();
    const params = BP.state.doc.params || [];
    const header = [
      '#!/usr/bin/env python3',
      `"""${BP.state.doc.meta.name} — Generated ELT Pipeline (DuckDB + pandas)"""`,
      'import argparse, os, re',
      'from pathlib import Path',
      'import duckdb, pandas as pd',
      '',
      'def _sub(val, params):',
      '    if not isinstance(val, str): return val',
      '    return re.sub(r"\\$\\{(\\w+)\\}", lambda m: str(params.get(m.group(1), m.group(0))), val)',
      ''
    ];
    const order = topoOrder(p);
    const body = [];
    order.forEach(n => {
      const ins = (p.edges || []).filter(e => e.to === n.id).map(e => (p.nodes.find(x => x.id === e.from) || {}).name).filter(Boolean);
      const fn = 'node_' + U.ident(n.name);
      body.push(`def ${fn}(con, params, ctx):`);
      body.push(`    """[${n.kind.toUpperCase()}:${n.op}] ${n.name} <- ${ins.join(', ') || 'source'}"""`);
      const c = n.config || {};
      if (n.op === 'csv') body.push(`    df = con.execute("SELECT * FROM read_csv_auto(?)", [_sub(${JSON.stringify(c.path || '')}, params)]).df()`);
      else if (n.op === 'parquet') body.push(`    df = con.execute("SELECT * FROM read_parquet(?)", [_sub(${JSON.stringify(c.path || '')}, params)]).df()`);
      else if (n.op === 'duckdb') body.push(`    src = duckdb.connect(_sub(${JSON.stringify(c.database || '')}, params), read_only=True)
    df = src.execute(_sub(${JSON.stringify(c.query || ('SELECT * FROM ' + (c.table || '')))}, params)).df()
    src.close()`);
      else if (n.op === 'inline') body.push(`    df = pd.DataFrame(${JSON.stringify(c.rows || [])}, columns=${JSON.stringify(c.columns || [])})`);
      else if (n.op === 'sql') body.push(`    sql = _sub(${JSON.stringify(c.sql || 'SELECT * FROM {{input}}')}, params).replace("{{input}}", ${JSON.stringify(ins[0] || '')})\n    df = con.execute(sql).df()`);
      else if (n.op === 'filter') body.push(`    df = con.execute(f"SELECT * FROM ${ins[0] || 'src'} WHERE {_sub(${JSON.stringify(c.where || '1=1')}, params)}").df()`);
      else if (n.op === 'join') {
        const how = String(c.how || 'left').toUpperCase();
        body.push(`    on_clause = _sub(${JSON.stringify(c.on || 'TRUE')}, params)\n    df = con.execute(f"SELECT * FROM ${ins[0] || 'left_src'} AS l ${how} JOIN ${ins[1] || 'right_src'} AS r ON {on_clause}").df()`);
      }
      else if (n.op === 'aggregate') body.push(`    df = con.execute("SELECT ${c.groupBy ? c.groupBy + ', ' : ''}${c.measures || 'COUNT(*) AS n'} FROM ${ins[0] || 'src'}${c.groupBy ? ' GROUP BY ' + c.groupBy : ''}").df()`);
      else if (n.op === 'group_by') {
        const gb = String(c.groupBy || '').trim();
        const sums = (Array.isArray(c.summaries) ? c.summaries : []).map(s => {
          const fn = String((s && s.fn) || 'count').toLowerCase();
          const col = String((s && s.column) || '').trim();
          const alias = String((s && s.alias) || '').trim() || (fn === 'count' && !col ? 'n' : `${fn}_${col || 'all'}`.replace(/[^A-Za-z0-9_]+/g, '_'));
          let expr = 'COUNT(*)';
          if (fn === 'count') expr = (!col || col === '*' || col === '(all rows)') ? 'COUNT(*)' : `COUNT(${col})`;
          else if (fn === 'count_distinct') expr = `COUNT(DISTINCT ${col || '*'})`;
          else if (['sum', 'avg', 'min', 'max', 'median', 'first', 'last'].includes(fn)) expr = `${fn.toUpperCase()}(${col || '*'})`;
          return `${expr} AS ${alias}`;
        });
        const sel = [...(gb ? [gb] : []), ...(sums.length ? sums : ['COUNT(*) AS n'])].join(', ');
        const sortCol = String(c.sortDescBy || '').trim();
        const orderBy = sortCol ? ` ORDER BY ${sortCol} DESC` : (gb ? ` ORDER BY ${gb}` : '');
        body.push(`    df = con.execute(${JSON.stringify(`SELECT ${sel} FROM ${ins[0] || 'src'}${gb ? ' GROUP BY ' + gb : ''}${orderBy}`)}).df()`);
      }
      else if (n.op === 'dataset') body.push(`    df = ctx[${JSON.stringify(ins[0] || '')}].copy()`);
      else if (n.op === 'write_csv') body.push(`    df = ctx[${JSON.stringify(ins[0] || '')}]\n    out = Path(_sub(${JSON.stringify(c.path || 'out.csv')}, params)); out.parent.mkdir(parents=True, exist_ok=True); df.to_csv(out, index=False)`);
      else body.push(`    df = ctx[${JSON.stringify(ins[0] || '')}].copy()  # op: ${n.op} (connect Python engine for full codegen)`);
      body.push(`    con.register(${JSON.stringify(n.name)}, df)`);
      body.push(`    ctx[${JSON.stringify(n.name)}] = df`);
      body.push(`    return df\n`);
    });
    const pubNames = order.filter(n => n.op === 'dataset').map(n => n.name);
    const runner = [
      'def run(params=None):',
      `    defaults = ${JSON.stringify(Object.fromEntries(params.map(x => [x.name, x.default])))}`,
      '    p = {**defaults, **(params or {})}',
      '    con = duckdb.connect()',
      '    ctx = {}',
      ...order.map(n => `    node_${U.ident(n.name)}(con, p, ctx)`),
      `    return {k: ctx[k] for k in ${JSON.stringify(pubNames)} if k in ctx}`,
      '',
      'if __name__ == "__main__":',
      '    ap = argparse.ArgumentParser()',
      ...params.map(x => `    ap.add_argument("--${x.name}", default=${JSON.stringify(String(x.default))})`),
      '    args = ap.parse_args()',
      '    datasets = run(vars(args))',
      '    for k, df in datasets.items(): print(k, df.shape)'
    ];
    return [...header, ...body, ...runner].join('\n');
  };

  function topoOrder(p) {
    const nodes = p.nodes || [];
    const edges = p.edges || [];
    const indeg = new Map(nodes.map(n => [n.id, 0]));
    edges.forEach(e => { if (indeg.has(e.to)) indeg.set(e.to, indeg.get(e.to) + 1); });
    const q = nodes.filter(n => indeg.get(n.id) === 0);
    const out = [];
    const seen = new Set();
    while (q.length) {
      const n = q.shift();
      if (seen.has(n.id)) continue;
      seen.add(n.id); out.push(n);
      edges.filter(e => e.from === n.id).forEach(e => {
        const d = indeg.get(e.to) - 1; indeg.set(e.to, d);
        if (d <= 0) { const t = nodes.find(x => x.id === e.to); if (t) q.push(t); }
      });
    }
    nodes.forEach(n => { if (!seen.has(n.id)) out.push(n); });
    return out;
  }

  F.renderPalette = function () {
    const box = document.getElementById('flow-palette');
    if (!box) return;
    const kinds = ['extract', 'transform', 'quality', 'load', 'publish'];
    const blocks = '<div class="palette-group" id="palette-blocks"><h4>Saved Blocks</h4>'
      + '<div class="palette-blocks-list"><span class="palette-empty">Loading…</span></div></div>';
    box.innerHTML = blocks + kinds.map(k => {
      const km = KIND_META[k];
      const items = OPS.filter(o => o.kind === k);
      return `<div class="palette-group"><h4>${km.label}</h4>${items.map(o => `
        <button class="pal-item" data-add-op="${o.op}">
          <span class="fic" style="background:${km.color}">${BP.icon(o.icon, true)}</span>
          <span>${U.esc(o.label)}</span>
        </button>`).join('')}</div>`;
    }).join('');
    box.querySelectorAll('[data-add-op]').forEach(b => b.onclick = () => {
      const meta = opMeta(b.dataset.addOp);
      const p = pipe();
      const idx = p.nodes.length;
      const baseName = U.ident(meta.op + '_' + (idx + 1));
      const node = {
        id: U.uid('p'), kind: meta.kind, op: meta.op, name: baseName,
        config: meta.def(), x: 60 + (idx % 4) * 260, y: 60 + Math.floor(idx / 4) * 140, note: ''
      };
      p.nodes.push(node);
      setFlowSelection([node.id], node.id);
      selEdgeId = null;
      BP.commit('Add flow node');
      F.render();
    });
    F.loadBlocks(box);
  };

  F.loadBlocks = async function (box) {
    const host = box.querySelector('#palette-blocks .palette-blocks-list');
    if (!host) return;
    if (!BP.state.engine.online) {
      host.innerHTML = '<span class="palette-empty">Engine offline</span>';
      BP.on('engine', () => F.loadBlocks(box));
      return;
    }
    let items = [];
    try {
      const res = await BP.api('/api/blocks');
      items = res.blocks || [];
    } catch (e) {
      host.innerHTML = '<span class="palette-empty">Blocks unavailable</span>';
      return;
    }
    const list = items.map(b => `<button class="pal-item" draggable="true" data-block="${U.esc(b.slug)}" title="${U.esc((b.outputs || []).join(', '))}">`
      + `<span class="fic fic-block" style="background:#2563eb;color:#fff">&#9660;</span><span>${U.esc(b.name)}</span></button>`).join('');
    host.innerHTML = list
      + '<button class="pal-item" data-block-save="1" title="Save the selected nodes and everything upstream of them">'
      + '<span class="fic" style="background:#8a8f98">＋</span><span>Save upstream as block…</span></button>'
      + (items.length ? '' : '<span class="palette-empty">No saved blocks yet.</span>');
    host.querySelectorAll('[data-block]').forEach(b => {
      b.onclick = () => F.insertBlock(b.dataset.block);
      b.addEventListener('dragstart', e => {
        if (!e.dataTransfer) return;
        e.dataTransfer.setData('application/x-blueprint-block', b.dataset.block);
        e.dataTransfer.setData('text/plain', b.dataset.block);
        e.dataTransfer.effectAllowed = 'copy';
      });
    });
    const saveBtn = host.querySelector('[data-block-save]');
    if (saveBtn) saveBtn.onclick = () => F.saveBlockFromSelection();
  };

  F.insertBlock = async function (slug, opts) {
    const at = opts && opts.at ? opts.at : null;
    const after = at ? null : (BP.state.ui.flowSel || null);
    try {
      const res = await BP.api('/api/blocks/insert', { blueprint: BP.state.doc, slug, after });
      if (!res.ok) { BP.toast((res.error && res.error.message) || 'Insert failed'); return; }
      if (!res.inserted) { BP.toast(`"${res.slug}" is already in this flow`); return; }
      if (at && res.inserted.nodes.length) {
        const addedIds = new Set(res.inserted.nodes.map(n => n.id));
        const added = (res.blueprint.pipeline.nodes || []).filter(n => addedIds.has(n.id));
        if (added.length) {
          const dx = at.x - (added[0].x || 0);
          const dy = at.y - (added[0].y || 0);
          added.forEach(n => {
            n.x = Math.max(10, (n.x || 0) + dx);
            n.y = Math.max(10, (n.y || 0) + dy);
          });
        }
      }
      BP.state.doc = res.blueprint;
      if (res.inserted.nodes.length) setFlowSelection(res.inserted.nodes.map(n => n.id), res.inserted.nodes[0].id);
      BP.commit('Insert block');
      F.render();
      BP.toast(`Inserted ${res.inserted.nodes.length} nodes`);
    } catch (e) {
      BP.toast('Insert failed: ' + e.message);
    }
  };

  F.saveBlockFromSelection = async function () {
    const selected = flowSelectedIds();
    if (!selected.length) { BP.toast('Select at least one node first'); return; }
    const p = pipe();
    const keep = new Set(selected);
    let grew = true;
    while (grew) {
      grew = false;
      for (const e of p.edges) {
        if (keep.has(e.to) && !keep.has(e.from)) { keep.add(e.from); grew = true; }
      }
    }
    const slug = (window.prompt('Save as block (slug):', '') || '').trim();
    if (!slug) return;
    try {
      const res = await BP.api('/api/blocks/save', { blueprint: BP.state.doc, nodeIds: Array.from(keep), slug });
      if (!res.ok) { BP.toast((res.error && res.error.message) || 'Save failed'); return; }
      BP.toast(`Saved block "${res.name || res.slug}"`);
      F.renderPalette();
    } catch (e) {
      BP.toast('Save failed: ' + e.message);
    }
  };

  function deleteNode(id) {
    const p = pipe();
    const n = p.nodes.find(x => x.id === id);
    if (!n) return;
    p.nodes = p.nodes.filter(x => x.id !== id);
    p.edges = p.edges.filter(e => e.from !== id && e.to !== id);
    if (BP.state.ui.flowSel === id) BP.state.ui.flowSel = null;
    const remaining = flowSelectedIds().filter(x => x !== id);
    setFlowSelection(remaining);
    BP.commit('Delete flow node');
    F.render();
    BP.toast(`Deleted "${n.name}"`);
  }

  function deleteSelectedNodes() {
    const ids = flowSelectedIds();
    if (!ids.length) return;
    if (ids.length === 1) { deleteNode(ids[0]); return; }
    const p = pipe();
    const drop = new Set(ids);
    p.nodes = p.nodes.filter(n => !drop.has(n.id));
    p.edges = p.edges.filter(e => !drop.has(e.from) && !drop.has(e.to));
    clearFlowSelection();
    BP.commit(`Delete ${ids.length} flow nodes`);
    F.render();
    BP.toast(`Deleted ${ids.length} nodes`);
  }

  function deleteEdge(id) {
    const p = pipe();
    const before = p.edges.length;
    p.edges = p.edges.filter(e => e.id !== id);
    if (p.edges.length === before) return;
    if (selEdgeId === id) selEdgeId = null;
    BP.commit('Delete connection');
    F.render();
    BP.toast('Removed connection');
  }

  function duplicateNode(id) {
    const p = pipe();
    const src = p.nodes.find(x => x.id === id);
    if (!src) return;
    const copy = U.clone(src);
    copy.id = U.uid('p');
    copy.name = U.ident(src.name + '_copy');
    copy.x = src.x + 30;
    copy.y = src.y + 30;
    p.nodes.push(copy);
    setFlowSelection([copy.id], copy.id);
    selEdgeId = null;
    BP.commit('Duplicate flow node');
    F.render();
    BP.toast(`Duplicated "${src.name}"`);
  }

  function duplicateSelectedNodes() {
    const ids = flowSelectedIds();
    if (!ids.length) return;
    if (ids.length === 1) { duplicateNode(ids[0]); return; }
    const p = pipe();
    const selected = new Set(ids);
    const source = p.nodes.filter(n => selected.has(n.id));
    if (!source.length) return;
    const idMap = new Map();
    const used = new Set(p.nodes.map(n => n.name));
    const copies = source.map(src => {
      const copy = U.clone(src);
      copy.id = U.uid('p');
      idMap.set(src.id, copy.id);
      const base = U.ident(src.name + '_copy');
      let name = base;
      let suffix = 2;
      while (used.has(name)) name = U.ident(base + '_' + suffix++);
      used.add(name);
      copy.name = name;
      copy.x = src.x + 30;
      copy.y = src.y + 30;
      return copy;
    });
    const newEdges = [];
    p.edges.forEach(e => {
      if (idMap.has(e.from) && idMap.has(e.to)) newEdges.push({ id: U.uid('e'), from: idMap.get(e.from), to: idMap.get(e.to) });
    });
    p.nodes.push(...copies);
    p.edges.push(...newEdges);
    setFlowSelection(copies.map(n => n.id), idMap.get(BP.state.ui.flowSel));
    selEdgeId = null;
    BP.commit(`Duplicate ${copies.length} flow nodes`);
    F.render();
    BP.toast(`Duplicated ${copies.length} nodes`);
  }

  function disconnectNode(id, dir) {
    const p = pipe();
    const before = p.edges.length;
    p.edges = p.edges.filter(e => {
      if (dir === 'in') return e.to !== id;
      if (dir === 'out') return e.from !== id;
      return e.from !== id && e.to !== id;
    });
    if (p.edges.length === before) return;
    BP.commit('Disconnect node');
    F.render();
    BP.toast('Disconnected links');
  }

  function addNodeAt(op, x, y) {
    const meta = opMeta(op);
    const p = pipe();
    const idx = p.nodes.length;
    const node = {
      id: U.uid('p'), kind: meta.kind, op: meta.op, name: U.ident(meta.op + '_' + (idx + 1)),
      config: meta.def(),
      x: x != null ? Math.max(10, Math.round(x / 10) * 10) : 60 + (idx % 4) * 260,
      y: y != null ? Math.max(10, Math.round(y / 10) * 10) : 60 + Math.floor(idx / 4) * 140,
      note: ''
    };
    p.nodes.push(node);
    setFlowSelection([node.id], node.id);
    selEdgeId = null;
    BP.commit('Add flow node');
    F.render();
    return node;
  }

  function insertOnEdge(edgeId, op) {
    const p = pipe();
    const ed = p.edges.find(e => e.id === edgeId);
    if (!ed) return;
    const a = p.nodes.find(n => n.id === ed.from);
    const b = p.nodes.find(n => n.id === ed.to);
    const mx = a && b ? (a.x + b.x) / 2 : 300;
    const my = a && b ? (a.y + b.y) / 2 : 120;
    const meta = opMeta(op);
    const node = {
      id: U.uid('p'), kind: meta.kind, op: meta.op, name: U.ident(meta.op + '_' + (p.nodes.length + 1)),
      config: meta.def(), x: Math.max(10, Math.round(mx / 10) * 10), y: Math.max(10, Math.round(my / 10) * 10), note: ''
    };
    p.nodes.push(node);
    const idx = p.edges.indexOf(ed);
    p.edges.splice(idx, 1, { id: U.uid('e'), from: ed.from, to: node.id }, { id: U.uid('e'), from: node.id, to: ed.to });
    setFlowSelection([node.id], node.id);
    selEdgeId = null;
    BP.commit('Insert flow node');
    F.render();
  }

  function openNodeMenu(x, y, node) {
    const p = pipe();
    const ins = p.edges.filter(e => e.to === node.id);
    const outs = p.edges.filter(e => e.from === node.id);
    BP.menu(x, y, [
      { header: `${node.name} (${node.op})` },
      { label: 'Edit conditions / config…', icon: 'settings', kbd: 'Dbl-Click', action: () => openNodeConfigModal(node) },
      { label: 'Rename…', icon: 'type', action: () => {
        const next = prompt('Relation / dataset name:', node.name);
        if (next && next.trim()) { node.name = U.ident(next.trim()); BP.commit('Rename flow node'); F.render(); }
      }},
      { label: 'Duplicate card', icon: 'copy', kbd: 'Ctrl+D', action: () => duplicateNode(node.id) },
      'sep',
      { label: `Disconnect incoming (${ins.length})`, icon: 'x', disabled: !ins.length, action: () => disconnectNode(node.id, 'in') },
      { label: `Disconnect outgoing (${outs.length})`, icon: 'x', disabled: !outs.length, action: () => disconnectNode(node.id, 'out') },
      { label: 'Disconnect all links', icon: 'x', disabled: !(ins.length + outs.length), action: () => disconnectNode(node.id, 'all') },
      'sep',
      { label: 'Delete card', icon: 'trash', kbd: 'Del', action: () => deleteNode(node.id) }
    ]);
  }

  function openEdgeMenu(x, y, ed) {
    const p = pipe();
    const a = p.nodes.find(n => n.id === ed.from);
    const b = p.nodes.find(n => n.id === ed.to);
    BP.menu(x, y, [
      { header: `${a ? a.name : ed.from} → ${b ? b.name : ed.to}` },
      { label: 'Insert DuckDB SQL between', icon: 'code', action: () => insertOnEdge(ed.id, 'sql') },
      { label: 'Insert Filter between', icon: 'filter', action: () => insertOnEdge(ed.id, 'filter') },
      { label: 'Insert Validate between', icon: 'shield', action: () => insertOnEdge(ed.id, 'validate') },
      'sep',
      { label: 'Delete connection', icon: 'trash', kbd: 'Del', action: () => deleteEdge(ed.id) }
    ]);
  }

  F.renderEdges = function (ghost) {
    const svg = document.getElementById('flow-edges');
    if (!svg) return;
    const p = pipe();
    const map = new Map((p.nodes || []).map(n => [n.id, n]));
    let html = '';
    (p.edges || []).forEach(e => {
      const a = map.get(e.from), b = map.get(e.to);
      if (!a || !b) return;
      const x1 = a.x + 210, y1 = a.y + 27, x2 = b.x, y2 = b.y + 27;
      const dx = Math.max(50, Math.abs(x2 - x1) * 0.45);
      const d = `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
      const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
      html += `<g class="edge-g${selEdgeId === e.id ? ' sel' : ''}" data-eid="${U.esc(e.id)}">
        <path class="edge-hit" d="${d}" />
        <path class="edge" d="${d}" />
        <g class="edge-del" data-edel="${U.esc(e.id)}" transform="translate(${mx},${my})">
          <title>Remove connection</title>
          <circle r="9" />
          <text>×</text>
        </g>
      </g>`;
    });
    if (ghost) {
      const dx = Math.max(40, Math.abs(ghost.x2 - ghost.x1) * 0.4);
      html += `<path class="ghost" d="M ${ghost.x1} ${ghost.y1} C ${ghost.x1 + dx} ${ghost.y1}, ${ghost.x2 - dx} ${ghost.y2}, ${ghost.x2} ${ghost.y2}" />`;
    }
    svg.innerHTML = html;
    svg.querySelectorAll('[data-eid]').forEach(g => {
      const id = g.dataset.eid;
      g.addEventListener('pointerdown', ev => ev.stopPropagation());
      g.addEventListener('click', ev => {
        ev.stopPropagation();
        if (ev.target.closest('[data-edel]')) { deleteEdge(id); return; }
        selEdgeId = id;
        clearFlowSelection();
        F.renderNodes();
        F.renderEdges();
        F.renderInspector();
      });
      g.addEventListener('dblclick', ev => {
        ev.stopPropagation();
        deleteEdge(id);
      });
      g.addEventListener('contextmenu', ev => {
        ev.preventDefault();
        ev.stopPropagation();
        selEdgeId = id;
        clearFlowSelection();
        F.renderNodes();
        F.renderEdges();
        F.renderInspector();
        const ed = p.edges.find(x => x.id === id);
        if (ed) openEdgeMenu(ev.clientX, ev.clientY, ed);
      });
    });
  };

  F.renderNodes = function () {
    const box = document.getElementById('flow-nodes');
    if (!box) return;
    const p = pipe();
    const sel = new Set(flowSelectedIds());
    box.innerHTML = (p.nodes || []).map(n => {
      const km = KIND_META[n.kind] || KIND_META.transform;
      const om = opMeta(n.op);
      return `<div class="fnode${sel.has(n.id) ? ' sel' : ''}" data-fn="${U.esc(n.id)}" style="left:${n.x}px;top:${n.y}px">
        ${n.kind !== 'extract' ? `<div class="port in" data-in="${U.esc(n.id)}" title="Input port"></div>` : ''}
        <div class="fh">
          <div class="fic" style="background:${km.color}">${BP.icon(om.icon, true)}</div>
          <div class="grow" style="min-width:0"><div class="ft">${U.esc(n.name)}</div><div class="fs">${U.esc(km.label)} · ${U.esc(om.label)}</div></div>
          <div class="fact">
            ${n.kind === 'extract' ? `<button data-fpreview="${U.esc(n.id)}" title="Preview extract data">${BP.icon('eye', true)}</button>` : ''}
            <button data-fmenu="${U.esc(n.id)}" title="More options (right-click)">${BP.icon('more', true)}</button>
            <button class="del" data-fdel="${U.esc(n.id)}" title="Delete card (Del)">${BP.icon('x', true)}</button>
          </div>
        </div>
        <div class="fb" data-fbody="${U.esc(n.id)}" title="Click to edit conditions / configuration"><span class="fbt">${U.esc(summaryText(n))}</span><span class="fbed">${BP.icon('settings', true)}</span></div>
        ${n.kind !== 'load' ? `<div class="port out" data-out="${U.esc(n.id)}" title="Drag to connect"></div>` : ''}
      </div>`;
    }).join('');

    box.querySelectorAll('[data-fn]').forEach(el => {
      const id = el.dataset.fn;
      const node = p.nodes.find(x => x.id === id);

      const delBtn = el.querySelector('[data-fdel]');
      if (delBtn) delBtn.addEventListener('click', e => { e.stopPropagation(); deleteNode(id); });
      const previewBtn = el.querySelector('[data-fpreview]');
      if (previewBtn) previewBtn.addEventListener('click', e => { e.stopPropagation(); F.previewNode(id); });
      const menuBtn = el.querySelector('[data-fmenu]');
      if (menuBtn) menuBtn.addEventListener('click', e => {
        e.stopPropagation();
        setFlowSelection([id], id); selEdgeId = null;
        F.renderNodes(); F.renderEdges(); F.renderInspector();
        const r = menuBtn.getBoundingClientRect();
        openNodeMenu(r.left, r.bottom + 4, node);
      });

      const bodyBtn = el.querySelector('[data-fbody]');
      if (bodyBtn) bodyBtn.addEventListener('click', e => {
        e.stopPropagation();
        if (e.ctrlKey || e.metaKey) {
          toggleFlowSelection(id);
          selEdgeId = null;
          F.renderNodes(); F.renderEdges(); F.renderInspector();
          return;
        }
        setFlowSelection([id], id); selEdgeId = null;
        F.renderNodes(); F.renderEdges(); F.renderInspector();
        openNodeConfigModal(node);
      });

      el.addEventListener('dblclick', e => {
        if (e.ctrlKey || e.metaKey) return;
        if (e.target.closest('.fact') || e.target.closest('.port')) return;
        e.stopPropagation();
        openNodeConfigModal(node);
      });

      el.addEventListener('contextmenu', e => {
        e.preventDefault();
        e.stopPropagation();
        setFlowSelection([id], id); selEdgeId = null;
        F.renderNodes(); F.renderEdges(); F.renderInspector();
        openNodeMenu(e.clientX, e.clientY, node);
      });

      el.addEventListener('pointerdown', e => {
        if (e.button !== 0) return;
        if (e.target.closest('[data-out]') || e.target.closest('[data-in]') || e.target.closest('.fact') || e.target.closest('[data-fbody]')) return;
        e.preventDefault();
        if (e.ctrlKey || e.metaKey) {
          toggleFlowSelection(id);
          selEdgeId = null;
          F.renderNodes(); F.renderEdges(); F.renderInspector();
          return;
        }
        const wasSelected = flowSelectedIds().includes(id);
        if (!wasSelected) setFlowSelection([id], id);
        else BP.state.ui.flowSel = id;
        selEdgeId = null;
        const ids = flowSelectedIds();
        const orig = new Map(ids.map(sid => {
          const sn = p.nodes.find(x => x.id === sid);
          return [sid, { x: sn.x, y: sn.y }];
        }));
        F.renderInspector();
        F.renderEdges();
        box.querySelectorAll('.fnode').forEach(x => x.classList.toggle('sel', ids.includes(x.dataset.fn)));
        const sx = e.clientX, sy = e.clientY, base = orig.get(id);
        let moved = false;
        const move = (ev) => {
          const dx = ev.clientX - sx, dy = ev.clientY - sy;
          if (!moved && Math.hypot(dx, dy) < 3) return;
          moved = true;
          let mx = Math.max(10, Math.round((base.x + dx) / 10) * 10) - base.x;
          let my = Math.max(10, Math.round((base.y + dy) / 10) * 10) - base.y;
          orig.forEach(o => {
            mx = Math.max(mx, 10 - o.x);
            my = Math.max(my, 10 - o.y);
          });
          orig.forEach((o, sid) => {
            const sn = p.nodes.find(x => x.id === sid);
            if (!sn) return;
            sn.x = o.x + mx;
            sn.y = o.y + my;
            const moving = box.querySelector(`[data-fn="${CSS.escape(sid)}"]`);
            if (moving) { moving.style.left = sn.x + 'px'; moving.style.top = sn.y + 'px'; }
          });
          F.renderEdges();
        };
        const up = () => {
          window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up);
          if (moved) BP.commit(ids.length > 1 ? `Move ${ids.length} flow nodes` : 'Move flow node');
          else if (wasSelected && ids.length > 1) {
            setFlowSelection([id], id);
            F.renderNodes(); F.renderEdges(); F.renderInspector();
          }
        };
        window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
      });

      const outPort = el.querySelector('[data-out]');
      if (outPort) {
        outPort.addEventListener('pointerdown', e => {
          if (e.button !== 0) return;
          e.stopPropagation();
          const world = document.getElementById('flow-world');
          const wr = world.getBoundingClientRect();
          const x1 = node.x + 210, y1 = node.y + 27;
          const move = (ev) => {
            F.renderEdges({ x1, y1, x2: ev.clientX - wr.left, y2: ev.clientY - wr.top });
          };
          const up = (ev) => {
            window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up);
            const targetEl = document.elementFromPoint(ev.clientX, ev.clientY);
            const targetNode = targetEl && (targetEl.closest('[data-in]') || targetEl.closest('[data-fn]'));
            const toId = targetNode && (targetNode.dataset.in || targetNode.dataset.fn);
            if (toId && toId !== id) {
              const target = p.nodes.find(x => x.id === toId);
              if (target && target.kind !== 'extract' && !p.edges.some(ed => ed.from === id && ed.to === toId)) {
                p.edges.push({ id: U.uid('e'), from: id, to: toId });
                BP.commit('Connect nodes');
                F.refreshCode();
              }
            }
            F.renderEdges();
            F.renderInspector();
          };
          window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
        });
      }
    });
  };

  function boundLayersFor(datasetName) {
    const hits = [];
    const walk = (list, pg) => (list || []).forEach(x => {
      if (x.bind && x.bind.dataset === datasetName) hits.push({ id: x.id, pageId: pg.id, page: pg.name, name: x.name || x.type, type: x.type });
      if (x.children) walk(x.children, pg);
    });
    (BP.state.doc.pages || []).forEach(pg => walk(pg.nodes, pg));
    return hits;
  }

  function dataFilesPickerHtml(currentPath, targetKey, exts) {
    const pf = BP.state.projectFolder || {};
    const files = (pf.dataFiles || []).filter(f => !exts || exts.some(ext => f.toLowerCase().endsWith(ext)));
    if (!files.length) return '';
    return `<div class="field"><label>Project <code>data/</code> files</label>
      <select class="inp mono" data-pick-data="${U.esc(targetKey)}">
        <option value="">— Choose from data/ folder —</option>
        ${files.map(f => `<option value="${U.esc(f)}" ${currentPath === f ? 'selected' : ''}>${U.esc(f)}</option>`).join('')}
      </select></div>`;
  }

  function opForDataFile(relPath) {
    const lower = String(relPath || '').toLowerCase();
    if (lower.endsWith('.parquet')) return 'parquet';
    if (lower.endsWith('.xlsx') || lower.endsWith('.xls')) return 'excel';
    if (lower.endsWith('.json')) return 'json';
    if (lower.endsWith('.duckdb') || lower.endsWith('.db')) return 'duckdb';
    return 'csv';
  }

  F.renderDataFiles = function () {
    const box = document.getElementById('flow-data-section');
    if (!box) return;
    const pf = BP.state.projectFolder || {};
    const files = pf.dataFiles || [];
    const folderLabel = pf.name ? `<code>${U.esc(pf.name)}/data</code>` : '<code>data/</code>';
    box.innerHTML = `
      <div class="section-head">
        <span>Data Folder (${files.length})</span>
        <div class="row" style="gap:4px">
          <button class="btn sm" id="flow-rescan-data" title="Rescan data/ workflow files">${BP.icon('refresh', true)}</button>
          <button class="btn sm" id="flow-open-folder" title="Open Project Folder">${BP.icon('folder', true)}</button>
        </div>
      </div>
      ${files.length
        ? `<div class="hint">Click a file from ${folderLabel} to use in Data Flow:</div>
           <div class="data-file-list">${files.map(f => `<button class="data-file-btn" data-use-data="${U.esc(f)}" title="Use ${U.esc(f)}"><span class="name">${U.esc(f)}</span><span>+</span></button>`).join('')}</div>`
        : `<div class="hint">No files found in ${folderLabel}. Open a Project Folder with a <code>data/</code> subfolder.</div>`}
    `;
    const rescanBtn = box.querySelector('#flow-rescan-data');
    if (rescanBtn) rescanBtn.onclick = () => BP.folders && BP.folders.rescanDataFolder();
    const openBtn = box.querySelector('#flow-open-folder');
    if (openBtn) openBtn.onclick = () => BP.folders && BP.folders.openProjectFolder();
    box.querySelectorAll('[data-use-data]').forEach(btn => {
      btn.onclick = () => {
        const rel = btn.dataset.useData;
        const p = ensurePipeline();
        const sel = (p.nodes || []).find(n => n.id === BP.state.ui.flowSel && n.kind === 'extract' && ['csv', 'parquet', 'excel', 'json', 'duckdb'].includes(n.op));
        if (sel) {
          sel.config = sel.config || {};
          if (sel.op === 'duckdb') sel.config.database = rel;
          else sel.config.path = rel;
          BP.commit('Use data folder file');
          F.render();
          BP.toast(`Updated ${sel.name} → ${rel}`);
          return;
        }
        const op = opForDataFile(rel);
        const def = PALETTE.find(x => x.kind === 'extract' && x.op === op);
        const baseName = rel.split('/').pop().replace(/\.[^.]+$/, '');
        const cfg = def ? Object.assign({}, def.def()) : {};
        if (op === 'duckdb') cfg.database = rel;
        else cfg.path = rel;
        const x = 60 + ((p.nodes || []).length % 3) * 30;
        const y = 70 + ((p.nodes || []).length % 6) * 84;
        const node = {
          id: U.uid('fn'),
          kind: 'extract',
          op,
          name: U.ident(baseName || op),
          x,
          y,
          note: '',
          config: cfg
        };
        p.nodes.push(node);
        setFlowSelection([node.id], node.id);
        BP.commit('Add extract from data folder');
        F.render();
        BP.toast(`Added extract node for ${rel}`);
      };
    });
  };

  function extractCleanNamesHtml(n) {
    if (!n || n.kind !== 'extract') return '';
    const c = n.config || {};
    return '<div style="margin-top:8px;padding-top:8px;border-top:1px solid var(--border)">' +
      '<label class="check"><input type="checkbox" data-cb="clean_names" ' + (c.clean_names ? 'checked' : '') + ' /> <span><code>clean_names</code> (snake_case column names)</span></label>' +
      '<button type="button" class="btn block" style="margin-top:8px" data-apply-clean-all>Apply clean_names to all extract cards</button>' +
      '</div>';
  }

  function configFieldsHtml(n) {
    return _configFieldsInnerHtml(n) + extractCleanNamesHtml(n);
  }

  function _configFieldsInnerHtml(n) {
    const c = (n.config = n.config || {});
    if (n.op === 'csv') {
      return dataFilesPickerHtml(c.path || '', 'path', ['.csv', '.tsv']) +
        `<div class="field"><label>CSV path</label><input class="inp mono" data-ck="path" value="${U.esc(c.path || '')}" placeholder="data/input.csv" /></div>
        <div class="grid2"><div class="field"><label>Delimiter</label><input class="inp mono" data-ck="delimiter" value="${U.esc(c.delimiter || ',')}" /></div>
        <label class="check" style="margin-top:16px"><input type="checkbox" data-cb="header" ${c.header !== false ? 'checked' : ''} /> Header row</label></div>`;
    }
    if (n.op === 'parquet' || n.op === 'json' || n.op === 'write_csv' || n.op === 'write_parquet' || n.op === 'write_excel') {
      const pickHtml = n.kind === 'extract' ? dataFilesPickerHtml(c.path || '', 'path', n.op === 'parquet' ? ['.parquet'] : ['.json']) : '';
      return pickHtml + `<div class="field"><label>File path</label><input class="inp mono" data-ck="path" value="${U.esc(c.path || '')}" placeholder="out/result" /></div>`;
    }
    if (n.op === 'excel') {
      return dataFilesPickerHtml(c.path || '', 'path', ['.xlsx', '.xls']) +
        `<div class="field"><label>Workbook path</label><input class="inp mono" data-ck="path" value="${U.esc(c.path || '')}" placeholder="data/input.xlsx" /></div>
        <div class="field"><label>Sheet name (blank = first sheet)</label><input class="inp" data-ck="sheet" value="${U.esc(c.sheet || '')}" placeholder="Sheet1" /></div>`;
    }
    if (n.op === 'duckdb') {
      return dataFilesPickerHtml(c.database || '', 'database', ['.duckdb', '.db']) +
        `<div class="field"><label>DuckDB database path</label><input class="inp mono" data-ck="database" value="${U.esc(c.database || '')}" placeholder="data/warehouse.duckdb" /></div>
        <div class="field"><label>Table (used when query is blank)</label><input class="inp mono" data-ck="table" value="${U.esc(c.table || '')}" placeholder="my_table" /></div>
        <div class="field"><label>SQL query (optional)</label><textarea class="inp mono" rows="5" data-ck="query" placeholder="SELECT * FROM my_table WHERE ...">${U.esc(c.query || '')}</textarea></div>
        <div class="hint">The file is opened read-only. Paths are relative to the blueprint workspace.</div>`;
    }
    if (n.op === 'sql_db') {
      return `<div class="field"><label>Connection URL / env:VAR</label><input class="inp mono" data-ck="connection" value="${U.esc(c.connection || '')}" /></div>
        <div class="field"><label>SQL Query</label><textarea class="inp mono" rows="5" data-ck="query">${U.esc(c.query || '')}</textarea></div>`;
    }
    if (n.op === 'http_json') {
      return `<div class="field"><label>URL</label><input class="inp mono" data-ck="url" value="${U.esc(c.url || '')}" /></div>
        <div class="field"><label>Record path (dot path, optional)</label><input class="inp mono" data-ck="recordPath" value="${U.esc(c.recordPath || '')}" placeholder="data.items" /></div>`;
    }
    if (n.op === 'inline') {
      return `<div class="hint" style="margin-bottom:8px">${(c.columns || []).length} columns · ${(c.rows || []).length} rows</div>
        <button class="btn primary block" data-edit-inline>Edit inline sample table…</button>`;
    }
    if (n.op === 'sql') {
      return `<div class="field"><label>DuckDB SQL (use {{input}} or any upstream card name)</label><textarea class="inp mono" rows="7" data-ck="sql">${U.esc(c.sql || '')}</textarea></div>`;
    }
    if (n.op === 'filter') {
      return `<div class="field"><label>WHERE condition (DuckDB SQL boolean expression)</label><textarea class="inp mono" rows="4" data-ck="where" placeholder="active = true AND headcount > 10">${U.esc(c.where || '')}</textarea></div>`;
    }
    if (n.op === 'select') {
      return `<div class="field"><label>Columns / SQL expressions</label><textarea class="inp mono" rows="4" data-ck="columns" placeholder="id, division, headcount AS hc">${U.esc(c.columns || '*')}</textarea></div>`;
    }
    if (n.op === 'join') {
      return `<div class="field"><label>Join type</label><select class="inp" data-ck="how">${['inner', 'left', 'right', 'full', 'anti'].map(h => `<option value="${h}" ${(c.how || 'left') === h ? 'selected' : ''}>${h}</option>`).join('')}</select></div>
        <div class="field"><label>ON condition (first input = l, second = r)</label><input class="inp mono" data-ck="on" value="${U.esc(c.on || '')}" placeholder="l.id = r.id" /></div>`;
    }
    if (n.op === 'aggregate') {
      return `<div class="field"><label>GROUP BY columns (comma-separated)</label><input class="inp mono" data-ck="groupBy" value="${U.esc(c.groupBy || '')}" placeholder="division, month" /></div>
        <div class="field"><label>Measures (SQL aggregate expressions)</label><textarea class="inp mono" rows="4" data-ck="measures" placeholder="COUNT(*) AS headcount, AVG(score) AS avg_score">${U.esc(c.measures || '')}</textarea></div>`;
    }
    if (n.op === 'group_by') {
      const summaries = Array.isArray(c.summaries) ? c.summaries : (c.summaries = [{ fn: 'count', column: '', alias: 'n' }]);
      const fns = ['count', 'count_distinct', 'sum', 'avg', 'min', 'max', 'median', 'first', 'last'];
      return `<div class="field"><label>Group by columns (comma-separated)</label><input class="inp mono" data-ck="groupBy" value="${U.esc(c.groupBy || '')}" placeholder="management_level, month" /></div>
        <div class="section-head" style="margin-top:8px"><span>Summaries (${summaries.length})</span><button class="btn sm" type="button" data-add-summary>+ Summary</button></div>
        ${summaries.map((s, i) => `<div class="row" style="gap:6px;align-items:center;margin-bottom:6px">
          <select class="inp" data-sf="${i}" style="flex:0 0 135px">${fns.map(fn => `<option value="${fn}" ${(s.fn || 'count') === fn ? 'selected' : ''}>${fn}</option>`).join('')}</select>
          <input class="inp mono" data-sc="${i}" value="${U.esc(s.column || '')}" placeholder="(all rows)" style="flex:1 1 0;min-width:90px" />
          <span class="muted" style="font-size:11px;flex:0 0 auto">as</span>
          <input class="inp mono" data-sa="${i}" value="${U.esc(s.alias || '')}" placeholder="n" style="flex:0 0 110px" />
          <button class="icon-btn" type="button" data-sd="${i}" title="Remove summary">${BP.icon('x', true)}</button>
        </div>`).join('')}
        <div class="field" style="margin-top:8px"><label>Sort descending by (optional output column)</label><input class="inp mono" data-ck="sortDescBy" value="${U.esc(c.sortDescBy || '')}" placeholder="n" /></div>`;
    }
    if (n.op === 'dedupe') {
      return `<div class="field"><label>Key columns (comma list, blank = all columns)</label><input class="inp mono" data-ck="keys" value="${U.esc(c.keys || '')}" /></div>`;
    }
    if (n.op === 'python') {
      return `<div class="field"><label>Python transform(df, params)</label><textarea class="inp mono" rows="9" data-ck="code">${U.esc(c.code || '')}</textarea></div>`;
    }
    if (n.op === 'validate') {
      const rules = c.rules || [];
      return `<div class="field"><label>On failure</label><select class="inp" data-ck="onFail"><option value="warn" ${c.onFail !== 'fail' ? 'selected' : ''}>Warn (log only)</option><option value="fail" ${c.onFail === 'fail' ? 'selected' : ''}>Fail pipeline</option></select></div>
        <div class="section-head" style="margin-top:8px"><span>Validation Rules (${rules.length})</span><button class="btn sm" data-add-rule>+ Rule</button></div>
        ${rules.map((r, i) => `<div style="background:var(--panel-2);padding:6px;border-radius:6px;margin-bottom:6px">
          <div class="row" style="margin-bottom:4px">
            <input class="inp mono" data-rc="${i}" value="${U.esc(r.column || '')}" placeholder="column name" />
            <button class="icon-btn" data-rd="${i}" title="Remove rule">${BP.icon('x', true)}</button>
          </div>
          <div class="grid2">
            <select class="inp" data-rk="${i}">${['not_null', 'unique', 'range', 'regex', 'accepted'].map(k => `<option value="${k}" ${r.check === k ? 'selected' : ''}>${k}</option>`).join('')}</select>
            <input class="inp mono" data-ra="${i}" value="${U.esc(r.arg || '')}" placeholder="arg (e.g. 0..100 or A,B)" />
          </div>
        </div>`).join('') || '<div class="hint">No rules yet. Click <b>+ Rule</b> to add a check.</div>'}`;
    }
    if (n.op === 'write_duckdb') {
      return `<div class="field"><label>Database path</label><input class="inp mono" data-ck="database" value="${U.esc(c.database || '')}" /></div>
        <div class="field"><label>Table</label><input class="inp mono" data-ck="table" value="${U.esc(c.table || '')}" /></div>
        <div class="field"><label>Mode</label><select class="inp" data-ck="mode"><option value="replace" ${c.mode !== 'append' ? 'selected' : ''}>replace</option><option value="append" ${c.mode === 'append' ? 'selected' : ''}>append</option></select></div>`;
    }
    if (n.op === 'write_db') {
      return `<div class="field"><label>Connection URL / env:VAR</label><input class="inp mono" data-ck="connection" value="${U.esc(c.connection || '')}" /></div>
        <div class="field"><label>Table</label><input class="inp mono" data-ck="table" value="${U.esc(c.table || '')}" /></div>
        <div class="field"><label>Mode</label><select class="inp" data-ck="mode"><option value="replace" ${c.mode !== 'append' ? 'selected' : ''}>replace</option><option value="append" ${c.mode === 'append' ? 'selected' : ''}>append</option></select></div>`;
    }
    if (n.op === 'dataset') {
      const bound = boundLayersFor(n.name);
      return `<div class="hint" style="margin-bottom:8px">Publishes its upstream relation as dataset <b>${U.esc(n.name)}</b> so KPI, Table and Chart layers in the Design workspace can bind to it (Design → select layer → Data tab).</div>
        <div class="lbl" style="margin-bottom:4px">Currently bound layers (${bound.length})</div>
        ${bound.map(b => `<button type="button" class="bind-layer-row" data-bind-layer="${U.esc(b.id)}" data-bind-page="${U.esc(b.pageId)}" title="Open ${U.esc(b.name)} in Design"><span class="badge">${U.esc(b.type)}</span><span class="grow">${U.esc(b.name)}</span><span class="muted">${U.esc(b.page)}</span><span class="muted">↗</span></button>`).join('') || '<div class="hint">No canvas layers bound yet.</div>'}`;
    }
    return '';
  }

  function openInlineEditor(n) {
    const c = (n.config = n.config || {});
    let cols = U.clone(c.columns || ['id', 'value']);
    let rows = U.clone(c.rows || [[1, 10]]);
    const draw = (root) => {
      const host = root.querySelector('#ed-host');
      host.innerHTML = `<table class="grid-editor">
        <thead><tr>${cols.map((x, ci) => `<th><input data-c="${ci}" value="${U.esc(x)}" /></th>`).join('')}<th></th></tr></thead>
        <tbody>${rows.map((r, ri) => `<tr>${cols.map((_, ci) => `<td><input data-r="${ri}" data-ci="${ci}" value="${U.esc(r[ci] != null ? r[ci] : '')}" /></td>`).join('')}<td><button class="icon-btn" data-dr="${ri}">${BP.icon('x', true)}</button></td></tr>`).join('')}</tbody>
      </table>`;
      host.querySelectorAll('[data-c]').forEach(el => el.oninput = () => cols[Number(el.dataset.c)] = el.value);
      host.querySelectorAll('[data-r]').forEach(el => el.oninput = () => { const v = el.value; rows[Number(el.dataset.r)][Number(el.dataset.ci)] = v === 'true' ? true : v === 'false' ? false : v === '' ? null : (!isNaN(Number(v)) ? Number(v) : v); });
      host.querySelectorAll('[data-dr]').forEach(b => b.onclick = () => { rows.splice(Number(b.dataset.dr), 1); draw(root); });
    };
    BP.modal({
      title: `Inline Data — ${n.name}`, wide: true,
      body: `<div class="row" style="margin-bottom:10px"><button class="btn sm" id="in-ar">+ Row</button><button class="btn sm" id="in-ac">+ Column</button></div><div id="ed-host" class="scroll"></div>`,
      onMount: (root) => {
        draw(root);
        root.querySelector('#in-ar').onclick = () => { rows.push(cols.map(() => '')); draw(root); };
        root.querySelector('#in-ac').onclick = () => { cols.push('col_' + (cols.length + 1)); rows.forEach(r => r.push('')); draw(root); };
      },
      buttons: [{ label: 'Cancel' }, { label: 'Apply', primary: true, onClick: () => { c.columns = cols; c.rows = rows; BP.commit('Inline data'); F.renderNodes(); F.renderInspector(); F.refreshCode(); } }]
    });
  }

  function bindConfigFields(root, n, onRerender) {
    const c = (n.config = n.config || {});
    const updateCardBadge = () => {
      const cardText = document.querySelector(`#flow-nodes [data-fbody="${CSS.escape(n.id)}"] .fbt`);
      if (cardText) cardText.textContent = summaryText(n);
    };
    root.querySelectorAll('[data-pick-data]').forEach(el => {
      el.onchange = () => {
        if (!el.value) return;
        c[el.dataset.pickData] = el.value;
        BP.commit('Select data file');
        F.renderNodes();
        F.renderInspector();
        F.refreshCode();
      };
    });
    root.querySelectorAll('[data-ck]').forEach(el => {
      el.oninput = () => { c[el.dataset.ck] = el.value; updateCardBadge(); };
      el.onchange = () => { c[el.dataset.ck] = el.value; BP.commit('Flow config'); F.renderNodes(); F.refreshCode(); };
    });
    root.querySelectorAll('[data-cb]').forEach(el => {
      el.onchange = () => { c[el.dataset.cb] = el.checked; BP.commit('Flow config'); F.renderNodes(); F.refreshCode(); };
    });
    const applyCleanAll = root.querySelector('[data-apply-clean-all]');
    if (applyCleanAll) applyCleanAll.onclick = () => {
      const p = pipe();
      let count = 0;
      (p.nodes || []).forEach(node => {
        if (node.kind === 'extract') {
          node.config = node.config || {};
          node.config.clean_names = true;
          count++;
        }
      });
      BP.commit('Apply clean_names to all extract cards');
      F.renderNodes();
      F.renderInspector();
      F.refreshCode();
      if (onRerender) onRerender();
      BP.toast('Enabled clean_names on ' + count + ' extract card(s)');
    };
    const addRule = root.querySelector('[data-add-rule]');
    if (addRule) addRule.onclick = () => { (c.rules = c.rules || []).push({ column: '', check: 'not_null', arg: '' }); BP.commit('Add rule'); F.renderNodes(); F.refreshCode(); onRerender(); };
    root.querySelectorAll('[data-rc]').forEach(el => el.onchange = () => { c.rules[Number(el.dataset.rc)].column = el.value; BP.commit('Rule'); F.refreshCode(); });
    root.querySelectorAll('[data-rk]').forEach(el => el.onchange = () => { c.rules[Number(el.dataset.rk)].check = el.value; BP.commit('Rule'); F.refreshCode(); });
    root.querySelectorAll('[data-ra]').forEach(el => el.onchange = () => { c.rules[Number(el.dataset.ra)].arg = el.value; BP.commit('Rule'); F.refreshCode(); });
    root.querySelectorAll('[data-rd]').forEach(b => b.onclick = () => { c.rules.splice(Number(b.dataset.rd), 1); BP.commit('Delete rule'); F.renderNodes(); F.refreshCode(); onRerender(); });
    const addSummary = root.querySelector('[data-add-summary]');
    if (addSummary) addSummary.onclick = () => {
      (c.summaries = Array.isArray(c.summaries) ? c.summaries : []).push({ fn: 'count', column: '', alias: 'n' });
      BP.commit('Add summary'); F.renderNodes(); F.refreshCode(); if (onRerender) onRerender();
    };
    root.querySelectorAll('[data-sf]').forEach(el => el.onchange = () => { c.summaries[Number(el.dataset.sf)].fn = el.value; BP.commit('Summary'); F.renderNodes(); F.refreshCode(); });
    root.querySelectorAll('[data-sc]').forEach(el => {
      el.oninput = () => { c.summaries[Number(el.dataset.sc)].column = el.value; updateCardBadge(); };
      el.onchange = () => { c.summaries[Number(el.dataset.sc)].column = el.value; BP.commit('Summary'); F.renderNodes(); F.refreshCode(); };
    });
    root.querySelectorAll('[data-sa]').forEach(el => {
      el.oninput = () => { c.summaries[Number(el.dataset.sa)].alias = el.value; updateCardBadge(); };
      el.onchange = () => { c.summaries[Number(el.dataset.sa)].alias = el.value; BP.commit('Summary'); F.renderNodes(); F.refreshCode(); };
    });
    root.querySelectorAll('[data-sd]').forEach(b => b.onclick = () => {
      c.summaries.splice(Number(b.dataset.sd), 1);
      BP.commit('Remove summary'); F.renderNodes(); F.refreshCode(); if (onRerender) onRerender();
    });
    const edInline = root.querySelector('[data-edit-inline]');
    if (edInline) edInline.onclick = () => openInlineEditor(n);
    root.querySelectorAll('[data-bind-layer]').forEach(b => b.onclick = () => {
      BP.closeModal();
      if (BP.app && BP.app.openLayer) BP.app.openLayer(b.dataset.bindPage, b.dataset.bindLayer);
    });
  }

  function openNodeConfigModal(n) {
    if (!n) return;
    if (n.op === 'inline') { openInlineEditor(n); return; }
    const p = pipe();
    const om = opMeta(n.op);
    const ins = p.edges.filter(e => e.to === n.id).map(e => (p.nodes.find(x => x.id === e.from) || {}).name).filter(Boolean);
    const params = (BP.state.doc.params || []).map(x => '${' + x.name + '}');
    const chipsHtml = (ins.length || params.length)
      ? `<div style="margin-bottom:12px;padding:8px 10px;background:var(--panel-2);border-radius:6px;font-size:11px">
          ${ins.length ? `<div><span class="muted">Upstream inputs:</span> ${ins.map((x, i) => `<code>${U.esc(x)}</code>${i === 0 ? ' <span class="muted">(<code>{{input}}</code>)</span>' : ''}`).join(', ')}</div>` : ''}
          ${params.length ? `<div style="margin-top:4px"><span class="muted">Parameters:</span> ${params.map(x => `<code>${U.esc(x)}</code>`).join(' ')}</div>` : ''}
        </div>` : '';

    const mountBody = (root) => {
      const host = root.querySelector('#fm-cfg');
      host.innerHTML = configFieldsHtml(n);
      bindConfigFields(host, n, () => mountBody(root));
    };

    const buttons = [];
    if (n.kind === 'extract') {
      buttons.push({
        label: 'Preview data',
        onClick: () => {
          BP.closeModal();
          F.previewNode(n.id);
          return false;
        }
      });
    }
    buttons.push(
      { label: 'Delete card', danger: true, onClick: () => deleteNode(n.id) },
      { label: 'Done', primary: true, onClick: () => { F.renderNodes(); F.renderInspector(); F.refreshCode(); } }
    );
    BP.modal({
      title: `Configure ${n.name} — ${om.label}`,
      body: `${chipsHtml}
        <div class="grid2" style="margin-bottom:10px">
          <div class="field"><label>Relation / Dataset name</label><input class="inp mono" id="fm-name" value="${U.esc(n.name)}" /></div>
          <div class="field"><label>Notes</label><input class="inp" id="fm-note" value="${U.esc(n.note || '')}" placeholder="Optional comment" /></div>
        </div>
        <div id="fm-cfg"></div>`,
      onMount: (root) => {
        root.querySelector('#fm-name').onchange = (e) => { n.name = U.ident(e.target.value); BP.commit('Rename flow node'); F.renderNodes(); F.renderInspector(); F.refreshCode(); };
        root.querySelector('#fm-note').onchange = (e) => { n.note = e.target.value; BP.commit('Flow note'); F.renderNodes(); F.renderInspector(); };
        mountBody(root);
      },
      buttons
    });
  }

  F.previewNode = async function (id) {
    const n = (pipe().nodes || []).find(x => x.id === id);
    if (!n) return;
    if (!BP.requireEngine('Previewing extract data')) return;
    const root = BP.modal({
      title: `Preview — ${n.name}`,
      wide: true,
      body: `<div class="empty">Reading ${U.esc(summaryText(n))}…</div>`,
      buttons: [{ label: 'Close' }]
    });
    try {
      const res = await BP.api('/api/pipeline/preview', {
        blueprint: BP.state.doc,
        nodeId: id,
        previewRows: 25
      });
      if (!document.body.contains(root)) return;
      const p = res.preview || {};
      const cols = p.columns || [];
      const rows = p.rows || [];
      const total = p.rowCount == null ? rows.length : p.rowCount;
      const table = cols.length
        ? `<table class="data-table"><thead><tr>${cols.map(c => `<th>${U.esc(c)}</th>`).join('')}</tr></thead>
            <tbody>${rows.map(r => `<tr>${r.map(v => `<td>${U.esc(v == null ? '' : v)}</td>`).join('')}</tr>`).join('')}</tbody></table>`
        : '<div class="empty">No columns returned.</div>';
      root.querySelector('.modal-body').innerHTML = `
        <div class="row" style="margin-bottom:8px">
          <span class="badge">${U.esc(res.node && res.node.op || n.op)}</span>
          <b>${U.esc(n.name)}</b>
          <span class="muted">${U.esc(summaryText(n))}</span>
          <span class="grow"></span>
          <span class="muted mono">${U.esc(rows.length)} of ${U.esc(total)} row(s)</span>
        </div>
        ${rows.length ? '' : '<div class="hint" style="margin-bottom:8px">The extract returned no rows.</div>'}
        <div class="scroll" style="max-height:52vh">${table}</div>`;
    } catch (e) {
      if (!document.body.contains(root)) return;
      root.querySelector('.modal-body').innerHTML = `<div class="empty">Preview failed: ${U.esc(e.message)}</div>`;
    }
  };

  F.renderInspector = function () {
    const box = document.getElementById('flow-inspector');
    if (!box) return;
    const p = pipe();
    if (selEdgeId) {
      const ed = p.edges.find(e => e.id === selEdgeId);
      if (ed) {
        const a = p.nodes.find(n => n.id === ed.from), b = p.nodes.find(n => n.id === ed.to);
        box.innerHTML = `<div class="section">
          <div class="section-head"><span>Connection</span></div>
          <div style="margin-bottom:10px"><b>${U.esc(a ? a.name : ed.from)}</b> → <b>${U.esc(b ? b.name : ed.to)}</b></div>
          <button class="btn danger block" id="f-del-edge">${BP.icon('trash', true)}Delete connection</button>
        </div>`;
        box.querySelector('#f-del-edge').onclick = () => deleteEdge(ed.id);
        return;
      }
    }
    const n = p.nodes.find(x => x.id === BP.state.ui.flowSel);
    if (!n) {
      box.innerHTML = `<div class="section"><div class="section-head"><span>ELT Pipeline</span></div>
        <div class="hint">Click a card to edit its conditions here, or <b>click the bottom bar of any card</b> (or double-click it) to open the full editor.</div>
        <div class="hint" style="margin-top:10px">Use <code>\${param_name}</code> in paths, queries or filters to inject Blueprint parameters.</div>
      </div>`;
      return;
    }
    const multiCount = flowSelectedIds().length;
    const ins = p.edges.filter(e => e.to === n.id);
    const outs = p.edges.filter(e => e.from === n.id);

    box.innerHTML = `
      <div class="section">
        <div class="section-head">
          <span>${U.esc(n.kind.toUpperCase())} · ${U.esc(n.op)}</span>
          <div class="row" style="gap:2px">
            ${n.kind === 'extract' ? `<button class="icon-btn" id="f-preview-node" title="Preview extract data">${BP.icon('eye', true)}</button>` : ''}
            <button class="icon-btn" id="f-pop-node" title="Open full editor">${BP.icon('settings', true)}</button>
            <button class="icon-btn" id="f-del-node" title="Delete node">${BP.icon('trash', true)}</button>
          </div>
        </div>
        ${multiCount > 1 ? `<div class="hint" style="margin-bottom:10px">${multiCount} nodes selected — editing <b>${U.esc(n.name)}</b>. Drag any selected card to move the group.</div>` : ''}
        <div class="field"><label>Relation / Dataset name</label><input class="inp mono" id="f-name" value="${U.esc(n.name)}" /></div>
        <div class="field"><label>Notes</label><input class="inp" id="f-note" value="${U.esc(n.note || '')}" placeholder="Optional comment" /></div>
      </div>
      <div class="section" id="f-cfg-sec"><div class="section-head"><span>Conditions &amp; Config</span></div>${configFieldsHtml(n)}</div>
      <div class="section">
        <div class="section-head"><span>Connections</span></div>
        <div class="lbl" style="margin-bottom:4px">Incoming (${ins.length})</div>
        ${ins.map(e => {
          const s = p.nodes.find(x => x.id === e.from);
          return `<div class="row" style="padding:3px 0"><span class="grow mono" style="font-size:11px">← ${U.esc(s ? s.name : e.from)}</span><button class="icon-btn" data-de="${U.esc(e.id)}" title="Remove connection">${BP.icon('x', true)}</button></div>`;
        }).join('') || '<div class="hint" style="margin-bottom:6px">No incoming connections.</div>'}
        <div class="lbl" style="margin:8px 0 4px">Outgoing (${outs.length})</div>
        ${outs.map(e => {
          const t = p.nodes.find(x => x.id === e.to);
          return `<div class="row" style="padding:3px 0"><span class="grow mono" style="font-size:11px">→ ${U.esc(t ? t.name : e.to)}</span><button class="icon-btn" data-de="${U.esc(e.id)}" title="Remove connection">${BP.icon('x', true)}</button></div>`;
        }).join('') || '<div class="hint">No outgoing connections.</div>'}
      </div>`;

    box.querySelector('#f-name').onchange = (e) => { n.name = U.ident(e.target.value); BP.commit('Rename flow node'); F.render(); };
    box.querySelector('#f-note').onchange = (e) => { n.note = e.target.value; BP.commit('Flow note'); F.renderNodes(); };
    const previewBtn = box.querySelector('#f-preview-node');
    if (previewBtn) previewBtn.onclick = () => F.previewNode(n.id);
    box.querySelector('#f-del-node').onclick = () => deleteNode(n.id);
    box.querySelector('#f-pop-node').onclick = () => openNodeConfigModal(n);
    box.querySelectorAll('[data-de]').forEach(b => b.onclick = () => deleteEdge(b.dataset.de));
    bindConfigFields(box.querySelector('#f-cfg-sec'), n, () => F.renderInspector());
  };

  /** Hydrate the drawer with code produced elsewhere (Workbench wiring). */
  F.setGeneratedCode = function (code) {
    pinnedCode = String(code || '');
    generatedCode = pinnedCode;
    drawerTab = 'code';
    updateDrawerTabs();
    F.renderDrawer();
  };

  F.clearGeneratedCode = function () { pinnedCode = ''; };

  F.refreshCode = async function () {
    const st = document.getElementById('flow-drawer-status');
    const hasGraphNodes = ((BP.state.doc && BP.state.doc.pipeline && BP.state.doc.pipeline.nodes) || []).length > 0;
    if (pinnedCode && !hasGraphNodes) {
      generatedCode = pinnedCode;
      if (st) st.textContent = 'Workbench wiring';
      F.renderDrawer();
      return;
    }
    if (BP.state.engine.online) {
      try {
        if (st) st.textContent = 'Generating…';
        const res = await BP.api('/api/generate', { blueprint: BP.state.doc });
        generatedCode = (res.files && res.files['pipeline.py']) || F.fallbackCode();
        if (st) st.textContent = 'Generated by Python engine';
      } catch (e) {
        generatedCode = F.fallbackCode();
        if (st) st.textContent = 'Error: ' + e.message;
      }
    } else {
      generatedCode = F.fallbackCode();
      if (st) st.textContent = 'Offline preview';
    }
    F.renderDrawer();
  };

  F.runPipeline = async function () {
    if (!BP.requireEngine('Running the ELT pipeline')) return;
    const st = document.getElementById('flow-drawer-status');
    if (st) st.textContent = 'Running pipeline…';
    try {
      const res = await BP.api('/api/pipeline/run', { blueprint: BP.state.doc, previewRows: 50 });
      lastRun = res;
      drawerTab = 'preview';
      updateDrawerTabs();
      F.renderDrawer();
      const count = Object.keys(res.datasets || {}).length;
      if (st) st.textContent = `OK · ${count} dataset(s)`;
      BP.toast(`Pipeline finished (${count} dataset${count === 1 ? '' : 's'})`);
    } catch (e) {
      if (st) st.textContent = 'Failed';
      BP.toast('Pipeline failed: ' + e.message, true);
    }
  };

  F.validatePipeline = async function () {
    if (!BP.requireEngine('Validating the blueprint and Data Flow pipeline')) return;
    try {
      const res = await BP.api('/api/validate', { blueprint: BP.state.doc });
      const errs = res.errors || [];
      const warns = res.warnings || [];
      const chk = res.checked || {};
      const renderItems = (items, tone) => items.map(it => `
        <div style="padding:7px 10px;border-radius:6px;background:var(--panel-2);border-left:3px solid ${tone};margin-bottom:6px">
          <div class="mono" style="font-size:11px;font-weight:600">${U.esc(it.code || 'issue')}${it.node ? ` · node ${U.esc(it.node)}` : ''}</div>
          <div style="font-size:12px;margin-top:2px">${U.esc(it.message || '')}</div>
        </div>
      `).join('');
      BP.modal({
        title: res.ok ? 'Validation Passed' : 'Validation Found Issues',
        body: `
          <div class="hint" style="margin-bottom:10px">
            Checked <b>${chk.pages ?? 0}</b> page(s), <b>${chk.frames ?? 0}</b> frame(s),
            <b>${chk.pipelineNodes ?? 0}</b> pipeline node(s), <b>${chk.bindings ?? 0}</b> binding(s),
            <b>${chk.aiTextPrompts ?? 0}</b> AI prompt(s).
          </div>
          <div class="lbl" style="margin-bottom:6px">Errors (${errs.length})</div>
          ${errs.length ? renderItems(errs, 'var(--danger, #ee5253)') : '<div class="hint" style="margin-bottom:10px">No errors.</div>'}
          <div class="lbl" style="margin:10px 0 6px">Warnings (${warns.length})</div>
          ${warns.length ? renderItems(warns, 'var(--warn, #f79f1f)') : '<div class="hint">No warnings.</div>'}
        `,
        buttons: [{ label: 'Close', primary: true }]
      });
    } catch (e) {
      BP.toast('Validation failed: ' + e.message, true);
    }
  };

  F.profilePipeline = async function () {
    if (!BP.requireEngine('Profiling published pipeline datasets')) return;
    try {
      BP.toast('Profiling datasets…');
      const res = await BP.api('/api/pipeline/profile', { blueprint: BP.state.doc, params: {}, sampleRows: 5 });
      const datasets = res.datasets || {};
      const names = Object.keys(datasets);
      const bodyHtml = names.map(name => {
        const ds = datasets[name] || {};
        const cols = ds.columns || [];
        const samples = (ds.sampleRows || []).slice(0, 5);
        const colNames = cols.map(c => c.name);
        const schemaTable = cols.length ? `
          <div style="overflow:auto;margin-bottom:8px">
            <table class="data-table">
              <thead><tr><th>Column</th><th>Dtype</th><th>Nulls</th><th>Distinct</th></tr></thead>
              <tbody>
                ${cols.map(c => `<tr>
                  <td>${U.esc(c.name)}</td>
                  <td>${U.esc(c.dtype)}</td>
                  <td>${U.esc(c.nullCount)}</td>
                  <td>${U.esc(c.distinctCount)}</td>
                </tr>`).join('')}
              </tbody>
            </table>
          </div>` : '<div class="hint">No columns.</div>';
        const sampleTable = samples.length ? `
          <div class="lbl" style="margin:6px 0 4px">Sample rows (up to 5)</div>
          <div style="overflow:auto">
            <table class="data-table">
              <thead><tr>${colNames.map(c => `<th>${U.esc(c)}</th>`).join('')}</tr></thead>
              <tbody>
                ${samples.map(row => `<tr>${colNames.map(c => `<td>${U.esc(row[c] == null ? '' : row[c])}</td>`).join('')}</tr>`).join('')}
              </tbody>
            </table>
          </div>` : '<div class="hint">No sample rows.</div>';
        return `<div style="margin-bottom:16px;padding:10px 12px;border-radius:8px;background:var(--panel-2);border:1px solid var(--border)">
          <div style="font-weight:600;margin-bottom:6px">
            ${U.esc(name)}
            <span class="muted mono">(${U.esc(ds.rowCount ?? 0)} rows · ${U.esc(ds.columnCount ?? cols.length)} cols${ds.truncated ? ' · truncated' : ''})</span>
          </div>
          ${schemaTable}
          ${sampleTable}
        </div>`;
      }).join('') || '<div class="hint">Pipeline returned no published datasets. Add a Publish → Dataset node and re-run.</div>';
      BP.modal({
        title: 'Dataset Profile',
        wide: true,
        body: bodyHtml,
        buttons: [{ label: 'Close', primary: true }]
      });
    } catch (e) {
      BP.toast('Profile failed: ' + e.message, true);
    }
  };

  F.exportPipeline = async function () {
    if (!BP.requireEngine('Exporting generated pipeline.py')) return;
    try {
      const res = await BP.api('/api/generate', { blueprint: BP.state.doc });
      const code = (res.files && res.files['pipeline.py']) || generatedCode || F.fallbackCode();
      U.download(code, 'pipeline.py', 'text/x-python');
      BP.toast('Downloaded pipeline.py');
    } catch (e) {
      BP.toast('Export pipeline.py failed: ' + e.message, true);
    }
  };

  F.autoArrange = function () {
    const p = pipe();
    const order = topoOrder(p);
    const depth = new Map();
    order.forEach(n => {
      const ins = p.edges.filter(e => e.to === n.id);
      const d = ins.length ? Math.max(...ins.map(e => (depth.get(e.from) || 0) + 1)) : 0;
      depth.set(n.id, d);
    });
    const cols = new Map();
    order.forEach(n => {
      const d = depth.get(n.id);
      if (!cols.has(d)) cols.set(d, []);
      cols.get(d).push(n);
    });
    cols.forEach((arr, d) => arr.forEach((n, i) => { n.x = 40 + d * 260; n.y = 40 + i * 140; }));
    BP.commit('Auto-arrange flow');
    F.render();
  };

  function updateDrawerTabs() {
    document.querySelectorAll('#flow-drawer-tabs button').forEach(b => b.classList.toggle('active', b.dataset.dtab === drawerTab));
  }

  // ------------------------------------------------------------ global data rules
  const RULE_TEMPLATE = `## Rule: <short name>
- **Applies to:** <datasets, columns, or stage>
- **When:** <condition or trigger>
- **Do:** <required action>
- **Do not:** <anti-pattern to avoid>
- **Verify:** <observable check>
- **Example:** <small concrete example>
`;
  const DR = (BP.dataRules = {});
  let rulesEditMode = false;
  let rulesDraft = null;

  DR.load = async function (force) {
    if (BP.state.dataRules && !force) return BP.state.dataRules;
    const res = await BP.api('/api/data-rules');
    BP.state.dataRules = res;
    return res;
  };

  DR.save = async function (markdown) {
    const res = await BP.api('/api/data-rules', { markdown }, { method: 'PUT' });
    BP.state.dataRules = res;
    return res;
  };

  DR.appendRule = function (markdown) {
    const base = String(markdown || '').replace(/\s*$/, '');
    return base + '\n\n' + RULE_TEMPLATE;
  };

  function rulesMetaLine(res) {
    const hash = String(res.sha256 || '').slice(0, 12);
    const when = res.updatedAt ? new Date(res.updatedAt).toLocaleString() : 'not saved';
    return `${res.file || 'DATA_RULES.md'} · ${res.bytes || 0} bytes · sha256:${hash} · ${when}`;
  }

  F.openDataRules = function () {
    drawerTab = 'rules';
    updateDrawerTabs();
    document.getElementById('flow-drawer').classList.remove('collapsed');
    F.renderDrawer();
  };

  F.renderDataRules = async function () {
    const body = document.getElementById('flow-drawer-body');
    if (!body) return;
    body.innerHTML = '<div class="empty">Loading global data rules…</div>';
    let res;
    try {
      res = await DR.load(false);
    } catch (e) {
      if (drawerTab === 'rules') body.innerHTML = `<div class="empty">Could not load data rules: ${U.esc(e.message)}</div>`;
      return;
    }
    if (drawerTab !== 'rules') return;
    if (rulesEditMode) {
      const draft = rulesDraft != null ? rulesDraft : (res.markdown || '');
      body.innerHTML = `<div style="padding:10px 14px">
        <div class="row" style="margin-bottom:8px;gap:8px;align-items:center">
          <div><b>Edit Global Data Rules</b><div class="hint">${U.esc(rulesMetaLine(res))}</div></div>
          <div class="grow"></div>
          <button class="btn sm" id="dr-cancel">Cancel</button>
          <button class="btn sm primary" id="dr-save">Save</button>
        </div>
        <textarea id="dr-editor" class="inp mono" spellcheck="false" style="width:100%;min-height:340px;resize:vertical;line-height:1.5">${U.esc(draft)}</textarea>
      </div>`;
      const editor = body.querySelector('#dr-editor');
      body.querySelector('#dr-cancel').onclick = () => {
        rulesEditMode = false;
        rulesDraft = null;
        F.renderDataRules();
      };
      body.querySelector('#dr-save').onclick = async () => {
        const btn = body.querySelector('#dr-save');
        btn.disabled = true;
        try {
          const saved = await DR.save(editor.value);
          rulesEditMode = false;
          rulesDraft = null;
          BP.toast('Data rules saved');
          F.renderDataRules();
          if (BP.blueprint && BP.blueprint.generateFiles) BP.blueprint.generateFiles();
          return saved;
        } catch (e) {
          BP.toast('Save failed: ' + e.message, true);
        } finally {
          btn.disabled = false;
        }
      };
      editor.focus();
      return;
    }
    body.innerHTML = `<div style="padding:10px 14px">
      <div class="row" style="margin-bottom:8px;gap:8px;align-items:center">
        <div>
          <b>Global Data Rules</b>
          <div class="hint">Applies to every project · ${U.esc(rulesMetaLine(res))}</div>
        </div>
        <div class="grow"></div>
        <button class="btn sm" id="dr-reload" title="Reload from disk">Reload</button>
        <button class="btn sm" id="dr-add">+ Add rule</button>
        <button class="btn sm" id="dr-edit">Edit</button>
      </div>
      <div class="md-preview">${BP.markdown(res.markdown || '')}</div>
    </div>`;
    body.querySelector('#dr-reload').onclick = async () => {
      try { await DR.load(true); F.renderDataRules(); } catch (e) { BP.toast('Reload failed: ' + e.message, true); }
    };
    body.querySelector('#dr-edit').onclick = () => {
      rulesDraft = res.markdown || '';
      rulesEditMode = true;
      F.renderDataRules();
    };
    body.querySelector('#dr-add').onclick = () => {
      rulesDraft = DR.appendRule(res.markdown || '');
      rulesEditMode = true;
      F.renderDataRules();
    };
  };

  F.renderDrawer = function () {
    const body = document.getElementById('flow-drawer-body');
    if (!body) return;
    if (drawerTab === 'rules') {
      F.renderDataRules();
      return;
    }
    if (drawerTab === 'code') {
      body.innerHTML = `<pre class="code">${U.esc(generatedCode || F.fallbackCode())}</pre>`;
    } else if (drawerTab === 'mermaid') {
      body.innerHTML = `<pre class="code">${U.esc(F.mermaid())}</pre>`;
    } else {
      if (!lastRun) { body.innerHTML = '<div class="empty">Click <b>Run</b> to execute the pipeline via DuckDB and preview published datasets.</div>'; return; }
      const names = Object.keys(lastRun.datasets || {});
      const dsHtml = names.map(name => {
        const d = lastRun.datasets[name];
        return `<div style="margin-bottom:14px">
          <div style="font-weight:600;margin-bottom:4px">${U.esc(name)} <span class="muted mono">(${d.rowCount} rows)</span></div>
          <table class="data-table"><thead><tr>${(d.columns || []).map(c => `<th>${U.esc(c)}</th>`).join('')}</tr></thead>
          <tbody>${(d.rows || []).map(r => `<tr>${r.map(v => `<td>${U.esc(v == null ? '' : v)}</td>`).join('')}</tr>`).join('')}</tbody></table>
        </div>`;
      }).join('') || '<div class="hint">Pipeline ran with no Publish → Dataset nodes.</div>';
      const logHtml = (lastRun.log && lastRun.log.length) ? `<pre class="log" style="margin-top:8px">${U.esc(lastRun.log.join('\n'))}</pre>` : '';
      body.innerHTML = `<div style="padding:10px 14px">${dsHtml}${logHtml}</div>`;
    }
  };

  F.focusNode = function (id) {
    const n = (pipe().nodes || []).find(x => x.id === id);
    if (!n) return false;
    setFlowSelection([id], id);
    selEdgeId = null;
    F.renderNodes();
    F.renderEdges();
    F.renderInspector();
    requestAnimationFrame(() => {
      const vp = document.getElementById('flow-viewport');
      if (!vp) return;
      vp.scrollTo({
        left: Math.max(0, n.x + 105 - vp.clientWidth / 2),
        top: Math.max(0, n.y + 40 - vp.clientHeight / 2),
        behavior: 'smooth'
      });
      const el = document.querySelector(`#flow-nodes [data-fn="${CSS.escape(id)}"]`);
      if (el) {
        el.classList.add('flash');
        setTimeout(() => el.classList.remove('flash'), 900);
      }
    });
    return true;
  };

  F.render = function () {
    F.renderDataFiles();
    F.renderNodes();
    F.renderEdges();
    F.renderInspector();
    F.refreshCode();
  };

  F.init = function () {
    F.renderPalette();
    const vp = document.getElementById('flow-viewport');
    vp.addEventListener('pointerdown', e => {
      if (e.target.id === 'flow-viewport' || e.target.id === 'flow-world' || e.target.id === 'flow-edges') {
        clearFlowSelection(); selEdgeId = null; F.renderNodes(); F.renderEdges(); F.renderInspector();
      }
    });
    vp.addEventListener('dragover', e => {
      if (e.dataTransfer && (e.dataTransfer.types.includes('application/x-blueprint-block') || e.dataTransfer.types.includes('text/plain'))) {
        e.preventDefault();
        e.dataTransfer.dropEffect = 'copy';
        vp.classList.add('drag-over');
      }
    });
    vp.addEventListener('dragleave', e => {
      if (e.target === vp) vp.classList.remove('drag-over');
    });
    vp.addEventListener('drop', e => {
      vp.classList.remove('drag-over');
      if (!e.dataTransfer) return;
      const slug = e.dataTransfer.getData('application/x-blueprint-block') || e.dataTransfer.getData('text/plain');
      if (!slug) return;
      e.preventDefault();
      const wr = document.getElementById('flow-world').getBoundingClientRect();
      const wx = Math.max(10, Math.round((e.clientX - wr.left) / 10) * 10);
      const wy = Math.max(10, Math.round((e.clientY - wr.top) / 10) * 10);
      F.insertBlock(slug, { at: { x: wx, y: wy } });
    });
    vp.addEventListener('contextmenu', e => {
      if (e.target.closest('[data-fn]') || e.target.closest('[data-eid]')) return;
      e.preventDefault();
      const wr = document.getElementById('flow-world').getBoundingClientRect();
      const wx = e.clientX - wr.left;
      const wy = e.clientY - wr.top;
      BP.menu(e.clientX, e.clientY, [
        { header: 'Add node here' },
        { label: 'CSV file', icon: 'file', action: () => addNodeAt('csv', wx, wy) },
        { label: 'Excel sheet', icon: 'sheet', action: () => addNodeAt('excel', wx, wy) },
        { label: 'DuckDB SQL', icon: 'code', action: () => addNodeAt('sql', wx, wy) },
        { label: 'Filter rows', icon: 'filter', action: () => addNodeAt('filter', wx, wy) },
        { label: 'Join', icon: 'merge', action: () => addNodeAt('join', wx, wy) },
        { label: 'Aggregate', icon: 'sigma', action: () => addNodeAt('aggregate', wx, wy) },
        { label: 'Group By', icon: 'group', action: () => addNodeAt('group_by', wx, wy) },
        { label: 'Validate', icon: 'shield', action: () => addNodeAt('validate', wx, wy) },
        { label: 'Publish dataset', icon: 'link', action: () => addNodeAt('dataset', wx, wy) },
        { label: 'Write CSV', icon: 'save', action: () => addNodeAt('write_csv', wx, wy) },
        'sep',
        { label: 'Auto-arrange pipeline', icon: 'layout-grid', action: F.autoArrange },
        { label: 'Run pipeline', icon: 'play', action: F.runPipeline }
      ]);
    });
    window.addEventListener('keydown', e => {
      if (BP.state.ui.ws !== 'flow') return;
      const t = e.target;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) return;
      const mod = e.ctrlKey || e.metaKey;
      const k = e.key.toLowerCase();
      if (mod && k === 'z') { e.preventDefault(); if (e.shiftKey) BP.redo(); else BP.undo(); return; }
      if (mod && k === 'y') { e.preventDefault(); BP.redo(); return; }
      if (mod && k === 'a') { e.preventDefault(); setFlowSelection((pipe().nodes || []).map(n => n.id)); selEdgeId = null; F.renderNodes(); F.renderEdges(); F.renderInspector(); return; }
      if (mod && k === 'd' && flowSelectedIds().length) { e.preventDefault(); duplicateSelectedNodes(); return; }
      if (k === 'delete' || k === 'backspace') {
        if (selEdgeId) { e.preventDefault(); deleteEdge(selEdgeId); }
        else if (flowSelectedIds().length) { e.preventDefault(); deleteSelectedNodes(); }
      }
      if (k === 'escape') { clearFlowSelection(); selEdgeId = null; F.renderNodes(); F.renderEdges(); F.renderInspector(); }
    });
    document.querySelectorAll('#flow-drawer-tabs button').forEach(b => b.onclick = () => {
      drawerTab = b.dataset.dtab; updateDrawerTabs(); F.renderDrawer();
    });
    document.getElementById('btn-flow-arrange').onclick = F.autoArrange;
    document.getElementById('btn-flow-validate').onclick = F.validatePipeline;
    document.getElementById('btn-flow-profile').onclick = F.profilePipeline;
    document.getElementById('btn-flow-rules').onclick = F.openDataRules;
    document.getElementById('btn-flow-refresh').onclick = () => { F.clearGeneratedCode(); F.refreshCode(); };
    document.getElementById('btn-flow-run').onclick = F.runPipeline;
    document.getElementById('btn-flow-copy').onclick = () => {
      U.copy(drawerTab === 'mermaid' ? F.mermaid() : (generatedCode || F.fallbackCode()), drawerTab === 'mermaid' ? 'Mermaid' : 'pipeline.py');
    };
    document.getElementById('btn-flow-export').onclick = F.exportPipeline;
    document.getElementById('btn-flow-drawer-toggle').onclick = () => {
      document.getElementById('flow-drawer').classList.toggle('collapsed');
    };
    BP.on('doc', () => { if (BP.state.ui.ws === 'flow') F.render(); });
    BP.on('projectFolder', () => { F.renderDataFiles(); if (BP.state.ui.ws === 'flow') F.renderInspector(); });
    F.renderDataFiles();
  };
})();
