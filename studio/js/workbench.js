/* Blueprint Studio — Workbench v2
 * Template-first intake → Real Data Flow ELT DAG → Design Links → Themes → Blueprint & Build
 *
 * manifest.json is the shared contract; every wiring or slot edit synchronizes
 * blueprint.json (pipeline.nodes, pipeline.edges, node.bind, node.aiText,
 * metrics, theme) so all 5 tabs operate on the exact same live document.
 */
(function () {
  'use strict';
  const BP = window.BP;
  const U = BP.util;
  const W = (BP.workbench = {});

  const S = (W.state = {
    manifest: null,
    pipeline: '',
    markdown: '',
    previews: {},
    projects: [],
    activeTab: 'inspector', // inspector | dataflow | code | md
    selectedSlotId: null,
    filter: 'all',
    search: '',
    busy: false,
  });

  const $ = (id) => document.getElementById(id);
  const esc = (v) => U.esc(v == null ? '' : String(v));
  const KIND = { metric: 'Metric', text: 'AI Text', visual: 'Visual', table: 'Table' };
  const STATUS = { unlinked: 'Needs data', linked: 'Linked', ignored: 'Ignored' };

  function readB64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error('Could not read ' + file.name));
      reader.onload = () => {
        const raw = String(reader.result || '');
        resolve(raw.slice(raw.indexOf(',') + 1));
      };
      reader.readAsDataURL(file);
    });
  }

  function api(path, body) {
    return BP.api(path, body);
  }

  function dataFlowDatasets() {
    const pipeNodes = (BP.state.doc && BP.state.doc.pipeline && BP.state.doc.pipeline.nodes) || [];
    const profiled = {};
    ((S.manifest && S.manifest.data_sources) || []).forEach((ds) => {
      if (ds.kind === 'dataflow' && ds.dataset) profiled[ds.dataset] = ds;
    });
    const out = [];
    const seen = new Set();
    pipeNodes.forEach((n) => {
      if (n.op === 'dataset' && n.name && !seen.has(n.name)) {
        seen.add(n.name);
        const prof = profiled[n.name];
        const tbl = prof && prof.tables && prof.tables[0];
        out.push({
          name: n.name,
          path: 'dataflow://' + n.name,
          publishNodeId: n.id,
          rows: tbl ? tbl.rows : null,
          columns: tbl ? (tbl.columns || []) : [],
          profiled: !!prof,
        });
      }
    });
    return out;
  }

  function allTables() {
    const out = [];
    const seen = new Set();
    dataFlowDatasets().forEach((df) => {
      seen.add(df.name);
      out.push({
        name: df.name,
        label: '⚡ ' + df.name + ' (Data Flow)',
        sourcePath: df.path,
        isDataFlow: true,
        rows: df.rows,
        columns: df.columns || [],
      });
    });
    const sources = (S.manifest && S.manifest.data_sources) || [];
    sources.forEach((ds) => {
      if (ds.kind === 'dataflow') return;
      (ds.tables || []).forEach((t) => {
        const key = String(t.name || '');
        if (!key) return;
        if (seen.has(key)) {
          const existing = out.find((x) => x.name === key);
          if (existing && !(existing.columns || []).length && (t.columns || []).length) {
            existing.columns = t.columns;
            existing.rows = existing.rows == null ? t.rows : existing.rows;
          }
          return;
        }
        seen.add(key);
        out.push({
          name: key,
          label: key + ' (' + (ds.name || ds.kind) + ')',
          sourcePath: ds.path,
          isDataFlow: false,
          rows: t.rows,
          columns: t.columns || [],
        });
      });
    });
    return out;
  }

  function currentParamsList() {
    const docParams = (BP.state.doc && BP.state.doc.params) || [];
    const manParams = (S.manifest && S.manifest.params) || [];
    return docParams.length ? docParams : manParams;
  }

  function currentParamsMap() {
    const map = {};
    currentParamsList().forEach((p) => {
      if (p && p.name) map[p.name] = p.default == null ? '' : String(p.default);
    });
    return map;
  }

  function currentSlot() {
    if (!S.manifest || !(S.manifest.slots || []).length) return null;
    const found = S.manifest.slots.find((s) => s.id === S.selectedSlotId);
    if (found) return found;
    const first = S.manifest.slots.find((s) => s.status !== 'ignored') || S.manifest.slots[0];
    S.selectedSlotId = first ? first.id : null;
    return first || null;
  }

  // ------------------------------------------------------------------- render
  function renderAll() {
    renderStrip();
    renderProjects();
    renderDropState();
    renderSummary();
    renderSchema();
    renderParams();
    renderSlots();
    renderRightTab();
    updateActions();
  }

  function renderParams() {
    const box = $('wb-params');
    const bar = $('wb-params-bar');
    if (!box || !bar) return;
    const list = currentParamsList();
    bar.classList.toggle('hidden', !S.manifest && !list.length);
    if (!list.length) {
      box.innerHTML = '<span class="muted" style="font-size:11px">No parameters yet — click + Param to add report_period or as_of_date.</span>';
      return;
    }
    box.innerHTML = list.map((p, idx) => {
      const isDate = p.type === 'date' || /date/i.test(p.name);
      const isCore = p.name === 'report_period' || p.name === 'as_of_date';
      return `<div class="wb-param-chip" title="${esc(p.description || ('Use {{' + p.name + '}} in titles or Data Flow'))}">
        <span class="wb-pk">${esc(p.name)}</span>
        <input class="wb-pv" data-pidx="${idx}" data-pname="${esc(p.name)}" type="${isDate ? 'date' : 'text'}" value="${esc(p.default || '')}" placeholder="value" />
        ${isCore ? '' : `<button type="button" class="wb-px" data-pdel="${idx}" title="Remove parameter">×</button>`}
      </div>`;
    }).join('');

    box.querySelectorAll('[data-pidx]').forEach((inp) => {
      inp.onchange = () => {
        const name = inp.dataset.pname;
        const val = inp.value;
        saveParamsOverride({ [name]: val });
      };
    });
    box.querySelectorAll('[data-pdel]').forEach((btn) => {
      btn.onclick = () => {
        const listCopy = currentParamsList().map((x) => Object.assign({}, x));
        listCopy.splice(Number(btn.dataset.pdel), 1);
        saveParamsList(listCopy);
      };
    });
  }

  function renderStrip() {
    const m = S.manifest;
    const doc = BP.state.doc || {};
    const stTpl = $('wb-st-template');
    const stFlow = $('wb-st-flow');
    const stWire = $('wb-st-wiring');
    const stTheme = $('wb-st-theme');
    const stBuild = $('wb-st-build');

    if (stTpl) {
      stTpl.textContent = m
        ? `${m.name} · ${(m.slots || []).length} slots`
        : 'Drop a file or sync blueprint';
    }
    const pipeNodes = (doc.pipeline && doc.pipeline.nodes) || [];
    const extCount = pipeNodes.filter((n) => n.kind === 'extract').length;
    const pubCount = pipeNodes.filter((n) => n.op === 'dataset').length;
    if (stFlow) {
      stFlow.textContent = `${extCount} extract → ${pubCount} dataset${pubCount === 1 ? '' : 's'}`;
    }
    const slots = (m && m.slots) || [];
    const activeSlots = slots.filter((s) => s.status !== 'ignored');
    const linkedCount = slots.filter((s) => s.status === 'linked').length;
    if (stWire) {
      stWire.textContent = m
        ? `${linkedCount} / ${activeSlots.length} linked`
        : '0 / 0 linked';
    }
    if (stTheme) {
      const th = doc.theme || {};
      const cols = th.colors || {};
      const swatches = [cols.primary, cols.secondary, cols.accent2 || cols.accent1].filter(Boolean);
      stTheme.innerHTML = `<span class="wb-swatches">${swatches.map((c) => `<i style="background:${esc(c)}"></i>`).join('')}</span>${esc(th.name || 'Default theme')}`;
    }
    if (stBuild) {
      stBuild.textContent = m && m.status === 'built'
        ? `Built · ${(m.report && m.report.baked_nodes) || linkedCount} nodes`
        : (m && linkedCount ? 'Ready to build' : 'Not built yet');
    }
  }

  function renderDropState() {
    const drop = $('wb-drop');
    if (!drop) return;
    drop.classList.toggle('compact', !!S.manifest);
  }

  function renderProjects() {
    const sel = $('wb-projects');
    if (!sel) return;
    const current = S.manifest ? S.manifest.project_id : '';
    const list = S.projects || [];
    sel.innerHTML = list.length
      ? list.map((p) => `<option value="${esc(p.project_id)}"${p.project_id === current ? ' selected' : ''}>${esc(p.name)} · ${esc(p.status)} · ${p.linked_count}/${p.slot_count}</option>`).join('')
      : '<option value="">No workbench projects yet</option>';
  }

  function renderSummary() {
    const box = $('wb-summary');
    const badge = $('wb-status');
    if (!box || !badge) return;
    const m = S.manifest;
    if (!m) {
      box.innerHTML = '';
      badge.textContent = '—';
      badge.className = 'wb-badge';
      return;
    }
    const slots = m.slots || [];
    const counts = { metric: 0, text: 0, visual: 0, table: 0, linked: 0, unlinked: 0, ignored: 0 };
    slots.forEach((s) => {
      counts[s.kind] = (counts[s.kind] || 0) + 1;
      counts[s.status] = (counts[s.status] || 0) + 1;
    });
    const active = Math.max(1, slots.length - counts.ignored);
    const pct = Math.min(100, Math.round((counts.linked / active) * 100));
    badge.textContent = m.status || 'ingested';
    badge.className = 'wb-badge st-' + (m.status || 'ingested');
    box.innerHTML = `
      <div class="wb-meter"><div class="wb-meter-fill" style="width:${pct}%"></div></div>
      <div class="wb-counts">
        <span><b>${counts.linked}</b>/${slots.length - counts.ignored} wired</span>
        <span class="s-unlinked">${counts.unlinked} open</span>
        <span class="s-ignored">${counts.ignored} ignored</span>
        <span class="muted">·</span>
        <span>${counts.metric}M ${counts.table}Tb ${counts.visual}V ${counts.text}AI</span>
      </div>`;
  }

  function renderSchema() {
    const box = $('wb-schema');
    const sel = $('wb-ds-select');
    const m = S.manifest;
    if (!box || !sel) return;
    const dfList = dataFlowDatasets();
    const sources = (m && m.data_sources) || [];
    const fileSources = sources.filter((ds) => ds.kind !== 'dataflow');
    const activePath = S.selectedDataSource || (m && m.wiring && m.wiring.data_source) || '';

    let opts = '<option value="">— choose Data Flow dataset or attached file —</option>';
    if (dfList.length) {
      opts += '<optgroup label="Data Flow Datasets (Published)">' + dfList.map((df) => {
        const meta = df.rows != null ? ` · ${df.rows} rows` : ' · live DAG';
        return `<option value="${esc(df.path)}"${activePath === df.path ? ' selected' : ''}>⚡ ${esc(df.name)}${meta}</option>`;
      }).join('') + '</optgroup>';
    }
    if (fileSources.length) {
      opts += '<optgroup label="Attached Files">' + fileSources.map((ds) => {
        const rows = (ds.tables || []).reduce((n, t) => n + (t.rows || 0), 0);
        return `<option value="${esc(ds.path)}"${activePath === ds.path ? ' selected' : ''}>${esc(ds.name)} · ${esc(ds.kind)}${rows ? ' · ' + rows + ' rows' : ''}</option>`;
      }).join('') + '</optgroup>';
    }
    sel.innerHTML = opts;

    if (!m) { box.innerHTML = ''; return; }
    const active = sources.find((ds) => ds.path === activePath) || sources[sources.length - 1];
    if (!active) {
      box.innerHTML = dfList.length
        ? '<div class="hint">Select a published <b>Data Flow dataset</b> above (or attach a file) to wire template slots.</div>'
        : '<div class="hint">Attach a CSV, Parquet, Excel, DuckDB, or SQL schema file — or publish a dataset in <b>Data Flow</b>.</div>';
      return;
    }
    box.innerHTML = (active.tables || []).slice(0, 4).map((t) => `
      <details class="wb-table">
        <summary><b>${esc(t.name)}</b> <span class="muted">${active.kind === 'dataflow' ? 'Data Flow · ' : ''}${t.rows == null ? 'schema only' : t.rows + ' rows'} · ${(t.columns || []).length} cols</span></summary>
        <div class="wb-cols">${(t.columns || []).slice(0, 40).map((c) => `<span class="wb-col"><b>${esc(c.name)}</b><i>${esc(c.type)}</i></span>`).join('')}</div>
      </details>`).join('');
  }

  function filteredSlots() {
    const slots = (S.manifest && S.manifest.slots) || [];
    const q = (S.search || '').trim().toLowerCase();
    return slots.filter((s) => {
      if (S.filter === 'linked' && s.status !== 'linked') return false;
      if (S.filter === 'unlinked' && s.status !== 'unlinked') return false;
      if (S.filter === 'ignored' && s.status !== 'ignored') return false;
      if (['metric', 'table', 'visual', 'text'].includes(S.filter) && s.kind !== S.filter) return false;
      if (q) {
        const hay = `${s.id} ${s.name} ${s.legacy_value} ${s.dataset || ''} ${(s.binding && s.binding.column) || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function renderSlots() {
    const box = $('wb-slots');
    if (!box) return;
    if (!S.manifest || !(S.manifest.slots || []).length) {
      box.innerHTML = '<div class="empty">Drop a template file or click <b>Sync Active Blueprint</b> to inspect slots.</div>';
      return;
    }
    const list = filteredSlots();
    if (!list.length) {
      box.innerHTML = '<div class="empty">No slots match the current filter.</div>';
      return;
    }
    const groups = {};
    list.forEach((s) => {
      const key = s.page_label || ('Page ' + s.page);
      (groups[key] = groups[key] || []).push(s);
    });
    const sel = currentSlot();
    const selId = sel ? sel.id : null;
    box.innerHTML = Object.keys(groups).map((page) => `
      <div class="wb-page">
        <div class="wb-page-head">${esc(page)} <span class="muted">${groups[page].length}</span></div>
        ${groups[page].map((s) => slotRow(s, s.id === selId)).join('')}
      </div>`).join('');
    box.querySelectorAll('[data-sid]').forEach(bindSlotRow);
  }

  function slotRow(s, isSelected) {
    const preview = S.previews[s.id];
    const wired = preview && (preview.display || (preview.value != null ? String(preview.value) : '') || (preview.rows ? preview.rows.length + ' rows' : '') || preview.artifact);
    const dsBadge = s.dataset
      ? `<button type="button" class="wb-link-pill" data-act="open-flow" data-ds="${esc(s.dataset)}" title="Open ${esc(s.dataset)} in Data Flow">${BP.icon('link', true)}${esc(s.dataset)}${s.binding && s.binding.column ? '.' + esc(s.binding.column) : ''}</button>`
      : '';
    const designBtn = s.node_id && s.page_id
      ? `<button type="button" class="btn xs" data-act="open-design" title="Select and zoom to this layer on Design canvas">${BP.icon('frame', true)}Design</button>`
      : '';
    return `
      <div class="wb-slot s-${esc(s.status)}${isSelected ? ' selected' : ''}" data-sid="${esc(s.id)}">
        <div class="wb-slot-top">
          <span class="wb-kind k-${esc(s.kind)}">${KIND[s.kind] || s.kind}</span>
          <input class="wb-slot-name" value="${esc(s.name)}" title="Rename slot" />
          <span class="wb-status s-${esc(s.status)}">${STATUS[s.status] || s.status}</span>
        </div>
        <div class="wb-slot-meta">
          <code>${esc(s.placeholder)}</code>
          <span class="wb-legacy" title="Legacy template value">${esc(s.legacy_value || '—')}</span>
        </div>
        ${wired ? `<div class="wb-slot-wired">Live → <b>${esc(String(wired).slice(0, 110))}</b></div>` : ''}
        <div class="wb-slot-actions">
          ${dsBadge}
          ${designBtn}
          <button type="button" class="btn xs" data-act="test"${s.status === 'ignored' ? ' disabled' : ''}>Test</button>
          ${s.status === 'ignored'
            ? '<button type="button" class="btn xs" data-act="restore">Restore</button>'
            : '<button type="button" class="btn xs" data-act="ignore">Ignore</button>'}
        </div>
      </div>`;
  }

  function bindSlotRow(row) {
    const sid = row.dataset.sid;
    row.onclick = (e) => {
      if (e.target.closest('button, input, select')) return;
      S.selectedSlotId = sid;
      S.activeTab = 'inspector';
      renderSlots();
      renderRightTab();
    };
    const nameInput = row.querySelector('.wb-slot-name');
    if (nameInput) {
      nameInput.onclick = (e) => e.stopPropagation();
      nameInput.onchange = () => patchSlot(sid, { name: nameInput.value.trim() });
      nameInput.onkeydown = (e) => { if (e.key === 'Enter') nameInput.blur(); };
    }
    row.querySelectorAll('[data-act]').forEach((btn) => {
      btn.onclick = (e) => {
        e.stopPropagation();
        const act = btn.dataset.act;
        const slot = S.manifest && (S.manifest.slots || []).find((x) => x.id === sid);
        if (act === 'test') { S.selectedSlotId = sid; S.activeTab = 'inspector'; renderSlots(); testSlot(sid); }
        else if (act === 'ignore') patchSlot(sid, { status: 'ignored' });
        else if (act === 'restore') patchSlot(sid, { status: 'unlinked' });
        else if (act === 'open-flow') BP.app && BP.app.openDataset && BP.app.openDataset(btn.dataset.ds);
        else if (act === 'open-design' && slot && slot.page_id && slot.node_id) {
          BP.app && BP.app.openLayer && BP.app.openLayer(slot.page_id, slot.node_id);
        }
      };
    });
  }

  function renderRightTab() {
    const insp = $('wb-inspector');
    const dfmap = $('wb-dfmap');
    const code = $('wb-code');
    const md = $('wb-md');
    if (!insp) return;
    document.querySelectorAll('#wb-code-tabs button').forEach((b) => {
      b.classList.toggle('active', b.dataset.c === S.activeTab);
    });
    insp.classList.toggle('hidden', S.activeTab !== 'inspector');
    dfmap.classList.toggle('hidden', S.activeTab !== 'dataflow');
    code.classList.toggle('hidden', S.activeTab !== 'code');
    md.classList.toggle('hidden', S.activeTab !== 'md');

    if (S.activeTab === 'inspector') renderInspector();
    if (S.activeTab === 'dataflow') renderDataFlowMap();
    if (S.activeTab === 'code') code.textContent = S.pipeline || 'Attach a data source, then click Auto-Wire & Sync Data Flow.';
    if (S.activeTab === 'md') md.textContent = S.markdown || 'Build the blueprint to generate blueprint.md.';
  }

  function renderInspector() {
    const box = $('wb-inspector');
    if (!box) return;
    const slot = currentSlot();
    if (!slot) {
      box.innerHTML = '<div class="empty">Select a slot from the Template Inventory to inspect its Data Flow binding and run live verification.</div>';
      return;
    }
    const tables = allTables();
    const b = slot.binding || {};
    const curTable = b.table || slot.dataset || (tables[0] ? tables[0].name : '');
    const tObj = tables.find((t) => t.name === curTable) || tables[0] || { name: curTable, columns: [] };
    const cols = tObj.columns || [];
    const tableSelectHtml = () => {
      if (!tables.length) return '<select class="inp" id="wbi-table"><option value="">Choose Data Flow dataset or attach file</option></select>';
      const dfTables = tables.filter((t) => t.isDataFlow);
      const fileTables = tables.filter((t) => !t.isDataFlow);
      let h = '';
      if (dfTables.length) {
        h += '<optgroup label="Data Flow Datasets">' + dfTables.map((t) =>
          `<option value="${esc(t.name)}" data-src="${esc(t.sourcePath || '')}"${t.name === curTable ? ' selected' : ''}>${esc(t.label || t.name)}</option>`
        ).join('') + '</optgroup>';
      }
      if (fileTables.length) {
        h += '<optgroup label="Attached Files">' + fileTables.map((t) =>
          `<option value="${esc(t.name)}" data-src="${esc(t.sourcePath || '')}"${t.name === curTable ? ' selected' : ''}>${esc(t.label || t.name)}</option>`
        ).join('') + '</optgroup>';
      }
      return `<select class="inp" id="wbi-table">${h}</select>`;
    };
    const colOpts = (selected) => {
      const names = cols.map((c) => c.name);
      if (selected && !names.includes(selected)) names.unshift(selected);
      return '<option value="">— choose column —</option>' + names.map((c) => `<option value="${esc(c)}"${c === selected ? ' selected' : ''}>${esc(c)}</option>`).join('');
    };

    const preview = S.previews[slot.id];
    let fieldsHtml = '';
    if (slot.kind === 'metric') {
      fieldsHtml = `
        <div class="wb-form-grid">
          <div class="field"><label>Dataset / Table</label>
            ${tableSelectHtml()}
          </div>
          <div class="field"><label>Column</label>
            <select class="inp" id="wbi-col">${colOpts(b.column || '')}</select>
          </div>
          <div class="field"><label>Aggregation</label>
            <select class="inp" id="wbi-agg">${['last', 'sum', 'mean', 'min', 'max', 'count', 'first'].map((a) => `<option value="${a}"${(b.agg || 'last') === a ? ' selected' : ''}>${a}</option>`).join('')}</select>
          </div>
          <div class="field"><label>Display Format</label>
            <select class="inp" id="wbi-fmt">${[['currency', 'Currency ($1,234)'], ['percent', 'Percent (25.1%)'], ['number', 'Number (1,234)']].map(([k, l]) => `<option value="${k}"${(b.format || 'number') === k ? ' selected' : ''}>${l}</option>`).join('')}</select>
          </div>
        </div>`;
    } else if (slot.kind === 'table') {
      fieldsHtml = `
        <div class="wb-form-grid">
          <div class="field"><label>Dataset / Table</label>
            ${tableSelectHtml()}
          </div>
          <div class="field"><label>Max Rows</label>
            <input class="inp" id="wbi-limit" type="number" min="1" max="500" value="${esc(b.limit || 25)}" />
          </div>
        </div>
        <div class="field"><label>Columns (comma-separated, blank = all)</label>
          <input class="inp mono" id="wbi-cols" value="${esc((b.columns || []).join(', '))}" placeholder="${esc(cols.map((c) => c.name).join(', '))}" />
        </div>`;
    } else if (slot.kind === 'visual') {
      const themeColor = (BP.state.doc && BP.state.doc.theme && BP.state.doc.theme.chartPalette && BP.state.doc.theme.chartPalette[0]) || '#2D6E8E';
      fieldsHtml = `
        <div class="wb-form-grid">
          <div class="field"><label>Dataset / Table</label>
            ${tableSelectHtml()}
          </div>
          <div class="field"><label>Chart Type</label>
            <select class="inp" id="wbi-ctype">${[['bar', 'Column / Bar'], ['line', 'Line Trend'], ['area', 'Area'], ['barh', 'Horizontal Bar']].map(([k, l]) => `<option value="${k}"${(b.chart_type || 'bar') === k ? ' selected' : ''}>${l}</option>`).join('')}</select>
          </div>
          <div class="field"><label>Category (X-Axis)</label>
            <select class="inp" id="wbi-cat">${colOpts(b.category || '')}</select>
          </div>
          <div class="field"><label>Value (Y-Axis)</label>
            <select class="inp" id="wbi-col">${colOpts(b.column || '')}</select>
          </div>
          <div class="field"><label>Series Color (Theme-linked)</label>
            <input class="inp mono" id="wbi-color" value="${esc(b.color || themeColor)}" />
          </div>
          <div class="field"><label>Max Categories</label>
            <input class="inp" id="wbi-limit" type="number" min="1" max="100" value="${esc(b.limit || 24)}" />
          </div>
        </div>`;
    } else {
      fieldsHtml = `
        <div class="field"><label>AI Text Prompt (synced to Design &amp; Blueprint AI workflow)</label>
          <textarea class="inp" id="wbi-prompt" rows="2">${esc(b.prompt || '')}</textarea>
        </div>
        <div class="field"><label>Context / Grounding</label>
          <textarea class="inp" id="wbi-context" rows="2">${esc(b.context || '')}</textarea>
        </div>
        <div class="field"><label>Criteria / Style Guardrails</label>
          <input class="inp" id="wbi-criteria" value="${esc(b.criteria || '')}" />
        </div>
        <div class="field"><label>Explicit Text Override (leave blank to auto-compose from wired metrics)</label>
          <textarea class="inp" id="wbi-text" rows="2" placeholder="Optional override text…">${esc(b.text || '')}</textarea>
        </div>`;
    }

    let previewHtml = '';
    if (preview) {
      const wiredText = preview.display || (preview.value != null ? String(preview.value) : '');
      let body = '';
      if (preview.error) body = `<div class="wb-err">${esc(preview.error)}</div>`;
      else if (preview.rows && preview.columns) {
        body = `<div class="wb-table-wrap"><table class="wb-tableview"><thead><tr>${preview.columns.map((c) => `<th>${esc(c)}</th>`).join('')}</tr></thead>
          <tbody>${preview.rows.slice(0, 8).map((row) => `<tr>${row.map((v) => `<td>${esc(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
      } else if (preview.artifact && /\.(png|jpe?g|webp|svg)$/i.test(preview.artifact)) {
        body = `<img class="wb-artifact" src="/blueprint-files/${esc(S.manifest.project_id)}/${esc(preview.artifact)}?t=${Date.now()}" alt="${esc(slot.name)}" />`;
      }
      previewHtml = `
        <div class="wb-prev">
          <div class="wb-prev-head"><b>Live Verification</b> <span class="wb-badge st-${preview.ok ? 'built' : 'ingested'}">${preview.ok ? 'verified' : 'error'}</span></div>
          <div class="wb-prev-grid">
            <div><span class="muted">Legacy (Template)</span><b>${esc(slot.legacy_value || '—')}</b></div>
            <div><span class="muted">Live (Data Flow)</span><b>${esc(String(wiredText || (preview.rows ? preview.rows.length + ' rows' : preview.artifact || '—')).slice(0, 180))}</b></div>
          </div>
          ${body}
        </div>`;
    } else {
      previewHtml = '<div class="wb-prev-empty">Click <b>Test &amp; Verify Live</b> to run this slot against the attached data source and compare against the legacy template value.</div>';
    }

    box.innerHTML = `
      <div class="wb-insp-card">
        <div class="wb-insp-head">
          <div>
            <div class="row" style="gap:8px">
              <span class="wb-kind k-${esc(slot.kind)}">${KIND[slot.kind] || slot.kind}</span>
              <b>${esc(slot.name)}</b>
              <code class="mono" style="font-size:11px;color:var(--accent)">${esc(slot.placeholder)}</code>
            </div>
            <div class="muted" style="font-size:11px;margin-top:3px">${esc(slot.page_label || ('Page ' + slot.page))} · bbox ${slot.bbox.w}×${slot.bbox.h}px${slot.dataset ? ' · dataset: ' + esc(slot.dataset) : ''}</div>
          </div>
          <div class="row" style="gap:6px">
            ${slot.dataset ? `<button class="btn sm wb-link-btn" id="wbi-jump-flow">${BP.icon('link', true)}Open in Data Flow</button>` : ''}
            ${slot.node_id && slot.page_id ? `<button class="btn sm" id="wbi-jump-design">${BP.icon('frame', true)}Open in Design</button>` : ''}
          </div>
        </div>

        <div class="wb-form-grid" style="margin-bottom:8px">
          <div class="field"><label>Slot Name</label><input class="inp" id="wbi-name" value="${esc(slot.name)}" /></div>
          <div class="field"><label>Slot Kind</label>
            <select class="inp" id="wbi-kind">${[['metric', 'Metric (KPI Number)'], ['table', 'Table'], ['visual', 'Visual / Chart'], ['text', 'AI Narrative Text']].map(([k, l]) => `<option value="${k}"${slot.kind === k ? ' selected' : ''}>${l}</option>`).join('')}</select>
          </div>
        </div>

        ${fieldsHtml}

        <div class="row" style="margin-top:10px;gap:8px">
          <button class="btn primary" id="wbi-save">${BP.icon('check', true)}Save &amp; Sync to Data Flow</button>
          <button class="btn" id="wbi-test">${BP.icon('play', true)}Test &amp; Verify Live</button>
          <div class="grow"></div>
          ${slot.status === 'ignored'
            ? '<button class="btn sm" id="wbi-restore">Restore Slot</button>'
            : '<button class="btn sm" id="wbi-ignore">Ignore (Static Chrome)</button>'}
        </div>
      </div>
      ${previewHtml}`;

    const kindSel = $('wbi-kind');
    if (kindSel) kindSel.onchange = () => { slot.kind = kindSel.value; renderInspector(); };
    const tableSel = $('wbi-table');
    if (tableSel) tableSel.onchange = () => {
      slot.binding = Object.assign({}, slot.binding, { table: tableSel.value });
      renderInspector();
    };
    const saveBtn = $('wbi-save');
    if (saveBtn) saveBtn.onclick = () => saveSlotBinding(slot.id);
    const testBtn = $('wbi-test');
    if (testBtn) testBtn.onclick = async () => { await saveSlotBinding(slot.id, true); await testSlot(slot.id); };
    const jumpFlow = $('wbi-jump-flow');
    if (jumpFlow) jumpFlow.onclick = () => BP.app && BP.app.openDataset && BP.app.openDataset(slot.dataset);
    const jumpDesign = $('wbi-jump-design');
    if (jumpDesign) jumpDesign.onclick = () => BP.app && BP.app.openLayer && BP.app.openLayer(slot.page_id, slot.node_id);
    const igBtn = $('wbi-ignore');
    if (igBtn) igBtn.onclick = () => patchSlot(slot.id, { status: 'ignored' });
    const rsBtn = $('wbi-restore');
    if (rsBtn) rsBtn.onclick = () => patchSlot(slot.id, { status: 'unlinked' });
  }

  function renderDataFlowMap() {
    const box = $('wb-dfmap');
    if (!box) return;
    const doc = BP.state.doc || {};
    const nodes = (doc.pipeline && doc.pipeline.nodes) || [];
    const extracts = nodes.filter((n) => n.kind === 'extract');
    const publishes = nodes.filter((n) => n.op === 'dataset');
    const slots = (S.manifest && S.manifest.slots) || [];
    if (!publishes.length) {
      box.innerHTML = '<div class="empty">No Data Flow datasets published yet. Attach a data source and click <b>Auto-Wire &amp; Sync Data Flow</b> to build the live ELT DAG.</div>';
      return;
    }
    box.innerHTML = `
      <div class="wb-df-head">
        <div><b>Live ELT Lineage</b> · ${extracts.length} Extract → ${publishes.length} Published Dataset(s) → ${slots.filter((s) => s.dataset).length} Bound Layer(s)</div>
        <button class="btn sm primary" id="wb-df-open">${BP.icon('git-branch', true)}Open Full Data Flow DAG →</button>
      </div>
      ${publishes.map((pub) => {
        const bound = slots.filter((s) => s.dataset === pub.name);
        return `
          <div class="wb-df-card">
            <div class="wb-df-top">
              <button type="button" class="wb-link-pill" data-df-ds="${esc(pub.name)}">${BP.icon('link', true)}Dataset: ${esc(pub.name)}</button>
              <span class="muted">${bound.length} bound slot${bound.length === 1 ? '' : 's'}</span>
            </div>
            <div class="wb-df-slots">
              ${bound.length ? bound.map((s) => `
                <div class="wb-df-row">
                  <span class="wb-kind k-${esc(s.kind)}">${KIND[s.kind] || s.kind}</span>
                  <button type="button" class="wb-df-slot-btn" data-df-slot="${esc(s.id)}"><b>${esc(s.name)}</b> <code>${esc(s.placeholder)}</code></button>
                  <span class="muted mono" style="font-size:10px">${esc((s.binding && (s.binding.column || s.binding.table)) || '')}${s.binding && s.binding.agg ? ' (' + esc(s.binding.agg) + ')' : ''}</span>
                  <div class="grow"></div>
                  ${s.node_id && s.page_id ? `<button type="button" class="btn xs" data-df-layer="${esc(s.page_id)}|${esc(s.node_id)}">Design ↗</button>` : ''}
                </div>`).join('') : '<div class="hint">No slots bound to this dataset yet.</div>'}
            </div>
          </div>`;
      }).join('')}`;
    const openBtn = $('wb-df-open');
    if (openBtn) openBtn.onclick = () => BP.app.switchWorkspace('flow');
    box.querySelectorAll('[data-df-ds]').forEach((b) => {
      b.onclick = () => BP.app && BP.app.openDataset && BP.app.openDataset(b.dataset.dfDs);
    });
    box.querySelectorAll('[data-df-slot]').forEach((b) => {
      b.onclick = () => W.selectSlot(b.dataset.dfSlot);
    });
    box.querySelectorAll('[data-df-layer]').forEach((b) => {
      b.onclick = () => {
        const [pg, nid] = b.dataset.dfLayer.split('|');
        BP.app && BP.app.openLayer && BP.app.openLayer(pg, nid);
      };
    });
  }

  function updateActions() {
    const gen = $('wb-generate');
    const build = $('wb-build');
    const buildTop = $('wb-build-top');
    const has = !!S.manifest;
    const canBuild = has && (!!S.pipeline || ((S.manifest.slots || []).some((s) => s.status === 'linked')));
    if (gen) gen.disabled = !has || S.busy;
    if (build) build.disabled = !canBuild || S.busy;
    if (buildTop) buildTop.disabled = !canBuild || S.busy;
  }

  // ------------------------------------------------------------------ actions
  async function refreshProjects() {
    try {
      const res = await api('/api/workbench/projects');
      S.projects = res.projects || [];
      renderProjects();
    } catch (e) { /* engine offline */ }
  }

  function hydrateDoc(blueprint, theme) {
    if (!blueprint || !blueprint.pages) return;
    if (S.manifest) {
      blueprint.meta = Object.assign({}, blueprint.meta, {
        workbench: { project_id: S.manifest.project_id, schema: S.manifest.schema },
      });
    }
    BP.setDoc(blueprint);
    if (theme && typeof theme === 'object') {
      const base = BP.defaultTheme();
      BP.state.doc.theme = Object.assign({}, base, theme, {
        colors: Object.assign({}, base.colors, theme.colors || {}),
        typeScale: Object.assign({}, base.typeScale, theme.typeScale || {}),
      });
    }
    if (S.manifest) {
      BP.state.doc.meta = Object.assign({}, BP.state.doc.meta, {
        workbench: { project_id: S.manifest.project_id, schema: S.manifest.schema },
      });
    }
    BP.emit('doc');
    if (BP.render && BP.render.world) BP.render.world();
  }

  async function loadProject(slug) {
    if (!slug) return;
    try {
      const res = await api('/api/workbench/manifest?project=' + encodeURIComponent(slug));
      S.manifest = res.manifest;
      S.pipeline = res.pipeline || '';
      S.markdown = res.markdown || '';
      S.previews = {};
      BP.state.manifest = res.manifest;
      hydrateDoc(res.blueprint, res.theme);
      if (S.pipeline && BP.flow && BP.flow.setGeneratedCode) BP.flow.setGeneratedCode(S.pipeline);
      renderAll();
      BP.toast('Workbench → ' + (res.manifest.name || slug));
    } catch (e) {
      BP.toast('Open workbench project failed: ' + e.message, true);
    }
  }

  async function ingestFile(file) {
    if (!file) return;
    S.busy = true; updateActions();
    const status = $('wb-status');
    if (status) { status.textContent = 'parsing…'; status.className = 'wb-badge st-ingested'; }
    try {
      const data = await readB64(file);
      const res = await api('/api/workbench/ingest', { name: file.name, data });
      S.manifest = res.manifest;
      BP.state.manifest = res.manifest;
      S.pipeline = '';
      S.markdown = '';
      S.previews = {};
      S.selectedSlotId = null;
      hydrateDoc(res.blueprint, res.theme);
      await refreshProjects();
      renderAll();
      BP.toast(`Parsed ${res.manifest.slots.length} slot(s) + theme from ${file.name}`);
    } catch (e) {
      BP.toast('Ingest failed: ' + e.message, true);
    } finally {
      S.busy = false;
      updateActions();
    }
  }

  async function attachData(file) {
    if (!file || !S.manifest) return;
    S.busy = true; updateActions();
    try {
      const data = await readB64(file);
      const res = await api('/api/workbench/wiring', {
        projectId: S.manifest.project_id,
        dataName: file.name,
        data,
        attachOnly: true,
      });
      S.manifest = res.manifest;
      BP.state.manifest = res.manifest;
      renderAll();
      BP.toast('Attached ' + file.name + ' — click Auto-Wire & Sync Data Flow');
    } catch (e) {
      BP.toast('Data source failed: ' + e.message, true);
    } finally {
      S.busy = false; updateActions();
    }
  }

  async function generate() {
    if (!S.manifest) return;
    S.busy = true; updateActions();
    const status = $('wb-code-status');
    if (status) status.textContent = 'wiring Data Flow…';
    try {
      const ds = $('wb-ds-select') ? $('wb-ds-select').value : '';
      const res = await api('/api/workbench/wiring', {
        projectId: S.manifest.project_id,
        dataSource: ds || undefined,
      });
      S.manifest = res.manifest;
      S.pipeline = res.code || '';
      BP.state.manifest = res.manifest;
      if (res.blueprint) hydrateDoc(res.blueprint, res.blueprint.theme);
      if (BP.flow && BP.flow.setGeneratedCode) BP.flow.setGeneratedCode(S.pipeline);
      renderAll();
      if (status) status.textContent = `${res.linked} linked · ${res.unlinked.length} open`;
      BP.toast(`Wired ${res.linked} slot(s) into Data Flow & Design`);
    } catch (e) {
      if (status) status.textContent = 'failed';
      BP.toast('Wiring failed: ' + e.message, true);
    } finally {
      S.busy = false; updateActions();
    }
  }

  async function saveSlotBinding(sid, quiet) {
    if (!S.manifest) return;
    const slot = (S.manifest.slots || []).find((s) => s.id === sid);
    if (!slot) return;
    const patch = {
      name: $('wbi-name') ? $('wbi-name').value.trim() : slot.name,
      kind: $('wbi-kind') ? $('wbi-kind').value : slot.kind,
      status: 'linked',
    };
    if ($('wbi-table')) {
      const selEl = $('wbi-table');
      patch.table = selEl.value;
      const opt = selEl.options[selEl.selectedIndex];
      if (opt && opt.dataset && opt.dataset.src) patch.source = opt.dataset.src;
    }
    if ($('wbi-col')) patch.column = $('wbi-col').value;
    if ($('wbi-agg')) patch.agg = $('wbi-agg').value;
    if ($('wbi-fmt')) patch.format = $('wbi-fmt').value;
    if ($('wbi-cols')) patch.columns = $('wbi-cols').value;
    if ($('wbi-limit')) patch.limit = $('wbi-limit').value;
    if ($('wbi-ctype')) patch.chart_type = $('wbi-ctype').value;
    if ($('wbi-cat')) patch.category = $('wbi-cat').value;
    if ($('wbi-color')) patch.color = $('wbi-color').value;
    if ($('wbi-prompt')) patch.prompt = $('wbi-prompt').value;
    if ($('wbi-context')) patch.context = $('wbi-context').value;
    if ($('wbi-criteria')) patch.criteria = $('wbi-criteria').value;
    if ($('wbi-text')) patch.text = $('wbi-text').value;

    try {
      const res = await api('/api/workbench/slot-binding', {
        projectId: S.manifest.project_id,
        slotId: sid,
        patch,
        theme: BP.state.doc && BP.state.doc.theme,
      });
      if (!res.ok) throw new Error(res.error || 'save failed');
      S.manifest = res.manifest;
      S.pipeline = res.code || S.pipeline;
      BP.state.manifest = res.manifest;
      if (res.blueprint) hydrateDoc(res.blueprint, res.blueprint.theme);
      renderAll();
      if (!quiet) BP.toast(`Saved ${sid} → synced to Data Flow & Design`);
      return res;
    } catch (e) {
      BP.toast('Save binding failed: ' + e.message, true);
    }
  }

  async function testSlot(sid) {
    if (!S.manifest) return;
    S.selectedSlotId = sid;
    S.activeTab = 'inspector';
    try {
      const res = await api('/api/workbench/test-slot', {
        projectId: S.manifest.project_id,
        slotId: sid,
        theme: BP.state.doc && BP.state.doc.theme,
        params: currentParamsMap(),
      });
      S.previews[sid] = res;
      renderSlots();
      renderInspector();
      if (!res.ok) BP.toast('Slot failed: ' + (res.error || 'unknown'), true);
      else BP.toast(`Verified ${sid}: ${res.display || (res.rows ? res.rows.length + ' rows' : res.artifact || 'ok')}`);
    } catch (e) {
      S.previews[sid] = { ok: false, error: e.message };
      renderInspector();
      BP.toast('Test failed: ' + e.message, true);
    }
  }

  async function patchSlot(sid, patch) {
    if (!S.manifest) return;
    try {
      const res = await api('/api/workbench/manifest', {
        projectId: S.manifest.project_id,
        slots: [Object.assign({ id: sid }, patch)],
      });
      S.manifest = res.manifest;
      if (res.code !== undefined) S.pipeline = res.code;
      BP.state.manifest = res.manifest;
      if (res.blueprint) hydrateDoc(res.blueprint, res.blueprint.theme);
      renderAll();
      await refreshProjects();
    } catch (e) {
      BP.toast('Update failed: ' + e.message, true);
    }
  }

  async function syncFromActiveDoc(quiet) {
    if (!BP.state.doc || !BP.state.engine.online) return;
    try {
      const res = await api('/api/workbench/sync-doc', {
        projectId: (S.manifest && S.manifest.project_id) || undefined,
        blueprint: BP.state.doc,
      });
      if (!res.ok) return;
      S.manifest = res.manifest;
      if (res.code) S.pipeline = res.code;
      BP.state.manifest = res.manifest;
      if (res.blueprint) {
        BP.state.doc = BP.normalizeDoc(res.blueprint);
        BP.reindex();
      }
      await refreshProjects();
      renderAll();
      if (!quiet) BP.toast(`Synced ${res.manifest.slots.length} slot(s) from active blueprint`);
    } catch (e) {
      if (!quiet) BP.toast('Sync failed: ' + e.message, true);
    }
  }

  function enabledFormats() {
    const doc = BP.state.doc || {};
    const outputs = doc.outputs || {};
    const all = ['pdf', 'pptx', 'docx', 'xlsx', 'html', 'markdown'];
    const on = all.filter((f) => (outputs[f] || {}).enabled !== false);
    return on.length ? on : ['pdf'];
  }

  async function build(openBlueprint) {
    if (!S.manifest) return;
    S.busy = true; updateActions();
    const status = $('wb-code-status');
    if (status) status.textContent = 'building…';
    try {
      const res = await api('/api/workbench/build', {
        projectId: S.manifest.project_id,
        formats: enabledFormats(),
        params: currentParamsMap(),
      });
      if (!res.ok) throw new Error(res.error || 'build failed');
      S.manifest = res.manifest;
      BP.state.manifest = res.manifest;
      await loadProject(res.project_id);
      if (status) status.textContent = `built · ${res.baked} node(s) · ${(res.outputs || []).length} output(s)`;
      BP.toast(`Built ${res.project_id} · ${res.baked} node(s) baked`);
      if (openBlueprint) BP.app.switchWorkspace('blueprint');
      return res;
    } catch (e) {
      if (status) status.textContent = 'build failed';
      BP.toast('Build failed: ' + e.message, true);
    } finally {
      S.busy = false; updateActions();
    }
  }

  async function syncDataFlowDatasets(quiet) {
    if (!S.manifest) return;
    try {
      const res = await api('/api/workbench/dataflow-datasets', {
        projectId: S.manifest.project_id,
        blueprint: BP.state.doc,
        params: currentParamsMap(),
      });
      if (res.manifest) {
        S.manifest = res.manifest;
        BP.state.manifest = res.manifest;
      }
      renderAll();
      if (!quiet) {
        const n = (res.datasets || []).length;
        BP.toast(`Synced ${n} published Data Flow dataset${n === 1 ? '' : 's'}`);
      }
    } catch (e) {
      if (!quiet) BP.toast('Data Flow dataset sync failed: ' + e.message, true);
    }
  }

  async function saveParamsOverride(map) {
    if (!S.manifest) return;
    try {
      const res = await api('/api/workbench/params', {
        projectId: S.manifest.project_id,
        params: map,
      });
      if (res.manifest) {
        S.manifest = res.manifest;
        BP.state.manifest = res.manifest;
      }
      if (BP.state.doc && res.params) {
        BP.state.doc.params = res.params;
        BP.commit('Update Workbench parameters');
      }
      renderParams();
      if (S.selectedSlotId && S.previews[S.selectedSlotId]) {
        await testSlot(S.selectedSlotId);
      }
      BP.toast('Parameters updated → ' + Object.entries(map).map(([k, v]) => `${k}=${v}`).join(', '));
    } catch (e) {
      BP.toast('Parameter update failed: ' + e.message, true);
    }
  }

  async function saveParamsList(list) {
    if (!S.manifest) return;
    try {
      const res = await api('/api/workbench/params', {
        projectId: S.manifest.project_id,
        params: list,
      });
      if (res.manifest) {
        S.manifest = res.manifest;
        BP.state.manifest = res.manifest;
      }
      if (BP.state.doc && res.params) {
        BP.state.doc.params = res.params;
        BP.commit('Update Workbench parameters');
      }
      renderParams();
    } catch (e) {
      BP.toast('Parameter update failed: ' + e.message, true);
    }
  }

  async function openPrompt() {
    if (!S.manifest) return;
    const path = `${S.manifest.project_id}/wiring_prompt.md`;
    try {
      const res = await fetch(BP.state.engine.base + '/blueprint-files/' + path, { credentials: 'same-origin' });
      const text = res.ok ? await res.text() : '';
      BP.modal({
        title: 'Agent wiring prompt',
        body: `<div class="hint" style="margin-bottom:8px">Paste this into an agent, then import the JSON answers via Blueprint &amp; Build → Import AI Answers.</div>
               <pre class="code" style="max-height:60vh;overflow:auto">${esc(text || 'Run Auto-Wire & Sync Data Flow first.')}</pre>`,
        buttons: [{ label: 'Copy', action: () => U.copy(text || '', 'wiring_prompt.md') }, { label: 'Close', primary: true }],
      });
    } catch (e) {
      BP.toast('Could not open prompt: ' + e.message, true);
    }
  }

  W.selectSlot = function (slotId) {
    S.selectedSlotId = slotId;
    S.activeTab = 'inspector';
    renderSlots();
    renderRightTab();
    const row = document.querySelector(`#wb-slots [data-sid="${CSS.escape(slotId)}"]`);
    if (row) row.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  };

  W.render = function () {
    renderAll();
    refreshProjects();
  };

  W.init = function () {
    const drop = $('wb-drop');
    const fileInput = $('wb-file');
    if (drop && fileInput) {
      drop.onclick = () => fileInput.click();
      drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('over'); };
      drop.ondragleave = () => drop.classList.remove('over');
      drop.ondrop = (e) => {
        e.preventDefault(); drop.classList.remove('over');
        const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
        if (f) ingestFile(f);
      };
      fileInput.onchange = () => {
        const f = fileInput.files && fileInput.files[0];
        fileInput.value = '';
        if (f) ingestFile(f);
      };
    }

    const projects = $('wb-projects');
    if (projects) projects.onchange = () => loadProject(projects.value);

    const dsUpload = $('wb-ds-upload');
    const dsFile = $('wb-ds-file');
    if (dsUpload && dsFile) {
      dsUpload.onclick = () => dsFile.click();
      dsFile.onchange = () => {
        const f = dsFile.files && dsFile.files[0];
        dsFile.value = '';
        if (f) attachData(f);
      };
    }

    const search = $('wb-search');
    if (search) search.oninput = () => { S.search = search.value; renderSlots(); };
    document.querySelectorAll('#wb-filters .wb-fchip').forEach((b) => {
      b.onclick = () => {
        S.filter = b.dataset.f;
        document.querySelectorAll('#wb-filters .wb-fchip').forEach((x) => x.classList.toggle('active', x === b));
        renderSlots();
      };
    });

    const dsSel = $('wb-ds-select');
    if (dsSel) dsSel.onchange = async () => {
      S.selectedDataSource = dsSel.value;
      if (dsSel.value && dsSel.value.startsWith('dataflow://')) {
        await syncDataFlowDatasets(true);
      }
      renderSchema();
      renderInspector();
    };
    const dsRef = $('wb-ds-refresh');
    if (dsRef) dsRef.onclick = () => syncDataFlowDatasets(false);
    const paramAdd = $('wb-param-add');
    if (paramAdd) paramAdd.onclick = () => {
      const name = prompt('Parameter name (e.g. region, fiscal_year):');
      if (!name || !name.trim()) return;
      const clean = name.trim().replace(/[^a-zA-Z0-9_]+/g, '_');
      const val = prompt(`Default value for ${clean}:`, '');
      if (val === null) return;
      saveParamsOverride({ [clean]: val });
    };

    const gen = $('wb-generate');
    if (gen) gen.onclick = generate;
    const buildBtn = $('wb-build');
    if (buildBtn) buildBtn.onclick = () => build(true);
    const buildTop = $('wb-build-top');
    if (buildTop) buildTop.onclick = () => build(true);
    const syncBtn = $('wb-sync-doc');
    if (syncBtn) syncBtn.onclick = () => syncFromActiveDoc(false);
    const prompt = $('wb-open-prompt');
    if (prompt) prompt.onclick = openPrompt;
    const refresh = $('wb-refresh');
    if (refresh) refresh.onclick = () => { refreshProjects(); if (S.manifest) loadProject(S.manifest.project_id); };
    const newBtn = $('wb-new');
    if (newBtn) newBtn.onclick = () => { $('wb-file') && $('wb-file').click(); };

    document.querySelectorAll('#wb-code-tabs button').forEach((b) => {
      b.onclick = () => { S.activeTab = b.dataset.c; renderRightTab(); };
    });
    document.querySelectorAll('[data-goto]').forEach((b) => {
      b.onclick = () => {
        BP.app.switchWorkspace(b.dataset.goto);
      };
    });
    const copy = $('wb-copy');
    if (copy) copy.onclick = () => {
      const text = S.activeTab === 'md' ? S.markdown : S.pipeline;
      U.copy(text || '', S.activeTab === 'md' ? 'blueprint.md' : 'pipeline.py');
    };

    refreshProjects();
  };

  W.loadProject = loadProject;
  W.syncFromActiveDoc = syncFromActiveDoc;
  W.build = build;
  W.enabledFormats = enabledFormats;
})();
