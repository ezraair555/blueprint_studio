/* ==========================================================================
   Blueprint Studio — Portable Apache Airflow Integration Workspace
   Swappable Airflow server profiles (Local / Self-Hosted / AWS MWAA /
   Google Cloud Composer / Astronomer), Interactive Process Flow Cards +
   Offline SVG Flowchart + Two-Way Mermaid Editor, AST-verified DAG codegen,
   self-contained portable ZIP bundles, and live Airflow v1/v2 REST control.
   ========================================================================== */
(function () {
  'use strict';
  const BP = window.BP;
  const AF = (BP.airflow = {});

  const KIND_META = {
    params:   { badge: 'PARAMS',   color: '#38bdf8', bg: 'rgba(56,189,248,.16)' },
    pipeline: { badge: 'PIPELINE', color: '#a78bfa', bg: 'rgba(167,139,250,.16)' },
    ai_text:  { badge: 'AI TEXT',  color: '#f472b6', bg: 'rgba(244,114,182,.16)' },
    build:    { badge: 'BUILD',    color: '#34d399', bg: 'rgba(52,211,153,.16)' },
    publish:  { badge: 'PUBLISH',  color: '#fbbf24', bg: 'rgba(251,191,36,.16)' },
    sensor:   { badge: 'SENSOR',   color: '#60a5fa', bg: 'rgba(96,165,250,.16)' },
    branch:   { badge: 'GATE',     color: '#fb923c', bg: 'rgba(251,146,60,.16)' },
    python:   { badge: 'PYTHON',   color: '#2dd4bf', bg: 'rgba(45,212,191,.16)' },
    bash:     { badge: 'BASH',     color: '#94a3b8', bg: 'rgba(148,163,184,.16)' },
    notify:   { badge: 'NOTIFY',   color: '#c084fc', bg: 'rgba(192,132,252,.16)' },
  };

  const state = {
    initialized: false,
    profiles: [],
    activeProfileId: '',
    presets: [],
    schedulePresets: [],
    flowTemplates: [],
    taskKinds: [],
    projects: [],
    selectedTarget: '__active__',
    editingProfileId: null,
    graph: null,
    selectedTaskId: null,
    lastGen: null,
    lastBundle: null,
    lastRuns: null,
    connStatus: {},
    paramRows: [],
    activeTab: 'flow',
  };

  function el(id) { return document.getElementById(id); }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  async function api(path, opts) {
    const headers = Object.assign({ 'Content-Type': 'application/json' }, (opts && opts.headers) || {});
    if (BP.engine && BP.engine.token) headers.Authorization = 'Bearer ' + BP.engine.token;
    const res = await fetch(path, Object.assign({}, opts || {}, { headers }));
    const data = await res.json().catch(() => ({ ok: false, error: 'Invalid JSON response' }));
    if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
    return data;
  }

  function activeProfile() {
    return state.profiles.find(p => p.id === state.activeProfileId) || state.profiles[0] || null;
  }

  function providerLabel(p) {
    const map = {
      local: 'Local', self_hosted: 'Self-Hosted', mwaa: 'AWS MWAA',
      composer: 'Cloud Composer', astronomer: 'Astronomer', custom: 'Custom',
    };
    return map[p] || p || 'Custom';
  }

  function deployLabel(d) {
    const map = { bundle_zip: 'Portable ZIP', local_dags_dir: 'Local DAGs Dir', git_sync: 'Git-Sync Repo' };
    return map[d] || d || 'Portable ZIP';
  }

  function getSelectedProjectId() {
    return state.selectedTarget && state.selectedTarget !== '__active__' ? state.selectedTarget : '';
  }

  function collectConfigFromForm() {
    const formats = Array.from(document.querySelectorAll('#ws-airflow .af-fmt:checked')).map(c => c.value);
    const tags = (el('af-tags').value || '').split(',').map(t => t.trim()).filter(Boolean);
    const paramMappings = {};
    document.querySelectorAll('#af-params-list .af-param-row').forEach(row => {
      const k = (row.querySelector('.af-pk').value || '').trim();
      const v = (row.querySelector('.af-pv').value || '').trim();
      if (k) paramMappings[k] = v;
    });
    const out = {
      dag_id: (el('af-dag-id').value || '').trim(),
      schedule: (el('af-schedule').value || '').trim() || 'none',
      timezone: (el('af-timezone').value || 'America/New_York').trim(),
      execution_mode: el('af-exec-mode').value || 'inherit',
      ai_mode: el('af-ai-mode').value || 'reuse',
      owner: (el('af-owner').value || 'blueprint_studio').trim(),
      retries: parseInt(el('af-retries').value || '1', 10) || 0,
      retry_delay_minutes: parseInt(el('af-retry-delay').value || '5', 10) || 5,
      catchup: !!el('af-catchup').checked,
      tags: tags.length ? tags : ['blueprint-studio'],
      formats: formats.length ? formats : ['pdf', 'pptx'],
      param_mappings: paramMappings,
    };
    if (state.graph) out.graph = state.graph;
    return out;
  }

  function applyConfigToForm(cfg) {
    if (!cfg) return;
    el('af-dag-id').value = cfg.dag_id || '';
    el('af-schedule').value = cfg.schedule || '0 6 1 * *';
    el('af-timezone').value = cfg.timezone || 'America/New_York';
    el('af-exec-mode').value = cfg.execution_mode || 'inherit';
    el('af-ai-mode').value = cfg.ai_mode || 'reuse';
    el('af-owner').value = cfg.owner || 'blueprint_studio';
    el('af-retries').value = String(cfg.retries != null ? cfg.retries : 1);
    el('af-retry-delay').value = String(cfg.retry_delay_minutes != null ? cfg.retry_delay_minutes : 5);
    el('af-catchup').checked = !!cfg.catchup;
    el('af-tags').value = (cfg.tags || []).join(', ');
    const fmts = new Set((cfg.formats || ['pdf', 'pptx']).map(x => String(x).toLowerCase()));
    document.querySelectorAll('#ws-airflow .af-fmt').forEach(cb => { cb.checked = fmts.has(cb.value); });

    const schedSel = el('af-sched-preset');
    const matched = Array.from(schedSel.options).find(o => o.value === (cfg.schedule || 'none'));
    schedSel.value = matched ? matched.value : '__custom__';

    const pm = cfg.param_mappings || {};
    state.paramRows = Object.keys(pm).map(k => ({ key: k, value: pm[k] }));
    if (!state.paramRows.length) {
      state.paramRows = [
        { key: 'report_period', value: '{{ ds[:7] }}' },
        { key: 'as_of_date', value: '{{ ds }}' },
      ];
    }
    renderParamRows();

    if (cfg.graph) {
      state.graph = JSON.parse(JSON.stringify(cfg.graph));
      if (el('af-flow-dir')) el('af-flow-dir').value = state.graph.direction || 'LR';
      if (cfg.mermaid && el('af-mermaid-input')) el('af-mermaid-input').value = cfg.mermaid;
      renderFlowCanvas();
    }
  }

  function renderParamRows() {
    const host = el('af-params-list');
    if (!host) return;
    if (!state.paramRows.length) {
      host.innerHTML = '<div class="af-muted">No parameters mapped yet. Click "+ Add Param" to bind runtime parameters.</div>';
      return;
    }
    host.innerHTML = state.paramRows.map((row, idx) => (
      '<div class="af-param-row" data-idx="' + idx + '">' +
        '<input class="af-input mono af-pk" value="' + esc(row.key) + '" placeholder="param_name" />' +
        '<span class="af-arrow">→</span>' +
        '<input class="af-input mono af-pv" value="' + esc(row.value) + '" placeholder="{{ ds[:7] }} or static value" />' +
        '<button type="button" class="btn sm af-pdel" data-idx="' + idx + '" title="Remove parameter">×</button>' +
      '</div>'
    )).join('');
    host.querySelectorAll('.af-pdel').forEach(btn => {
      btn.addEventListener('click', () => {
        const i = parseInt(btn.dataset.idx, 10);
        state.paramRows.splice(i, 1);
        renderParamRows();
      });
    });
  }

  // -------------------------------------------------------------------------
  // Interactive Process Flow Cards + Offline SVG Flowchart + Card Inspector
  // -------------------------------------------------------------------------

  function computeLocalLayers(graph) {
    const nodes = (graph && graph.nodes) || [];
    const edges = (graph && graph.edges) || [];
    const byId = {};
    const preds = {};
    const adj = {};
    const indeg = {};
    nodes.forEach(n => { byId[n.id] = n; preds[n.id] = []; adj[n.id] = []; indeg[n.id] = 0; });
    edges.forEach(e => {
      if (byId[e.from] && byId[e.to] && e.from !== e.to) {
        adj[e.from].push(e.to);
        preds[e.to].push(e.from);
        indeg[e.to]++;
      }
    });
    const q = nodes.map(n => n.id).filter(id => indeg[id] === 0);
    const order = [];
    while (q.length) {
      const u = q.shift();
      order.push(u);
      adj[u].forEach(v => {
        indeg[v]--;
        if (indeg[v] === 0) q.push(v);
      });
    }
    const layers = {};
    order.forEach(id => {
      layers[id] = preds[id].length ? (1 + Math.max.apply(null, preds[id].map(p => layers[p] || 0))) : 0;
    });
    nodes.forEach(n => { n.layer = layers[n.id] != null ? layers[n.id] : 0; });
    return layers;
  }

  function cardMetaSummary(node) {
    const cfg = node.config || {};
    if (node.kind === 'build') {
      const fmts = (cfg.formats || []).filter(Boolean);
      return fmts.length ? ('outputs: ' + fmts.join(', ').toUpperCase()) : 'outputs: default formats';
    }
    if (node.kind === 'sensor') return 'watch: ' + (cfg.path || 'data');
    if (node.kind === 'branch') return 'gate: ' + (cfg.condition || 'ok');
    if (node.kind === 'bash') return '$ ' + (cfg.command || 'echo ok').slice(0, 24);
    if (node.kind === 'notify') return 'msg: ' + (cfg.message || node.label || '').slice(0, 24);
    if (node.kind === 'params') return '{{ ds }} / dag_run.conf';
    if (node.kind === 'pipeline') return 'DuckDB + pandas ELT';
    if (node.kind === 'ai_text') return 'ai_answers.json check';
    if (node.kind === 'publish') return 'verify + publish outputs';
    return 'custom python callable';
  }

  function renderFlowCanvas() {
    const stage = el('af-flow-stage');
    const svg = el('af-flow-svg');
    const cardsHost = el('af-flow-cards');
    const statsEl = el('af-flow-stats');
    if (!stage || !svg || !cardsHost || !state.graph) return;

    const g = state.graph;
    const nodes = g.nodes || [];
    const edges = g.edges || [];
    computeLocalLayers(g);

    if (statsEl) {
      statsEl.className = 'af-pill ok';
      statsEl.textContent = 'Valid DAG · ' + nodes.length + ' tasks · ' + edges.length + ' edges';
    }

    const dir = (g.direction || 'LR').toUpperCase();
    const isTD = dir === 'TD';
    const cardW = 176;
    const cardH = 82;
    const colGap = 54;
    const rowGap = 24;
    const padX = 20;
    const padY = 20;

    // Group nodes by layer
    const buckets = {};
    let maxLayer = 0;
    nodes.forEach(n => {
      const l = n.layer || 0;
      if (l > maxLayer) maxLayer = l;
      if (!buckets[l]) buckets[l] = [];
      buckets[l].push(n);
    });

    const maxPerLayer = Math.max(1, ...Object.values(buckets).map(arr => arr.length));
    const pos = {};
    let canvasW = 0;
    let canvasH = 0;

    if (!isTD) {
      const totalH = padY * 2 + maxPerLayer * cardH + Math.max(0, maxPerLayer - 1) * rowGap;
      for (let l = 0; l <= maxLayer; l++) {
        const list = buckets[l] || [];
        const colH = list.length * cardH + Math.max(0, list.length - 1) * rowGap;
        const startY = Math.max(padY, Math.round((totalH - colH) / 2));
        const x = padX + l * (cardW + colGap);
        list.forEach((n, i) => {
          pos[n.id] = { x, y: startY + i * (cardH + rowGap), w: cardW, h: cardH };
        });
      }
      canvasW = padX * 2 + (maxLayer + 1) * cardW + maxLayer * colGap;
      canvasH = Math.max(245, totalH);
    } else {
      const totalW = padX * 2 + maxPerLayer * cardW + Math.max(0, maxPerLayer - 1) * colGap;
      for (let l = 0; l <= maxLayer; l++) {
        const list = buckets[l] || [];
        const rowW = list.length * cardW + Math.max(0, list.length - 1) * colGap;
        const startX = Math.max(padX, Math.round((totalW - rowW) / 2));
        const y = padY + l * (cardH + 46);
        list.forEach((n, i) => {
          pos[n.id] = { x: startX + i * (cardW + colGap), y, w: cardW, h: cardH };
        });
      }
      canvasW = Math.max(540, totalW);
      canvasH = Math.max(260, padY * 2 + (maxLayer + 1) * cardH + maxLayer * 46);
    }

    cardsHost.style.width = canvasW + 'px';
    cardsHost.style.height = canvasH + 'px';
    svg.setAttribute('width', String(canvasW));
    svg.setAttribute('height', String(canvasH));
    svg.setAttribute('viewBox', '0 0 ' + canvasW + ' ' + canvasH);

    // Determine latest live run state if available
    const latestRunState = (state.lastRuns && state.lastRuns.ok && state.lastRuns.runs && state.lastRuns.runs[0])
      ? state.lastRuns.runs[0].state : '';
    const dotStateCls = latestRunState === 'success' ? 'ok' : (latestRunState === 'failed' ? 'err' : 'muted');

    // Render SVG connectors with cubic Bezier curves + arrowheads + labels
    let svgParts = [
      '<defs><marker id="af-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">',
      '<path d="M 0 1 L 10 5 L 0 9 z" fill="#60a5fa"/></marker></defs>',
    ];
    edges.forEach(e => {
      const a = pos[e.from];
      const b = pos[e.to];
      if (!a || !b) return;
      let d = '';
      let mx = 0;
      let my = 0;
      if (!isTD) {
        const x1 = a.x + a.w;
        const y1 = a.y + a.h / 2;
        const x2 = b.x - 4;
        const y2 = b.y + b.h / 2;
        const dx = Math.max(26, Math.abs(x2 - x1) * 0.48);
        d = 'M ' + x1 + ' ' + y1 + ' C ' + (x1 + dx) + ' ' + y1 + ', ' + (x2 - dx) + ' ' + y2 + ', ' + x2 + ' ' + y2;
        mx = (x1 + x2) / 2;
        my = (y1 + y2) / 2 - 6;
      } else {
        const x1 = a.x + a.w / 2;
        const y1 = a.y + a.h;
        const x2 = b.x + b.w / 2;
        const y2 = b.y - 4;
        const dy = Math.max(22, Math.abs(y2 - y1) * 0.48);
        d = 'M ' + x1 + ' ' + y1 + ' C ' + x1 + ' ' + (y1 + dy) + ', ' + x2 + ' ' + (y2 - dy) + ', ' + x2 + ' ' + y2;
        mx = (x1 + x2) / 2 + 8;
        my = (y1 + y2) / 2;
      }
      const isHighlight = state.selectedTaskId && (e.from === state.selectedTaskId || e.to === state.selectedTaskId);
      svgParts.push(
        '<path d="' + d + '" fill="none" stroke="' + (isHighlight ? '#93c5fd' : '#475569') + '" stroke-width="' + (isHighlight ? '2.4' : '1.8') + '" marker-end="url(#af-arrow)"/>'
      );
      if (e.label) {
        svgParts.push(
          '<text x="' + Math.round(mx) + '" y="' + Math.round(my) + '" text-anchor="middle" fill="#cbd5e1" font-size="10" font-family="monospace">' + esc(e.label) + '</text>'
        );
      }
    });
    svg.innerHTML = svgParts.join('');

    // Render interactive Task Cards
    cardsHost.innerHTML = nodes.map(n => {
      const p = pos[n.id];
      const km = KIND_META[n.kind] || KIND_META.python;
      const selCls = state.selectedTaskId === n.id ? ' selected' : '';
      return (
        '<div class="af-task-card' + selCls + '" data-tid="' + esc(n.id) + '" style="left:' + p.x + 'px;top:' + p.y + 'px;border-top:3px solid ' + km.color + '">' +
          '<div class="af-tc-head">' +
            '<span class="af-tc-badge" style="color:' + km.color + ';background:' + km.bg + '">' + km.badge + '</span>' +
            '<span class="af-dot ' + dotStateCls + '" title="Latest server run state"></span>' +
          '</div>' +
          '<div class="af-tc-title" title="' + esc(n.label) + '">' + esc(n.label) + '</div>' +
          '<div class="af-tc-id">' + esc(n.id) + '</div>' +
          '<div class="af-tc-meta">' + esc(cardMetaSummary(n)) + '</div>' +
        '</div>'
      );
    }).join('');

    cardsHost.querySelectorAll('.af-task-card').forEach(card => {
      card.addEventListener('click', () => {
        const tid = card.dataset.tid;
        state.selectedTaskId = (state.selectedTaskId === tid) ? null : tid;
        renderFlowCanvas();
        renderCardInspector();
      });
    });
  }

  function renderCardInspector() {
    const box = el('af-card-inspector');
    if (!box) return;
    if (!state.graph || !state.selectedTaskId) {
      box.classList.add('hidden');
      return;
    }
    const node = (state.graph.nodes || []).find(n => n.id === state.selectedTaskId);
    if (!node) {
      box.classList.add('hidden');
      return;
    }
    const others = (state.graph.nodes || []).filter(n => n.id !== node.id);
    const upstreamSet = new Set((state.graph.edges || []).filter(e => e.to === node.id).map(e => e.from));
    const kindOpts = Object.keys(KIND_META).map(k => (
      '<option value="' + k + '"' + (node.kind === k ? ' selected' : '') + '>' + KIND_META[k].badge + ' (' + k + ')</option>'
    )).join('');

    let extraField = '';
    const cfg = node.config || {};
    if (node.kind === 'build') {
      extraField = '<div class="af-field"><label>Card Output Formats (comma-separated, blank = inherit)</label><input id="af-ci-extra" class="af-input mono" value="' + esc((cfg.formats || []).join(', ')) + '" placeholder="pdf, pptx" /></div>';
    } else if (node.kind === 'sensor') {
      extraField = '<div class="af-field"><label>Watch File / Dir Path (relative to bundle)</label><input id="af-ci-extra" class="af-input mono" value="' + esc(cfg.path || 'data') + '" placeholder="data/actuals.csv" /></div>';
    } else if (node.kind === 'branch') {
      extraField = '<div class="af-field"><label>Gate Condition Label</label><input id="af-ci-extra" class="af-input mono" value="' + esc(cfg.condition || 'rows > 0') + '" /></div>';
    } else if (node.kind === 'bash') {
      extraField = '<div class="af-field"><label>Shell Command</label><input id="af-ci-extra" class="af-input mono" value="' + esc(cfg.command || '') + '" placeholder="python3 scripts/check.py" /></div>';
    } else if (node.kind === 'notify') {
      extraField = '<div class="af-field"><label>Notification Message</label><input id="af-ci-extra" class="af-input" value="' + esc(cfg.message || '') + '" placeholder="Report ready" /></div>';
    }

    box.innerHTML =
      '<div class="af-card-head">' +
        '<strong>Edit Task Card — <span class="mono">' + esc(node.id) + '</span></strong>' +
        '<div class="af-ed-btns">' +
          '<button type="button" class="btn sm primary" id="af-ci-save">Apply Card</button>' +
          ((state.graph.nodes || []).length > 1 ? '<button type="button" class="btn sm" id="af-ci-del">Delete</button>' : '') +
          '<button type="button" class="btn sm" id="af-ci-close">Close</button>' +
        '</div>' +
      '</div>' +
      '<div class="af-insp-grid">' +
        '<div class="af-field"><label>Task ID</label><input id="af-ci-id" class="af-input mono" value="' + esc(node.id) + '" /></div>' +
        '<div class="af-field"><label>Card Label</label><input id="af-ci-label" class="af-input" value="' + esc(node.label) + '" /></div>' +
        '<div class="af-field"><label>Task Kind</label><select id="af-ci-kind" class="af-input">' + kindOpts + '</select></div>' +
      '</div>' +
      extraField +
      '<div class="af-field"><label>Upstream Dependencies (runs after checked cards)</label>' +
        '<div class="af-dep-list">' +
          others.map(o => (
            '<label class="af-dep-chip ' + (upstreamSet.has(o.id) ? 'on' : '') + '">' +
              '<input type="checkbox" class="af-ci-up" value="' + esc(o.id) + '"' + (upstreamSet.has(o.id) ? ' checked' : '') + ' />' +
              esc(o.label) +
            '</label>'
          )).join('') +
        '</div>' +
      '</div>';
    box.classList.remove('hidden');

    el('af-ci-close').addEventListener('click', () => {
      state.selectedTaskId = null;
      renderFlowCanvas();
      box.classList.add('hidden');
    });
    if (el('af-ci-del')) {
      el('af-ci-del').addEventListener('click', () => {
        const rmId = node.id;
        state.graph.nodes = state.graph.nodes.filter(n => n.id !== rmId);
        state.graph.edges = state.graph.edges.filter(e => e.from !== rmId && e.to !== rmId);
        state.selectedTaskId = null;
        box.classList.add('hidden');
        AF.syncGraphToMermaidAndDag();
      });
    }
    el('af-ci-save').addEventListener('click', () => {
      const oldId = node.id;
      const newId = (el('af-ci-id').value || oldId).trim().toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '') || oldId;
      node.id = newId;
      node.label = (el('af-ci-label').value || newId).trim();
      node.kind = el('af-ci-kind').value || node.kind;
      node.config = node.config || {};
      const extraEl = el('af-ci-extra');
      if (extraEl) {
        const v = extraEl.value.trim();
        if (node.kind === 'build') node.config.formats = v ? v.split(',').map(x => x.trim().toLowerCase()).filter(Boolean) : [];
        else if (node.kind === 'sensor') node.config.path = v || 'data';
        else if (node.kind === 'branch') node.config.condition = v || 'ok';
        else if (node.kind === 'bash') node.config.command = v;
        else if (node.kind === 'notify') node.config.message = v;
      }
      if (newId !== oldId) {
        state.graph.edges.forEach(e => {
          if (e.from === oldId) e.from = newId;
          if (e.to === oldId) e.to = newId;
        });
      }
      // Rebuild incoming edges for this node from checked upstream chips
      const checkedUps = Array.from(box.querySelectorAll('.af-ci-up:checked')).map(c => c.value);
      state.graph.edges = state.graph.edges.filter(e => e.to !== newId);
      checkedUps.forEach(u => state.graph.edges.push({ from: u, to: newId, label: '' }));
      state.selectedTaskId = newId;
      AF.syncGraphToMermaidAndDag();
    });
  }

  AF.syncGraphToMermaidAndDag = async function () {
    const errEl = el('af-mermaid-err');
    if (errEl) errEl.classList.add('hidden');
    try {
      const exp = await api('/api/airflow/mermaid/export', {
        method: 'POST',
        body: JSON.stringify({ graph: state.graph }),
      });
      state.graph = exp.graph;
      if (el('af-mermaid-input')) el('af-mermaid-input').value = exp.mermaid;
      renderFlowCanvas();
      renderCardInspector();
      await AF.generateDag(true, false);
    } catch (e) {
      if (errEl) {
        errEl.textContent = e.message;
        errEl.classList.remove('hidden');
      }
      BP.toast('Flow error: ' + e.message, true);
    }
  };

  AF.applyMermaid = async function () {
    const errEl = el('af-mermaid-err');
    const txt = (el('af-mermaid-input') && el('af-mermaid-input').value) || '';
    if (errEl) errEl.classList.add('hidden');
    try {
      const parsed = await api('/api/airflow/mermaid/parse', {
        method: 'POST',
        body: JSON.stringify({ mermaid: txt, graph: state.graph }),
      });
      state.graph = parsed.graph;
      if (el('af-flow-dir')) el('af-flow-dir').value = state.graph.direction || 'LR';
      if (el('af-mermaid-input')) el('af-mermaid-input').value = parsed.mermaid;
      state.selectedTaskId = null;
      renderFlowCanvas();
      renderCardInspector();
      await AF.generateDag(true, false);
      BP.toast('Applied Mermaid → ' + parsed.stats.nodes + ' cards, ' + parsed.stats.edges + ' edges & recompiled DAG');
    } catch (e) {
      if (errEl) {
        errEl.textContent = e.message;
        errEl.classList.remove('hidden');
      }
      const statsEl = el('af-flow-stats');
      if (statsEl) { statsEl.className = 'af-pill err'; statsEl.textContent = 'Invalid Mermaid / Cycle'; }
      BP.toast('Mermaid parse error: ' + e.message, true);
    }
  };

  AF.loadFlowTemplate = async function (tplId) {
    const tpl = state.flowTemplates.find(t => t.id === tplId);
    if (!tpl || !tpl.graph) return;
    state.graph = JSON.parse(JSON.stringify(tpl.graph));
    state.selectedTaskId = null;
    if (el('af-flow-dir')) el('af-flow-dir').value = state.graph.direction || 'LR';
    await AF.syncGraphToMermaidAndDag();
    BP.toast('Loaded flow template: ' + tpl.label);
  };

  AF.addTaskCard = async function () {
    if (!state.graph) return;
    const n = (state.graph.nodes || []).length + 1;
    const tid = 'custom_task_' + n;
    const lastNode = state.graph.nodes[state.graph.nodes.length - 1];
    state.graph.nodes.push({ id: tid, label: 'Custom Task ' + n, kind: 'python', config: { code: "print('ok')" } });
    if (lastNode) state.graph.edges.push({ from: lastNode.id, to: tid, label: '' });
    state.selectedTaskId = tid;
    await AF.syncGraphToMermaidAndDag();
  };

  // -------------------------------------------------------------------------
  // Server Profiles, DAG Generation, Bundles & Live Server Runs
  // -------------------------------------------------------------------------

  function renderTopBar() {
    const sel = el('af-active-select');
    if (sel) {
      sel.innerHTML = state.profiles.map(p => (
        '<option value="' + esc(p.id) + '"' + (p.id === state.activeProfileId ? ' selected' : '') + '>' +
        esc(p.name) + ' (' + esc(providerLabel(p.provider)) + ')</option>'
      )).join('');
    }
    const badge = el('af-conn-badge');
    const ap = activeProfile();
    const cs = ap ? state.connStatus[ap.id] : null;
    if (badge) {
      if (!cs) { badge.className = 'af-pill muted'; badge.textContent = 'Not tested'; }
      else if (cs.ok) { badge.className = 'af-pill ok'; badge.textContent = cs.label; }
      else { badge.className = 'af-pill err'; badge.textContent = cs.label; }
    }
  }

  function renderProfileList() {
    const host = el('af-profile-list');
    if (!host) return;
    host.innerHTML = state.profiles.map(p => {
      const isAct = p.id === state.activeProfileId;
      const cs = state.connStatus[p.id];
      const dotCls = !cs ? 'muted' : (cs.ok ? 'ok' : 'err');
      const secNote = p.token_env ? ('env:' + p.token_env) : (p.password_env ? ('env:' + p.password_env) : (p.auth_type === 'none' ? 'no auth' : 'local secret'));
      return (
        '<div class="af-profile-card ' + (isAct ? 'active' : '') + '" data-pid="' + esc(p.id) + '">' +
          '<div class="af-pc-top">' +
            '<div class="af-pc-title">' +
              '<span class="af-dot ' + dotCls + '"></span>' +
              '<strong>' + esc(p.name) + '</strong>' +
              (isAct ? '<span class="af-pill ok">ACTIVE</span>' : '') +
            '</div>' +
            '<span class="af-pill muted">' + esc(providerLabel(p.provider)) + '</span>' +
          '</div>' +
          '<div class="af-pc-url mono">' + esc(p.base_url) + '</div>' +
          '<div class="af-pc-meta">' +
            '<span>API: ' + esc(p.api_version.toUpperCase()) + '</span>' +
            '<span>Deploy: ' + esc(deployLabel(p.deploy_mode)) + '</span>' +
            '<span>Auth: ' + esc(secNote) + '</span>' +
          '</div>' +
          (p.notes ? '<div class="af-pc-notes">' + esc(p.notes) + '</div>' : '') +
          '<div class="af-pc-actions">' +
            (isAct ? '' : '<button type="button" class="btn sm primary af-act-use" data-pid="' + esc(p.id) + '">Swap Active</button>') +
            '<button type="button" class="btn sm af-act-test" data-pid="' + esc(p.id) + '">Test</button>' +
            '<button type="button" class="btn sm af-act-edit" data-pid="' + esc(p.id) + '">Edit</button>' +
            (state.profiles.length > 1 ? '<button type="button" class="btn sm af-act-del" data-pid="' + esc(p.id) + '">Delete</button>' : '') +
          '</div>' +
        '</div>'
      );
    }).join('');

    host.querySelectorAll('.af-act-use').forEach(b => b.addEventListener('click', () => AF.swapServer(b.dataset.pid)));
    host.querySelectorAll('.af-act-test').forEach(b => b.addEventListener('click', () => AF.testServer(b.dataset.pid)));
    host.querySelectorAll('.af-act-edit').forEach(b => b.addEventListener('click', () => openProfileEditor(b.dataset.pid)));
    host.querySelectorAll('.af-act-del').forEach(b => b.addEventListener('click', () => AF.deleteServer(b.dataset.pid)));
  }

  function renderProjectSelect() {
    const sel = el('af-project-select');
    if (!sel) return;
    const activeName = (BP.state && BP.state.doc && BP.state.doc.name) || 'Active Canvas Blueprint';
    let html = '<option value="__active__">Active Blueprint — ' + esc(activeName) + '</option>';
    if (state.projects.length) {
      html += '<optgroup label="Workbench Projects">';
      state.projects.forEach(pr => {
        const slug = pr.project_id || pr.slug;
        const name = pr.name || slug;
        html += '<option value="' + esc(slug) + '"' + (state.selectedTarget === slug ? ' selected' : '') + '>' + esc(name) + ' (' + esc(slug) + ')</option>';
      });
      html += '</optgroup>';
    }
    sel.innerHTML = html;
    if (state.selectedTarget && Array.from(sel.options).some(o => o.value === state.selectedTarget)) {
      sel.value = state.selectedTarget;
    } else if (state.projects.length && (!BP.state.doc || !BP.state.doc.pages || !BP.state.doc.pages.length)) {
      state.selectedTarget = state.projects[0].project_id || state.projects[0].slug;
      sel.value = state.selectedTarget;
    } else {
      state.selectedTarget = '__active__';
      sel.value = '__active__';
    }
  }

  function openProfileEditor(profileId) {
    const box = el('af-profile-editor');
    const isNew = !profileId;
    const prof = isNew ? Object.assign({
      id: '', name: '', provider: 'local', base_url: 'http://127.0.0.1:8080',
      api_version: 'auto', auth_type: 'basic', username: 'airflow',
      password_env: 'AIRFLOW_LOCAL_PASSWORD', token_env: '',
      deploy_mode: 'bundle_zip', dags_dir: '', bundles_subdir: 'blueprint_bundles',
      execution_mode: 'python_bundle', python_bin: 'python3', verify_tls: true, notes: '',
    }, state.presets[0] || {}) : state.profiles.find(p => p.id === profileId);

    if (!prof) return;
    state.editingProfileId = isNew ? null : prof.id;
    el('af-ed-title').textContent = isNew ? 'Add Airflow Server Profile' : ('Edit Server — ' + prof.name);
    el('af-ed-preset').value = '__custom__';
    el('af-ed-name').value = isNew ? '' : (prof.name || '');
    el('af-ed-provider').value = prof.provider || 'local';
    el('af-ed-url').value = prof.base_url || '';
    el('af-ed-apiver').value = prof.api_version || 'auto';
    el('af-ed-auth').value = prof.auth_type || 'none';
    el('af-ed-user').value = prof.username || '';
    el('af-ed-pwdenv').value = prof.password_env || '';
    el('af-ed-tokenv').value = prof.token_env || '';
    el('af-ed-secret').value = '';
    el('af-ed-deploy').value = prof.deploy_mode || 'bundle_zip';
    el('af-ed-exec').value = prof.execution_mode || 'python_bundle';
    el('af-ed-dagsdir').value = prof.dags_dir || '';
    el('af-ed-pybin').value = prof.python_bin || 'python3';
    el('af-ed-subdir').value = prof.bundles_subdir || 'blueprint_bundles';
    el('af-ed-notes').value = prof.notes || '';
    el('af-ed-tls').checked = prof.verify_tls !== false;
    box.classList.remove('hidden');
  }

  function readProfileEditor() {
    const auth = el('af-ed-auth').value || 'none';
    const sec = el('af-ed-secret').value || '';
    const out = {
      id: state.editingProfileId || undefined,
      name: (el('af-ed-name').value || '').trim() || 'Airflow Server',
      provider: el('af-ed-provider').value || 'custom',
      base_url: (el('af-ed-url').value || '').trim(),
      api_version: el('af-ed-apiver').value || 'auto',
      auth_type: auth,
      username: (el('af-ed-user').value || '').trim(),
      password_env: (el('af-ed-pwdenv').value || '').trim(),
      token_env: (el('af-ed-tokenv').value || '').trim(),
      deploy_mode: el('af-ed-deploy').value || 'bundle_zip',
      execution_mode: el('af-ed-exec').value || 'python_bundle',
      dags_dir: (el('af-ed-dagsdir').value || '').trim(),
      python_bin: (el('af-ed-pybin').value || 'python3').trim(),
      bundles_subdir: (el('af-ed-subdir').value || 'blueprint_bundles').trim(),
      notes: (el('af-ed-notes').value || '').trim(),
      verify_tls: !!el('af-ed-tls').checked,
    };
    if (sec) {
      if (auth === 'basic') out.password = sec;
      else out.token = sec;
    }
    return out;
  }

  function renderSwapGuide(gen) {
    const ap = activeProfile();
    const dagId = (gen && gen.dag_id) || (el('af-dag-id').value || 'bp_report');
    const subdir = (ap && ap.bundles_subdir) || 'blueprint_bundles';
    const guide = [
      '# 1. Zero-Edit Server Portability',
      '#    Every generated DAG (' + dagId + '.py) has ZERO hardcoded host paths or secrets.',
      '#    Bundle root auto-resolves: BLUEPRINT_STUDIO_BUNDLES_DIR -> Airflow Variable -> ./' + subdir + '/<project>',
      '',
      '# 2. Local Docker / Astronomer / Self-Hosted Linux',
      'cp -r dags/' + dagId + '.py dags/' + subdir + '/ /path/to/airflow/dags/',
      'airflow variables import airflow_variables.json',
      '',
      '# 3. AWS MWAA (S3 sync)',
      'aws s3 sync dags/ s3://<your-mwaa-bucket>/dags/',
      'aws s3 cp requirements-airflow.txt s3://<your-mwaa-bucket>/requirements.txt',
      '',
      '# 4. Google Cloud Composer',
      'gcloud storage cp --recursive dags/* gs://<your-composer-bucket>/dags/',
      '',
      '# 5. Dry-Run Locally in Pure Python (No Airflow Installed)',
      'python3 dags/' + dagId + '.py --local --param report_period=2026-12',
    ].join('\n');
    el('af-swap-guide').textContent = guide;
  }

  function renderRunsPanel(res) {
    const meta = el('af-dag-live-meta');
    const list = el('af-runs-list');
    const btnPause = el('af-btn-pause-toggle');
    if (!res) return;
    if (!res.ok) {
      meta.innerHTML = '<span class="af-pill err">Unreachable</span> <span>' + esc(res.error || 'Could not reach Airflow server') + '</span>';
      list.innerHTML = '<div class="af-muted">Tip: Start your Airflow server or swap to another server profile on the left. You can still download the Portable ZIP offline.</div>';
      btnPause.disabled = true;
      return;
    }
    if (!res.exists) {
      meta.innerHTML = '<span class="af-pill muted">Not Deployed</span> <span>' + esc(res.message || 'DAG not yet on server') + '</span>';
      list.innerHTML = '<div class="af-muted">Click <strong>Deploy to Server</strong> or upload the Portable ZIP to your Airflow <code>dags/</code> folder.</div>';
      btnPause.disabled = true;
      return;
    }
    btnPause.disabled = false;
    btnPause.textContent = res.is_paused ? 'Unpause Schedule' : 'Pause Schedule';
    btnPause.dataset.paused = res.is_paused ? '1' : '0';
    meta.innerHTML =
      '<span class="af-pill ' + (res.is_paused ? 'muted' : 'ok') + '">' + (res.is_paused ? 'PAUSED' : 'ACTIVE') + '</span> ' +
      '<strong>' + esc(res.dag_id) + '</strong> on <strong>' + esc(res.profile_name) + '</strong> ' +
      '<span class="af-muted">· API ' + esc(res.api_version) + '</span>' +
      (res.ui_url ? ' · <a href="' + esc(res.ui_url) + '" target="_blank" rel="noopener">Open in Airflow UI ↗</a>' : '');
    const runs = res.runs || [];
    if (!runs.length) {
      list.innerHTML = '<div class="af-muted">No DAG runs recorded yet. Click <strong>Trigger Run</strong> to kick off the first run.</div>';
      return;
    }
    list.innerHTML =
      '<table class="af-runs-table">' +
        '<thead><tr><th>Run ID</th><th>State</th><th>Logical Date</th><th>Started</th><th>Params (conf)</th></tr></thead>' +
        '<tbody>' +
          runs.map(r => (
            '<tr>' +
              '<td class="mono">' + esc(r.dag_run_id || '') + '</td>' +
              '<td><span class="af-pill ' + (r.state === 'success' ? 'ok' : (r.state === 'failed' ? 'err' : 'muted')) + '">' + esc(r.state || 'unknown') + '</span></td>' +
              '<td class="mono">' + esc(r.logical_date || '') + '</td>' +
              '<td class="mono">' + esc(r.start_date || '') + '</td>' +
              '<td class="mono">' + esc(JSON.stringify((r.conf && r.conf.params) || r.conf || {})) + '</td>' +
            '</tr>'
          )).join('') +
        '</tbody></table>';
  }

  function switchSubtab(tab) {
    state.activeTab = tab;
    document.querySelectorAll('#ws-airflow .af-subtab').forEach(b => b.classList.toggle('active', b.dataset.aftab === tab));
    ['flow', 'dag', 'vars', 'runs'].forEach(k => {
      const p = el('af-pane-' + k);
      if (p) p.classList.toggle('hidden', k !== tab);
    });
    if (tab === 'flow') renderFlowCanvas();
  }

  function buildTargetPayload(saveConfig) {
    const payload = {
      profileId: state.activeProfileId || undefined,
      config: collectConfigFromForm(),
      saveConfig: !!saveConfig,
    };
    const slug = getSelectedProjectId();
    if (slug) payload.projectId = slug;
    else payload.blueprint = BP.state.doc;
    return payload;
  }

  AF.loadAll = async function () {
    try {
      const [profRes, projRes] = await Promise.all([
        api('/api/airflow/profiles'),
        api('/api/workbench/projects').catch(() => ({ projects: [] })),
      ]);
      state.profiles = profRes.profiles || [];
      state.activeProfileId = profRes.active_profile_id || (state.profiles[0] && state.profiles[0].id) || '';
      state.presets = profRes.presets || [];
      state.schedulePresets = profRes.schedule_presets || [];
      state.flowTemplates = profRes.flow_templates || [];
      state.taskKinds = profRes.task_kinds || [];
      state.projects = projRes.projects || [];

      const pSel = el('af-ed-preset');
      if (pSel) {
        pSel.innerHTML = '<option value="__custom__">— Load a provider template —</option>' +
          state.presets.map((pr, i) => '<option value="' + i + '">' + esc(pr.label) + '</option>').join('');
      }
      const sSel = el('af-sched-preset');
      if (sSel) {
        sSel.innerHTML = state.schedulePresets.map(sp => '<option value="' + esc(sp.value) + '">' + esc(sp.label) + '</option>').join('') +
          '<option value="__custom__">Custom Cron Expression</option>';
      }
      const fSel = el('af-flow-template');
      if (fSel) {
        fSel.innerHTML = '<option value="__current__">— Load a process flow template —</option>' +
          state.flowTemplates.map(ft => '<option value="' + esc(ft.id) + '">' + esc(ft.label) + '</option>').join('');
      }

      if (BP.workbench && BP.workbench.state && BP.workbench.state.projectId) {
        state.selectedTarget = BP.workbench.state.projectId;
      } else if (state.projects.length && state.selectedTarget === '__active__') {
        state.selectedTarget = state.projects[0].project_id || state.projects[0].slug;
      }

      renderTopBar();
      renderProfileList();
      renderProjectSelect();
      await AF.generateDag(false, true);
    } catch (e) {
      BP.toast('Airflow load failed: ' + e.message, true);
    }
  };

  AF.swapServer = async function (profileId) {
    try {
      const res = await api('/api/airflow/profiles', {
        method: 'POST',
        body: JSON.stringify({ action: 'set_active', profileId }),
      });
      state.profiles = res.profiles || state.profiles;
      state.activeProfileId = res.active_profile_id || profileId;
      renderTopBar();
      renderProfileList();
      await AF.generateDag(false, false);
      const ap = activeProfile();
      BP.toast('Swapped active Airflow server → ' + (ap ? ap.name : profileId));
    } catch (e) {
      BP.toast('Swap failed: ' + e.message, true);
    }
  };

  AF.testServer = async function (profileId, overrideProfile) {
    const pid = profileId || state.activeProfileId;
    try {
      const res = await api('/api/airflow/test', {
        method: 'POST',
        body: JSON.stringify(overrideProfile ? { profile: overrideProfile } : { profileId: pid }),
      });
      if (pid) {
        state.connStatus[pid] = res.ok
          ? { ok: true, label: 'Online · Airflow ' + res.airflow_version + ' (' + res.api_version + ', ' + res.latency_ms + 'ms)' }
          : { ok: false, label: 'Offline / Unreachable' };
      }
      renderTopBar();
      renderProfileList();
      if (res.ok) BP.toast('Connected to ' + res.profile_name + ' (Airflow ' + res.airflow_version + ', ' + res.latency_ms + 'ms)');
      else BP.toast((res.profile_name || 'Airflow') + ': ' + res.error, true);
    } catch (e) {
      BP.toast('Connection test failed: ' + e.message, true);
    }
  };

  AF.saveProfile = async function () {
    const profile = readProfileEditor();
    try {
      const res = await api('/api/airflow/profiles', {
        method: 'POST',
        body: JSON.stringify({ action: 'upsert', profile, setActive: !state.editingProfileId }),
      });
      state.profiles = res.profiles || [];
      state.activeProfileId = res.active_profile_id || state.activeProfileId;
      el('af-profile-editor').classList.add('hidden');
      renderTopBar();
      renderProfileList();
      await AF.generateDag(false, false);
      BP.toast('Saved Airflow server profile: ' + profile.name);
    } catch (e) {
      BP.toast('Save profile failed: ' + e.message, true);
    }
  };

  AF.deleteServer = async function (profileId) {
    if (!confirm('Remove this Airflow server profile?')) return;
    try {
      const res = await api('/api/airflow/profiles', {
        method: 'POST',
        body: JSON.stringify({ action: 'delete', profileId }),
      });
      state.profiles = res.profiles || [];
      state.activeProfileId = res.active_profile_id || '';
      renderTopBar();
      renderProfileList();
      BP.toast('Deleted Airflow profile');
    } catch (e) {
      BP.toast('Delete failed: ' + e.message, true);
    }
  };

  AF.generateDag = async function (saveConfig, initForm) {
    try {
      const body = initForm
        ? { profileId: state.activeProfileId || undefined, projectId: getSelectedProjectId() || undefined, blueprint: getSelectedProjectId() ? undefined : BP.state.doc }
        : buildTargetPayload(saveConfig);
      const res = await api('/api/airflow/generate', { method: 'POST', body: JSON.stringify(body) });
      state.lastGen = res;
      if (initForm || saveConfig) applyConfigToForm(res.config);
      if (res.graph) {
        state.graph = res.graph;
        if (el('af-mermaid-input') && res.mermaid) el('af-mermaid-input').value = res.mermaid;
        renderFlowCanvas();
      }
      if (!getSelectedProjectId() && saveConfig && BP.state.doc) {
        BP.state.doc.airflow = res.config;
      }
      el('af-dag-code').textContent = res.code || '';
      el('af-vars-json').textContent = JSON.stringify(res.variables || {}, null, 2);
      renderSwapGuide(res);
      const astBadge = el('af-ast-badge');
      if (astBadge) astBadge.classList.toggle('hidden', !res.ast_valid);
      if (saveConfig) BP.toast('Saved config & generated ' + res.filename + ' (AST valid)');
    } catch (e) {
      BP.toast('DAG generation failed: ' + e.message, true);
    }
  };

  AF.buildBundle = async function (autoDownload) {
    try {
      const res = await api('/api/airflow/bundle', { method: 'POST', body: JSON.stringify(buildTargetPayload(true)) });
      state.lastBundle = res;
      const tokQ = (BP.engine && BP.engine.token) ? ('?token=' + encodeURIComponent(BP.engine.token)) : '';
      const zipUrl = res.download_url + tokQ;
      const dagUrl = res.dag_download_url + tokQ;
      const dlZip = el('af-btn-dl-zip');
      const dlDag = el('af-btn-dl-dag');
      dlZip.href = zipUrl; dlZip.download = res.zip_name; dlZip.classList.remove('hidden');
      dlDag.href = dagUrl; dlDag.download = res.dag_id + '.py'; dlDag.classList.remove('hidden');

      const ban = el('af-bundle-banner');
      ban.innerHTML = '<strong>Portable Bundle Built:</strong> <code>' + esc(res.zip_name) + '</code> (' +
        Math.round(res.size_bytes / 1024) + ' KB · ' + res.files.length + ' files · SHA-256 <code>' +
        esc(res.sha256.slice(0, 12)) + '</code>) — zero hardcoded paths or secrets.';
      ban.classList.remove('hidden');
      BP.toast('Built portable bundle ' + res.zip_name + ' (' + res.files.length + ' files)');
      if (autoDownload) {
        const a = document.createElement('a');
        a.href = zipUrl; a.download = res.zip_name;
        document.body.appendChild(a); a.click(); a.remove();
      }
      return res;
    } catch (e) {
      BP.toast('Bundle build failed: ' + e.message, true);
      return null;
    }
  };

  AF.deployActive = async function () {
    try {
      const res = await api('/api/airflow/deploy', { method: 'POST', body: JSON.stringify(buildTargetPayload(true)) });
      state.lastBundle = res;
      const tokQ = (BP.engine && BP.engine.token) ? ('?token=' + encodeURIComponent(BP.engine.token)) : '';
      const dlZip = el('af-btn-dl-zip');
      dlZip.href = res.download_url + tokQ; dlZip.download = res.zip_name; dlZip.classList.remove('hidden');
      const ban = el('af-bundle-banner');
      ban.innerHTML = '<strong>' + (res.deployed ? 'Deployed to Server:' : 'Bundle Ready:') + '</strong> ' + esc(res.message);
      ban.classList.remove('hidden');
      BP.toast(res.message);
    } catch (e) {
      BP.toast('Deploy failed: ' + e.message, true);
    }
  };

  AF.refreshRuns = async function () {
    const dagId = (el('af-dag-id').value || (state.lastGen && state.lastGen.dag_id) || '').trim();
    if (!dagId) return;
    try {
      const res = await api('/api/airflow/runs', {
        method: 'POST',
        body: JSON.stringify({ dagId, profileId: state.activeProfileId || undefined }),
      });
      state.lastRuns = res;
      renderRunsPanel(res);
      renderFlowCanvas();
    } catch (e) {
      renderRunsPanel({ ok: false, error: e.message });
    }
  };

  AF.triggerRun = async function () {
    const cfg = collectConfigFromForm();
    if (!cfg.dag_id) return;
    try {
      const res = await api('/api/airflow/trigger', {
        method: 'POST',
        body: JSON.stringify({
          dagId: cfg.dag_id,
          profileId: state.activeProfileId || undefined,
          params: cfg.param_mappings,
          formats: cfg.formats,
        }),
      });
      if (res.ok) {
        BP.toast('Triggered ' + cfg.dag_id + ' → ' + (res.dag_run_id || 'queued'));
        switchSubtab('runs');
        await AF.refreshRuns();
      } else {
        BP.toast('Trigger failed: ' + (res.error || 'server error'), true);
      }
    } catch (e) {
      BP.toast('Trigger failed: ' + e.message, true);
    }
  };

  AF.togglePause = async function () {
    const btn = el('af-btn-pause-toggle');
    const dagId = (el('af-dag-id').value || '').trim();
    if (!dagId) return;
    const currentlyPaused = btn.dataset.paused === '1';
    try {
      const res = await api('/api/airflow/toggle', {
        method: 'POST',
        body: JSON.stringify({ dagId, profileId: state.activeProfileId || undefined, isPaused: !currentlyPaused }),
      });
      if (res.ok) {
        BP.toast(dagId + ' is now ' + (res.is_paused ? 'PAUSED' : 'ACTIVE'));
        await AF.refreshRuns();
      } else {
        BP.toast('Toggle failed: ' + (res.error || 'error'), true);
      }
    } catch (e) {
      BP.toast('Toggle failed: ' + e.message, true);
    }
  };

  AF.exportProfiles = async function () {
    try {
      const data = await api('/api/airflow/profiles/export');
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = 'airflow_profiles_portable.json';
      document.body.appendChild(a); a.click(); a.remove();
      URL.revokeObjectURL(url);
      BP.toast('Exported secret-free portable Airflow server profiles');
    } catch (e) {
      BP.toast('Export failed: ' + e.message, true);
    }
  };

  AF.importProfilesFile = async function (file) {
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      const res = await api('/api/airflow/profiles', {
        method: 'POST',
        body: JSON.stringify({ action: 'import', payload: parsed, replace: false }),
      });
      state.profiles = res.profiles || [];
      state.activeProfileId = res.active_profile_id || '';
      renderTopBar();
      renderProfileList();
      BP.toast('Imported ' + res.imported + ' portable Airflow server profile(s)');
    } catch (e) {
      BP.toast('Import failed: ' + e.message, true);
    }
  };

  function bindEvents() {
    el('af-active-select').addEventListener('change', e => AF.swapServer(e.target.value));
    el('af-btn-test').addEventListener('click', () => AF.testServer());
    el('af-btn-generate').addEventListener('click', () => AF.generateDag(true, false));
    el('af-btn-save-cfg').addEventListener('click', () => AF.generateDag(true, false));
    el('af-btn-bundle').addEventListener('click', () => AF.buildBundle(true));
    el('af-btn-deploy').addEventListener('click', () => AF.deployActive());
    el('af-btn-trigger').addEventListener('click', () => AF.triggerRun());

    el('af-btn-new-profile').addEventListener('click', () => openProfileEditor(null));
    el('af-ed-cancel').addEventListener('click', () => el('af-profile-editor').classList.add('hidden'));
    el('af-ed-save').addEventListener('click', () => AF.saveProfile());
    el('af-ed-test').addEventListener('click', () => AF.testServer(null, readProfileEditor()));
    el('af-ed-preset').addEventListener('change', e => {
      const idx = parseInt(e.target.value, 10);
      if (isNaN(idx) || !state.presets[idx]) return;
      const p = state.presets[idx];
      if (!el('af-ed-name').value) el('af-ed-name').value = p.label;
      el('af-ed-provider').value = p.provider;
      el('af-ed-url').value = p.base_url;
      el('af-ed-apiver').value = p.api_version;
      el('af-ed-auth').value = p.auth_type;
      el('af-ed-user').value = p.username || '';
      el('af-ed-pwdenv').value = p.password_env || '';
      el('af-ed-tokenv').value = p.token_env || '';
      el('af-ed-deploy').value = p.deploy_mode;
      el('af-ed-exec').value = p.execution_mode;
      el('af-ed-dagsdir').value = p.dags_dir || '';
      el('af-ed-pybin').value = p.python_bin || 'python3';
      el('af-ed-subdir').value = p.bundles_subdir || 'blueprint_bundles';
      el('af-ed-notes').value = p.notes || '';
    });

    el('af-btn-export-profiles').addEventListener('click', () => AF.exportProfiles());
    el('af-btn-import-profiles').addEventListener('click', () => el('af-import-file').click());
    el('af-import-file').addEventListener('change', e => {
      if (e.target.files && e.target.files[0]) AF.importProfilesFile(e.target.files[0]);
      e.target.value = '';
    });

    el('af-project-select').addEventListener('change', e => {
      state.selectedTarget = e.target.value;
      AF.generateDag(false, true);
    });
    el('af-sched-preset').addEventListener('change', e => {
      if (e.target.value !== '__custom__') el('af-schedule').value = e.target.value;
    });
    el('af-btn-add-param').addEventListener('click', () => {
      state.paramRows.push({ key: '', value: '' });
      renderParamRows();
    });

    // Process Flow & Two-Way Mermaid events
    el('af-flow-template').addEventListener('change', e => {
      if (e.target.value && e.target.value !== '__current__') {
        AF.loadFlowTemplate(e.target.value);
        e.target.value = '__current__';
      }
    });
    el('af-flow-dir').addEventListener('change', e => {
      if (!state.graph) return;
      state.graph.direction = e.target.value || 'LR';
      AF.syncGraphToMermaidAndDag();
    });
    el('af-btn-add-task').addEventListener('click', () => AF.addTaskCard());
    el('af-btn-apply-mermaid').addEventListener('click', () => AF.applyMermaid());
    el('af-btn-format-mermaid').addEventListener('click', () => AF.syncGraphToMermaidAndDag());
    el('af-btn-copy-mermaid').addEventListener('click', () => {
      navigator.clipboard.writeText((el('af-mermaid-input') && el('af-mermaid-input').value) || '')
        .then(() => BP.toast('Copied Mermaid flowchart'));
    });
    el('af-mermaid-input').addEventListener('keydown', e => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        AF.applyMermaid();
      }
    });

    document.querySelectorAll('#ws-airflow .af-subtab').forEach(btn => {
      btn.addEventListener('click', () => {
        switchSubtab(btn.dataset.aftab);
        if (btn.dataset.aftab === 'runs') AF.refreshRuns();
      });
    });

    el('af-btn-copy-code').addEventListener('click', () => {
      const txt = state.activeTab === 'flow'
        ? ((el('af-mermaid-input') && el('af-mermaid-input').value) || '')
        : (state.activeTab === 'vars' ? el('af-vars-json').textContent : el('af-dag-code').textContent);
      navigator.clipboard.writeText(txt || '').then(() => BP.toast('Copied to clipboard'));
    });
    el('af-btn-refresh-runs').addEventListener('click', () => AF.refreshRuns());
    el('af-btn-pause-toggle').addEventListener('click', () => AF.togglePause());
  }

  AF.open = function () {
    if (!state.initialized) {
      bindEvents();
      state.initialized = true;
    }
    AF.loadAll();
  };
})();
