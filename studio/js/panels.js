/* Blueprint Studio — Left (Pages, Layers, Assets) & Right (Design, Data, Export) Panels */
(function () {
  'use strict';
  const BP = window.BP;
  const U = BP.util;
  const T = BP.tokens;
  const P = (BP.panels = {});

  const NODE_ICON = { frame: 'frame', group: 'group', rect: 'square', ellipse: 'circle', line: 'line', text: 'type', image: 'image', icon: 'star', kpi: 'kpi', chart: 'chart', table: 'table', note: 'note' };

  // ---------------------------------------------------------------- color picker popover
  let activePop = null;
  function closePop() { if (activePop) { activePop.remove(); activePop = null; } }
  P.openColorPicker = function (anchor, value, onChange) {
    closePop();
    const theme = T.theme();
    const pop = document.createElement('div');
    pop.id = 'color-pop';
    const resolved = value === 'transparent' ? '#FFFFFF' : T.color(value, theme);
    const hex = U.isHex(resolved) ? resolved : '#1F3A93';
    const toks = BP.COLOR_KEYS.map(k => {
      const c = theme.colors[k] || '#000000';
      const sel = value === 'token:' + k;
      return `<div class="tok${sel ? ' sel' : ''}" data-tok="token:${k}" title="${k} (${c})" style="background:${c}"></div>`;
    }).join('');
    pop.innerHTML = `
      <div class="pop-title"><span>Color &amp; Theme Tokens</span><button class="btn sm ghost" data-clear>None</button></div>
      <div class="lbl" style="margin-bottom:5px">Theme tokens</div>
      <div class="tok-grid">${toks}</div>
      <div class="lbl" style="margin-bottom:4px">Custom color</div>
      <div class="row">
        <input class="native" type="color" value="${hex}" style="width:44px;height:28px;border-radius:4px" />
        <input class="inp mono" value="${U.esc(value || 'transparent')}" />
      </div>`;
    document.body.appendChild(pop);
    activePop = pop;
    const r = anchor.getBoundingClientRect();
    pop.style.left = Math.max(8, Math.min(r.left - 20, innerWidth - 260)) + 'px';
    pop.style.top = Math.min(r.bottom + 6, innerHeight - 280) + 'px';
    pop.addEventListener('mousedown', e => e.stopPropagation());
    pop.querySelectorAll('[data-tok]').forEach(el => el.onclick = () => { onChange(el.dataset.tok, true); closePop(); });
    pop.querySelector('[data-clear]').onclick = () => { onChange('transparent', true); closePop(); };
    const nat = pop.querySelector('input[type=color]');
    const txt = pop.querySelector('input.mono');
    nat.oninput = () => { txt.value = nat.value.toUpperCase(); onChange(nat.value.toUpperCase(), false); };
    nat.onchange = () => onChange(nat.value.toUpperCase(), true);
    txt.onchange = () => { onChange(txt.value.trim() || 'transparent', true); };
    setTimeout(() => document.addEventListener('mousedown', closePop, { once: true }), 0);
  };

  function colorFieldHtml(id, value, label) {
    const isTok = typeof value === 'string' && value.startsWith('token:');
    const resolved = T.color(value);
    const chip = isTok ? `<span class="token-chip">${U.esc(value.slice(6))}</span>` : `<span class="txt">${U.esc(value || 'transparent')}</span>`;
    return `<div class="field">${label ? `<label>${U.esc(label)}</label>` : ''}<div class="color-field" data-cf="${id}"><span class="swatch"><i style="background:${resolved}"></i></span>${chip}</div></div>`;
  }

  // ---------------------------------------------------------------- scrubbable numeric input
  function bindScrubs(root, onCommit) {
    root.querySelectorAll('.num > span').forEach(lbl => {
      lbl.addEventListener('pointerdown', e => {
        const inp = lbl.nextElementSibling;
        if (!inp) return;
        const startX = e.clientX, startV = Number(inp.value) || 0;
        const step = Number(inp.step) || 1;
        const move = (ev) => {
          const v = Math.round((startV + (ev.clientX - startX) * step) * 100) / 100;
          inp.value = v;
          inp.dispatchEvent(new Event('input', { bubbles: true }));
        };
        const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); if (onCommit) onCommit(); };
        window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
      });
    });
  }

  // ---------------------------------------------------------------- left panel: pages, layers, assets
  P.selectPage = function (id) {
    const S = BP.state;
    if (!id || S.ui.pageId === id || !S.doc.pages.some(pg => pg.id === id)) return false;
    S.ui.pageId = id;
    S.ui.selection = [];
    S.ui.enteredGroup = null;
    BP.reindex();
    P.renderPages();
    P.renderLayers();
    BP.canvas.fit();
    P.renderInspector();
    BP.save();
    return true;
  };

  P.renderPages = function () {
    const box = document.getElementById('pages-list');
    if (!box) return;
    const S = BP.state;
    box.innerHTML = S.doc.pages.map(pg => `
      <div class="page-row${pg.id === S.ui.pageId ? ' active' : ''}" data-pg="${U.esc(pg.id)}">
        <span class="check-ic">${BP.icon('check', true)}</span>
        <span class="grow" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${U.esc(pg.name)}</span>
      </div>`).join('');
    box.querySelectorAll('[data-pg]').forEach(row => {
      const id = row.dataset.pg;
      row.onclick = () => BP.app.openPage(id);
      row.ondblclick = () => {
        const pg = S.doc.pages.find(p => p.id === id);
        if (!pg) return;
        const name = prompt('Page name', pg.name);
        if (name && name.trim()) { pg.name = name.trim(); BP.commit('Rename page'); P.renderPages(); }
      };
      row.oncontextmenu = (e) => {
        e.preventDefault();
        BP.menu(e.clientX, e.clientY, [
          { label: 'Rename', action: () => row.ondblclick() },
          { label: 'Duplicate page', action: () => {
            const src = S.doc.pages.find(p => p.id === id);
            const copy = U.clone(src); copy.id = U.uid('pg'); copy.name += ' Copy';
            const reId = (n) => { n.id = U.uid(n.type === 'frame' ? 'f' : 'n'); if (n.children) n.children.forEach(reId); };
            copy.nodes.forEach(reId);
            S.doc.pages.push(copy);
            BP.app.openPage(copy.id);
            BP.commit('Duplicate page');
          }},
          { label: 'Delete page', disabled: S.doc.pages.length <= 1, action: () => {
            S.doc.pages = S.doc.pages.filter(p => p.id !== id);
            if (S.ui.pageId === id) {
              BP.app.switchWorkspace('design', { pageId: S.doc.pages[0].id, replace: true });
            }
            BP.reindex(); BP.commit('Delete page'); P.renderPages(); P.renderLayers(); BP.canvas.fit();
          }}
        ]);
      };
    });
  };

  let dragLayerId = null;
  P.renderLayers = function () {
    const box = document.getElementById('layers');
    if (!box) return;
    const S = BP.state;
    const pg = BP.page();
    let count = 0;
    const rows = [];
    const walk = (list, depth) => {
      // Visual top-to-bottom (reversed z-order)
      for (let i = list.length - 1; i >= 0; i--) {
        const n = list[i]; count++;
        const hasKids = !!(n.children && n.children.length);
        const open = S.ui.expanded[n.id] !== false;
        const sel = S.ui.selection.includes(n.id);
        const intentState = BP.intent ? BP.intent.classify(n) : '';
        const aiChip = n.aiText && n.aiText.enabled ? 'AI' : (intentState === 'ai' ? 'AI' : intentState === 'build' ? 'BUILD' : intentState === 'applied' ? '✓' : '');
        rows.push(`
          <div class="layer${sel ? ' sel' : ''}${n.type === 'frame' ? ' frame-row' : ''}${n.visible === false ? ' hidden-node' : ''}"
               draggable="true" data-lid="${U.esc(n.id)}" style="padding-left:${6 + depth * 14}px">
            <span class="twisty" data-tw="${U.esc(n.id)}">${hasKids ? BP.icon(open ? 'chevron-down' : 'chevron-right', true) : ''}</span>
            <span class="lic">${BP.icon(NODE_ICON[n.type] || 'square', true)}</span>
            <span class="lname">${U.esc(n.name || n.type)}${aiChip ? `<span class="ai-chip">${aiChip}</span>` : ''}</span>
            <span class="lact${n.locked || n.visible === false ? ' on' : ''}">
              <button data-lrename="${U.esc(n.id)}" title="Rename layer">${BP.icon('pencil', true)}</button>
              <button data-lock="${U.esc(n.id)}" title="Lock">${BP.icon(n.locked ? 'lock' : 'unlock', true)}</button>
              <button data-vis="${U.esc(n.id)}" title="Visibility">${BP.icon(n.visible === false ? 'eye-off' : 'eye', true)}</button>
            </span>
          </div>`);
        if (hasKids && open) walk(n.children, depth + 1);
      }
    };
    walk(pg.nodes, 0);
    box.innerHTML = rows.join('') || '<div class="empty">Empty page. Press F to add a frame.</div>';
    const lc = document.getElementById('layer-count');
    if (lc) lc.textContent = count;

    box.querySelectorAll('[data-lid]').forEach(row => {
      const id = row.dataset.lid;
      row.onclick = (e) => {
        if (e.target.closest('button') || e.target.closest('[data-tw]')) return;
        if (e.shiftKey) {
          const s = S.ui.selection.slice(); const i = s.indexOf(id);
          if (i >= 0) s.splice(i, 1); else s.push(id);
          BP.canvas.select(s);
        } else BP.canvas.select([id]);
      };
      const rename = () => beginLayerRename(row, id);
      const renameBtn = row.querySelector('[data-lrename]');
      if (renameBtn) renameBtn.onclick = (e) => { e.stopPropagation(); rename(); };
      row.ondblclick = (e) => {
        if (e.target.closest('button')) return;
        rename();
      };
      // Drag-and-drop reorder / reparent
      row.ondragstart = (e) => { dragLayerId = id; e.dataTransfer.effectAllowed = 'move'; };
      row.ondragover = (e) => {
        if (!dragLayerId || dragLayerId === id) return;
        e.preventDefault();
        const r = row.getBoundingClientRect();
        const rel = (e.clientY - r.top) / r.height;
        const target = BP.node(id);
        row.classList.remove('drop-before', 'drop-after', 'drop-inside');
        if ((target.type === 'frame' || target.type === 'group') && rel > 0.25 && rel < 0.75) row.classList.add('drop-inside');
        else if (rel < 0.5) row.classList.add('drop-before');
        else row.classList.add('drop-after');
      };
      row.ondragleave = () => row.classList.remove('drop-before', 'drop-after', 'drop-inside');
      row.ondrop = (e) => {
        e.preventDefault();
        const mode = row.classList.contains('drop-inside') ? 'inside' : row.classList.contains('drop-before') ? 'before' : 'after';
        row.classList.remove('drop-before', 'drop-after', 'drop-inside');
        if (!dragLayerId || dragLayerId === id) return;
        const src = BP.find(dragLayerId), dst = BP.find(id);
        dragLayerId = null;
        if (!src || !dst) return;
        // prevent dropping an ancestor into its descendant
        let p = dst.parent; while (p) { if (p.id === src.node.id) return; p = BP.find(p.id) && BP.find(p.id).parent; }
        if (src.node.type === 'frame' && (mode === 'inside' || dst.parent)) return;
        src.list.splice(src.list.indexOf(src.node), 1);
        if (mode === 'inside') { dst.node.children.push(src.node); }
        else {
          const idx = dst.list.indexOf(dst.node);
          // Layers panel is reversed z-order: visual "before" = higher index in array
          dst.list.splice(mode === 'before' ? idx + 1 : idx, 0, src.node);
        }
        BP.reindex(); BP.render.world(); BP.commit('Reorder layers'); P.renderLayers();
      };
    });

    box.querySelectorAll('[data-tw]').forEach(el => el.onclick = () => {
      const id = el.dataset.tw; S.ui.expanded[id] = S.ui.expanded[id] === false; P.renderLayers();
    });
    box.querySelectorAll('[data-vis]').forEach(b => b.onclick = () => {
      const n = BP.node(b.dataset.vis); if (!n) return;
      n.visible = n.visible === false; BP.render.world(); BP.commit('Toggle visibility'); P.renderLayers();
    });
    box.querySelectorAll('[data-lock]').forEach(b => b.onclick = () => {
      const n = BP.node(b.dataset.lock); if (!n) return;
      n.locked = !n.locked; BP.render.world(); BP.commit('Toggle lock'); P.renderLayers();
    });
  };

  function beginLayerRename(row, id) {
    const n = BP.node(id);
    if (!n) return;
    const sp = row.querySelector('.lname');
    if (!sp || sp.querySelector('input')) return;
    sp.innerHTML = `<input value="${U.esc(n.name || '')}" />`;
    const inp = sp.querySelector('input');
    inp.focus();
    inp.select();
    const done = () => {
      const next = inp.value.trim();
      if (next) {
        n.name = next;
        n.nameCustom = true;
      }
      BP.commit('Rename layer');
      BP.render.world();
      P.renderLayers();
      P.renderInspector();
    };
    inp.onblur = done;
    inp.onkeydown = (ev) => {
      if (ev.key === 'Enter') inp.blur();
      if (ev.key === 'Escape') { inp.value = n.name; inp.blur(); }
      ev.stopPropagation();
    };
  }

  const BLOCKS = [
    { name: 'Hero Banner', make: () => [Object.assign(BP.nodes.make('rect', 40, 32, 1200, 120), { name: 'Hero Banner', fill: 'token:primary', stroke: 'transparent', text: 'Section Title', textStyle: 'h1', color: '#FFFFFF' })] },
    { name: '3 KPI Row', make: () => [0, 1, 2].map(i => Object.assign(BP.nodes.make('kpi', 40 + i * 405, 180, 385, 130), { name: 'KPI ' + (i + 1), text: ['4,820', '91.4%', '$1.4M'][i], sub: ['Active Headcount', 'Retention', 'Savings'][i] })) },
    { name: 'Chart + Table', make: () => [BP.nodes.make('chart', 40, 330, 620, 330), BP.nodes.make('table', 680, 330, 560, 330)] },
    { name: 'Callout Card', make: () => [Object.assign(BP.nodes.make('rect', 40, 40, 380, 160), { name: 'Callout', fill: 'token:surface', stroke: 'token:primary', strokeWidth: 2, text: 'Key takeaway — summarize the insight here.', textStyle: 'body', valign: 'top' })] },
    { name: 'Footer Bar', make: () => [Object.assign(BP.nodes.make('rect', 0, 670, 1280, 50), { name: 'Footer', fill: 'token:dark2', stroke: 'transparent', radius: 0, text: 'Confidential · {{report_month}}', textStyle: 'caption', color: '#FFFFFF', valign: 'middle' })] }
  ];

  P.renderAssets = function () {
    const box = document.getElementById('left-assets');
    if (!box) return;
    const cmps = BP.state.doc.components || [];
    const insertNodes = (nodes) => {
      const sel = BP.state.ui.selection[0] && BP.find(BP.state.ui.selection[0]);
      const frame = (sel && sel.node.type === 'frame' ? sel.node : sel && sel.frame) || BP.page().nodes.find(n => n.type === 'frame');
      const target = frame ? frame.children : BP.page().nodes;
      const newIds = [];
      nodes.forEach(raw => {
        const c = U.clone(raw);
        const re = (x) => { x.id = U.uid('n'); if (x.children) x.children.forEach(re); };
        re(c);
        target.push(c);
        newIds.push(c.id);
      });
      BP.reindex(); BP.canvas.select(newIds); BP.render.world(); BP.commit('Insert asset'); P.renderLayers();
    };
    box.innerHTML = `
      <div class="section">
        <div class="section-head"><span>Add Frame Preset</span></div>
        <div class="grid2">
          ${Object.entries(BP.PRESETS).filter(([k]) => k !== 'custom').map(([k, v]) => `<button class="btn sm" data-add-frame="${k}" style="justify-content:flex-start">${U.esc(v.label)}</button>`).join('')}
        </div>
      </div>
      <div class="section">
        <div class="section-head"><span>Starter Blocks</span></div>
        <div class="asset-grid">
          ${BLOCKS.map((b, i) => `<button class="asset" data-blk="${i}"><div class="thumb" style="display:grid;place-items:center">${BP.icon('layout-grid')}</div><div class="aname">${U.esc(b.name)}</div></button>`).join('')}
        </div>
      </div>
      <div class="section">
        <div class="section-head"><span>Saved Components (${cmps.length})</span><button class="icon-btn" id="btn-mk-cmp" title="Save selection as component">${BP.icon('plus', true)}</button></div>
        ${cmps.length ? `<div class="asset-grid">${cmps.map((c, i) => `<button class="asset" data-cmp="${i}"><div class="thumb" style="display:grid;place-items:center;color:var(--component)">${BP.icon('component')}</div><div class="aname"><span style="color:var(--component)">◆</span>${U.esc(c.name)}</div></button>`).join('')}</div>`
          : '<div class="hint">Select any layer(s) and press <b>Ctrl+Alt+K</b> to save a reusable component.</div>'}
      </div>`;
    box.querySelectorAll('[data-add-frame]').forEach(b => b.onclick = () => BP.canvas.addFrame(b.dataset.addFrame));
    box.querySelectorAll('[data-blk]').forEach(b => b.onclick = () => insertNodes(BLOCKS[Number(b.dataset.blk)].make()));
    box.querySelectorAll('[data-cmp]').forEach(b => {
      const idx = Number(b.dataset.cmp);
      b.onclick = () => insertNodes(cmps[idx].nodes);
      b.oncontextmenu = (e) => {
        e.preventDefault();
        BP.menu(e.clientX, e.clientY, [{ label: 'Delete component', icon: 'trash', action: () => { cmps.splice(idx, 1); BP.commit('Delete component'); P.renderAssets(); } }]);
      };
    });
    const mk = box.querySelector('#btn-mk-cmp');
    if (mk) mk.onclick = BP.canvas.createComponent;
  };

  // ---------------------------------------------------------------- right panel: inspector
  function aiTextSectionHtml(n) {
    const a = n.aiText || {};
    const open = !!a.enabled;
    const value = (k) => U.esc(a[k] || '');
    return `<div class="section" id="i-ai-text">
      <div class="section-head"><span>AI Text Generation</span><label class="check" style="font-weight:400"><input type="checkbox" id="i-ai-enabled" ${open ? 'checked' : ''} /> Use prompt</label></div>
      <div class="hint" style="margin-bottom:8px">The layer's current text is the static fallback. Enable this to export a prompt, context, target answer, and criteria for an AI writer in <code>BLUEPRINT.md</code> / <code>spec.md</code>.</div>
      <div id="i-ai-fields" class="${open ? '' : 'hidden'}">
        <div class="field"><label>Generation prompt</label><textarea class="inp" rows="3" id="i-ai-prompt" placeholder="Write a concise board-read paragraph explaining the budget variance…">${value('prompt')}</textarea></div>
        <div class="field"><label>Context to review</label><textarea class="inp" rows="3" id="i-ai-context" placeholder="Use datasets monthly_table and budget_table; compare 2026 YTD with the prior year…">${value('context')}</textarea></div>
        <div class="field"><label>Target answer / expected output</label><textarea class="inp" rows="3" id="i-ai-target" placeholder="A 2–3 sentence answer that states the largest variance and its cause…">${value('target')}</textarea></div>
        <div class="field"><label>Criteria / constraints</label><textarea class="inp" rows="3" id="i-ai-criteria" placeholder="Use only pipeline values; do not invent numbers; mention reserve fund and net income; max 70 words.">${value('criteria')}</textarea></div>
        <button class="btn sm" id="i-ai-copy">${BP.icon('copy', true)}Copy prompt</button>
      </div>
    </div>`;
  }

  function bindAiTextFields(box, n) {
    const enabled = box.querySelector('#i-ai-enabled');
    if (!enabled) return;
    const ensure = () => {
      if (!n.aiText || typeof n.aiText !== 'object') {
        n.aiText = { enabled: false, prompt: '', context: '', target: '', criteria: '' };
      }
      return n.aiText;
    };
    enabled.onchange = () => {
      const a = ensure();
      a.enabled = enabled.checked;
      BP.commit('Toggle AI text');
      BP.render.world();
      P.renderLayers();
      P.renderInspector();
    };
    [['prompt', 'i-ai-prompt'], ['context', 'i-ai-context'], ['target', 'i-ai-target'], ['criteria', 'i-ai-criteria']].forEach(([key, id]) => {
      const el = box.querySelector('#' + id);
      if (el) el.onchange = () => { ensure()[key] = el.value; BP.commit('Edit AI text prompt'); };
    });
    const copy = box.querySelector('#i-ai-copy');
    if (copy) copy.onclick = () => {
      const a = n.aiText || {};
      U.copy([
        `TEXT BOX: ${n.name || n.id} (${n.id})`,
        `PROMPT: ${a.prompt || ''}`,
        `CONTEXT: ${a.context || ''}`,
        `TARGET: ${a.target || ''}`,
        `CRITERIA: ${a.criteria || ''}`
      ].join('\n'), 'AI text prompt');
    };
  }

  P.renderInspector = function () {
    const box = document.getElementById('inspector');
    if (!box) return;
    const S = BP.state;
    const tab = S.ui.rightTab;
    const sel = S.ui.selection.map(id => BP.node(id)).filter(Boolean);

    if (tab === 'export') { renderExportTab(box, sel); return; }
    if (tab === 'data') { renderDataTab(box, sel); return; }

    // Design tab
    if (!sel.length) {
      const th = T.theme();
      box.innerHTML = `
        <div class="section">
          <div class="section-head"><span>Canvas</span></div>
          <label class="check"><input type="checkbox" id="i-grid" ${S.ui.showGrid ? 'checked' : ''} /> Show frame grid</label>
          <label class="check"><input type="checkbox" id="i-snap" ${S.ui.snap ? 'checked' : ''} /> Smart snap guides</label>
        </div>
        <div class="section">
          <div class="section-head"><span>Active Theme</span><button class="btn sm ghost" id="i-open-themes">Edit →</button></div>
          <div class="row" style="margin-bottom:8px">
            <div style="display:flex;height:18px;width:54px;border-radius:4px;overflow:hidden;border:1px solid var(--border)">
              <i style="flex:1;background:${th.colors.primary}"></i><i style="flex:1;background:${th.colors.secondary}"></i><i style="flex:1;background:${th.colors.accent3}"></i>
            </div>
            <b>${U.esc(th.name)}</b>
          </div>
          <div class="hint">Fonts: ${U.esc(th.fonts.heading)} / ${U.esc(th.fonts.body)}</div>
        </div>
        <div class="section">
          <div class="section-head"><span>Quick Add Frame</span></div>
          <div class="grid2">
            ${['slide-16x9', 'letter', 'web', 'sheet'].map(k => `<button class="btn sm" data-qf="${k}">${U.esc(BP.PRESETS[k].label)}</button>`).join('')}
          </div>
        </div>`;
      box.querySelector('#i-grid').onchange = (e) => { S.ui.showGrid = e.target.checked; BP.render.world(); };
      box.querySelector('#i-snap').onchange = (e) => { S.ui.snap = e.target.checked; };
      box.querySelector('#i-open-themes').onclick = () => BP.app.switchWorkspace('themes');
      box.querySelectorAll('[data-qf]').forEach(b => b.onclick = () => BP.canvas.addFrame(b.dataset.qf));
      return;
    }

    const alignBar = `
      <div class="section" style="padding:8px 12px">
        <div class="row" style="justify-content:space-between">
          <div class="seg">
            <button data-al="left" title="Align left">${BP.icon('align-left', true)}</button>
            <button data-al="hcenter" title="Align center H">${BP.icon('align-hcenter', true)}</button>
            <button data-al="right" title="Align right">${BP.icon('align-right', true)}</button>
            <button data-al="top" title="Align top">${BP.icon('align-top', true)}</button>
            <button data-al="vcenter" title="Align middle V">${BP.icon('align-vcenter', true)}</button>
            <button data-al="bottom" title="Align bottom">${BP.icon('align-bottom', true)}</button>
          </div>
          <div class="seg">
            <button data-di="h" title="Distribute horizontally" ${sel.length < 3 ? 'disabled' : ''}>${BP.icon('dist-h', true)}</button>
            <button data-di="v" title="Distribute vertically" ${sel.length < 3 ? 'disabled' : ''}>${BP.icon('dist-v', true)}</button>
          </div>
        </div>
      </div>`;

    if (sel.length > 1) {
      box.innerHTML = alignBar + `
        <div class="section">
          <div class="section-head"><span>${sel.length} layers selected</span></div>
          <div class="grid2">
            <button class="btn" id="i-grp">${BP.icon('group', true)}Group</button>
            <button class="btn" id="i-cmp">${BP.icon('component', true)}Component</button>
            <button class="btn" id="i-dup">${BP.icon('copy', true)}Duplicate</button>
            <button class="btn danger" id="i-del">${BP.icon('trash', true)}Delete</button>
          </div>
        </div>`;
      bindAlign(box);
      box.querySelector('#i-grp').onclick = BP.canvas.group;
      box.querySelector('#i-cmp').onclick = BP.canvas.createComponent;
      box.querySelector('#i-dup').onclick = BP.canvas.duplicate;
      box.querySelector('#i-del').onclick = BP.canvas.deleteSelection;
      return;
    }

    const n = sel[0];
    if (n.type === 'frame') {
      renderFrameInspector(box, n);
      return;
    }

    const th = T.theme();
    const hasText = ['text', 'rect', 'ellipse', 'kpi', 'chart', 'table', 'note'].includes(n.type);
    const hasShape = ['rect', 'ellipse', 'text', 'kpi', 'chart', 'table', 'note', 'image'].includes(n.type);
    const canAiText = ['text', 'rect', 'ellipse', 'note'].includes(n.type);
    const ts = T.text(n, th);

    box.innerHTML = alignBar + `
      <div class="section">
        <div class="section-head"><span>${U.esc(n.type.toUpperCase())}</span><span class="mono muted">${U.esc(n.id)}</span></div>
        <div class="field"><input class="inp" data-k="name" value="${U.esc(n.name || '')}" placeholder="Layer name" /></div>
        <div class="grid2" style="margin-bottom:6px">
          <div class="num"><span>X</span><input type="number" data-k="x" value="${Math.round(n.x)}" /></div>
          <div class="num"><span>Y</span><input type="number" data-k="y" value="${Math.round(n.y)}" /></div>
          <div class="num"><span>W</span><input type="number" data-k="w" value="${Math.round(n.w)}" /></div>
          <div class="num"><span>H</span><input type="number" data-k="h" value="${Math.round(n.h)}" /></div>
        </div>
        <div class="grid2">
          <div class="num" title="Rotation (deg)"><span>°</span><input type="number" data-k="rotation" value="${n.rotation || 0}" /></div>
          <div class="num" title="Opacity (%)"><span>%</span><input type="number" min="0" max="100" data-op value="${Math.round((n.opacity == null ? 1 : n.opacity) * 100)}" /></div>
        </div>
      </div>

      ${n.type === 'icon' ? `<div class="section">
        <div class="section-head"><span>Icon Library</span><span class="mono muted">${BP.ICON_LIBRARY.length}</span></div>
        <div class="field"><input class="inp" id="i-icon-search" placeholder="Search icons…" /></div>
        <div class="icon-grid" id="i-icon-grid">
          ${BP.ICON_LIBRARY.map(([key, label]) => `<button class="icon-choice${n.icon === key ? ' active' : ''}" data-icon-choice="${U.esc(key)}" data-icon-label="${U.esc(label)}" title="${U.esc(label)}">${BP.icon(key)}<span>${U.esc(label)}</span></button>`).join('')}
        </div>
        <div class="grid2" style="margin-top:8px">
          ${colorFieldHtml('color', n.color || 'token:primary', 'Icon color')}
          <div class="field"><label>Stroke width</label><div class="num"><span>W</span><input type="number" min="1" max="6" step="0.5" data-k="iconStroke" value="${n.iconStroke || 2}" /></div></div>
        </div>
      </div>` : ''}

      ${hasShape ? `<div class="section">
        <div class="section-head"><span>Appearance</span></div>
        <div class="grid2">
          ${colorFieldHtml('fill', n.fill, 'Fill')}
          ${colorFieldHtml('stroke', n.stroke, 'Stroke')}
        </div>
        <div class="grid2" style="margin-top:4px">
          <div class="num" title="Border width"><span>S</span><input type="number" min="0" max="20" data-k="strokeWidth" value="${n.strokeWidth == null ? 1 : n.strokeWidth}" /></div>
          <div class="num" title="Corner radius"><span>R</span><input type="number" min="0" max="200" data-k="radius" value="${n.radius || 0}" /></div>
        </div>
        <label class="check" style="margin-top:6px"><input type="checkbox" data-b="shadow" ${n.shadow ? 'checked' : ''} /> Drop shadow</label>
      </div>` : ''}

      ${n.type === 'line' ? `<div class="section">
        <div class="section-head"><span>Line</span></div>
        <div class="grid2">
          ${colorFieldHtml('stroke', n.stroke, 'Stroke')}
          <div class="field"><label>Weight</label><div class="num"><span>W</span><input type="number" min="1" max="24" data-k="strokeWidth" value="${n.strokeWidth || 2}" /></div></div>
        </div>
        <label class="check"><input type="checkbox" data-b="arrowStart" ${n.arrowStart ? 'checked' : ''} /> Start arrowhead</label>
        <label class="check"><input type="checkbox" data-b="arrowEnd" ${n.arrowEnd ? 'checked' : ''} /> End arrowhead</label>
        <label class="check"><input type="checkbox" data-b="flipY" ${n.flipY ? 'checked' : ''} /> Flip diagonal</label>
      </div>` : ''}

      ${n.type === 'image' ? `<div class="section">
        <div class="section-head"><span>Image</span></div>
        <div class="row" style="margin-bottom:8px">
          <button class="btn primary grow" id="i-pick-img">${BP.icon('upload', true)}Choose image…</button>
          <button class="btn" id="i-clear-img" title="Clear">${BP.icon('x', true)}</button>
        </div>
        <div class="field"><label>Fit</label>
          <select class="inp" data-k="fit">
            ${['cover', 'contain', 'fill'].map(f => `<option value="${f}" ${(n.fit || 'cover') === f ? 'selected' : ''}>${f}</option>`).join('')}
          </select>
        </div>
      </div>` : ''}

      ${n.type === 'kpi' ? `<div class="section">
        <div class="section-head"><span>KPI Metric</span></div>
        <div class="field"><label>Value</label><input class="inp" data-k="text" value="${U.esc(n.text || '')}" /></div>
        <div class="field"><label>Label</label><input class="inp" data-k="sub" value="${U.esc(n.sub || '')}" /></div>
        <div class="grid2">
          <div class="field"><label>Delta</label><input class="inp" data-k="delta" value="${U.esc(n.delta || '')}" placeholder="+3.2%" /></div>
          <div class="field"><label>Trend</label>
            <select class="inp" data-k="trend">
              ${['up', 'down', 'flat'].map(t => `<option value="${t}" ${(n.trend || 'up') === t ? 'selected' : ''}>${t}</option>`).join('')}
            </select>
          </div>
        </div>
      </div>` : ''}

      ${n.type === 'chart' ? `<div class="section">
        <div class="section-head"><span>Chart</span><button class="btn sm primary" id="i-edit-data">Edit data…</button></div>
        <div class="field"><label>Title</label><input class="inp" data-k="text" value="${U.esc(n.text || '')}" /></div>
        <div class="field"><label>Chart type</label>
          <select class="inp" data-k="chartType">
            ${['column', 'bar', 'line', 'area', 'pie', 'doughnut', 'waterfall', 'combo'].map(t => `<option value="${t}" ${(n.chartType || 'column') === t ? 'selected' : ''}>${t}</option>`).join('')}
          </select>
          ${(n.chartType === 'waterfall' || n.chartType === 'combo')
            ? `<div class="hint" style="margin-top:4px">${n.chartType === 'waterfall'
                ? 'Series 1 plots running bridge steps (last bar named Total/Net anchors at 0).'
                : 'Earlier series render as columns; the final series overlays as a line.'}</div>`
            : ''}
        </div>
        <label class="check"><input type="checkbox" data-b="showLegend" ${n.showLegend !== false ? 'checked' : ''} /> Show legend</label>
        <label class="check"><input type="checkbox" data-b="showValues" ${n.showValues ? 'checked' : ''} /> Show data values</label>
      </div>` : ''}

      ${n.type === 'table' ? `<div class="section">
        <div class="section-head"><span>Table</span><button class="btn sm primary" id="i-edit-data">Edit cells…</button></div>
        <div class="field"><label>Title</label><input class="inp" data-k="text" value="${U.esc(n.text || '')}" /></div>
        <div class="grid2">
          ${colorFieldHtml('headerFill', n.headerFill || th.tables.headerFill, 'Header fill')}
          ${colorFieldHtml('headerColor', n.headerColor || th.tables.headerText, 'Header text')}
        </div>
        <label class="check"><input type="checkbox" data-b="zebra" ${n.zebra !== false ? 'checked' : ''} /> Zebra rows</label>
      </div>` : ''}

      ${canAiText ? aiTextSectionHtml(n) : ''}

      ${hasText ? `<div class="section">
        <div class="section-head"><span>Typography</span></div>
        ${['text', 'rect', 'ellipse', 'note'].includes(n.type) ? `<div class="field"><textarea class="inp" rows="3" data-k="text" placeholder="Text (supports {{param}})">${U.esc(n.text || '')}</textarea></div>` : ''}
        <div class="field"><label>Text style</label>
          <select class="inp" data-ts>
            <option value="">Custom</option>
            ${BP.TEXT_STYLES.map(s => `<option value="${s}" ${n.textStyle === s ? 'selected' : ''}>${s} (${th.typeScale[s].size}pt)</option>`).join('')}
          </select>
        </div>
        <div class="field"><label>Font family</label>
          <select class="inp" data-k="fontFamily">
            <option value="" ${!n.fontFamily ? 'selected' : ''}>From style (${U.esc(ts.family)})</option>
            <option value="token:heading" ${n.fontFamily === 'token:heading' ? 'selected' : ''}>Theme Heading (${U.esc(th.fonts.heading)})</option>
            <option value="token:body" ${n.fontFamily === 'token:body' ? 'selected' : ''}>Theme Body (${U.esc(th.fonts.body)})</option>
            <option value="token:mono" ${n.fontFamily === 'token:mono' ? 'selected' : ''}>Theme Mono (${U.esc(th.fonts.mono)})</option>
            ${['Segoe UI', 'Calibri', 'Century New Gothic', 'Arial', 'Georgia', 'Times New Roman', 'Consolas'].map(f => `<option value="${f}" ${n.fontFamily === f ? 'selected' : ''}>${f}</option>`).join('')}
          </select>
        </div>
        <div class="grid3" style="margin-bottom:6px">
          <div class="num" title="Font size (px)"><span>Sz</span><input type="number" min="8" max="200" data-k="fontSize" value="${ts.size}" /></div>
          <select class="inp" data-k="fontWeight" title="Weight">
            ${[300, 400, 500, 600, 700, 800].map(w => `<option value="${w}" ${Number(ts.weight) === w ? 'selected' : ''}>${w}</option>`).join('')}
          </select>
          <div class="num" title="Line height"><span>LH</span><input type="number" step="0.05" min="0.8" max="3" data-k="lineHeight" value="${ts.lineHeight}" /></div>
        </div>
        ${colorFieldHtml('color', n.color || (n.textStyle && th.typeScale[n.textStyle] ? th.typeScale[n.textStyle].color : 'token:text'), 'Text color')}
        <div class="row" style="justify-content:space-between;margin-top:4px">
          <div class="seg">
            ${['left', 'center', 'right'].map(a => `<button data-align="${a}" class="${(n.align || 'left') === a ? 'active' : ''}">${BP.icon('text-' + a, true)}</button>`).join('')}
          </div>
          <div class="seg">
            ${['top', 'middle', 'bottom'].map(v => `<button data-valign="${v}" class="${(n.valign || 'top') === v ? 'active' : ''}">${BP.icon('v-' + v, true)}</button>`).join('')}
          </div>
          <button class="icon-btn${Number(ts.weight) >= 600 ? ' active' : ''}" data-b-btn="bold" title="Bold"><b>B</b></button>
          <button class="icon-btn${n.italic ? ' active' : ''}" data-b-btn="italic" title="Italic"><i>I</i></button>
          <button class="icon-btn${n.underline ? ' active' : ''}" data-b-btn="underline" title="Underline"><u>U</u></button>
        </div>
      </div>` : ''}
    `;

    bindAlign(box);
    bindScrubs(box, () => BP.commit('Edit property'));
    if (canAiText) bindAiTextFields(box, n);
    if (n.type === 'icon') {
      const search = box.querySelector('#i-icon-search');
      const choices = Array.from(box.querySelectorAll('[data-icon-choice]'));
      if (search) search.oninput = () => {
        const q = search.value.trim().toLowerCase();
        choices.forEach(btn => {
          const hay = (btn.dataset.iconChoice + ' ' + btn.dataset.iconLabel).toLowerCase();
          btn.style.display = !q || hay.includes(q) ? '' : 'none';
        });
      };
      choices.forEach(btn => btn.onclick = async () => {
        n.icon = btn.dataset.iconChoice;
        n.src = await BP.iconPng(n);
        BP.render.world();
        BP.commit('Choose icon');
        P.renderInspector();
      });
    }

    box.querySelectorAll('[data-k]').forEach(el => {
      const k = el.dataset.k;
      const num = el.type === 'number' || k === 'fontWeight';
      const apply = () => {
        n[k] = num ? (el.value === '' ? null : Number(el.value)) : el.value;
        if (k === 'name') n.nameCustom = true;
        if (k === 'x' || k === 'y' || k === 'w' || k === 'h') BP.fitAncestors(n.id);
        BP.render.world();
        if (n.type === 'icon' && k === 'iconStroke') {
          BP.iconPng(n).then(src => { n.src = src; BP.render.world(); });
        }
        if (k === 'name') P.renderLayers();
      };
      el.oninput = apply;
      el.onchange = () => { apply(); BP.commit('Edit ' + k); };
    });
    const opEl = box.querySelector('[data-op]');
    if (opEl) {
      opEl.oninput = () => { n.opacity = U.clamp(Number(opEl.value) / 100, 0, 1); BP.render.world(); };
      opEl.onchange = () => BP.commit('Opacity');
    }
    box.querySelectorAll('[data-b]').forEach(el => {
      el.onchange = () => { n[el.dataset.b] = el.checked; BP.render.world(); BP.commit('Toggle ' + el.dataset.b); };
    });
    box.querySelectorAll('[data-b-btn]').forEach(b => {
      b.onclick = () => {
        const k = b.dataset.bBtn;
        if (k === 'bold') n.fontWeight = Number(ts.weight) >= 600 ? 400 : 700;
        else n[k] = !n[k];
        BP.render.world(); BP.commit('Toggle ' + k); P.renderInspector();
      };
    });
    const tsEl = box.querySelector('[data-ts]');
    if (tsEl) tsEl.onchange = () => {
      n.textStyle = tsEl.value || null;
      if (n.textStyle) { n.fontSize = null; n.fontWeight = null; n.fontFamily = null; n.color = null; }
      BP.render.world(); BP.commit('Text style'); P.renderInspector();
    };
    box.querySelectorAll('[data-align]').forEach(b => b.onclick = () => { n.align = b.dataset.align; BP.render.world(); BP.commit('Align'); P.renderInspector(); });
    box.querySelectorAll('[data-valign]').forEach(b => b.onclick = () => { n.valign = b.dataset.valign; BP.render.world(); BP.commit('Valign'); P.renderInspector(); });
    box.querySelectorAll('[data-cf]').forEach(cf => {
      const k = cf.dataset.cf;
      cf.onclick = () => P.openColorPicker(cf, n[k], (v, commit) => {
        n[k] = v; BP.render.world();
        if (n.type === 'icon' && k === 'color') {
          BP.iconPng(n).then(src => { n.src = src; BP.render.world(); });
        }
        if (commit) { BP.commit('Color'); P.renderInspector(); }
      });
    });
    const edBtn = box.querySelector('#i-edit-data');
    if (edBtn) edBtn.onclick = () => P.openDataEditor(n);
    const pickBtn = box.querySelector('#i-pick-img');
    if (pickBtn) pickBtn.onclick = () => P.pickImage(n);
    const clrBtn = box.querySelector('#i-clear-img');
    if (clrBtn) clrBtn.onclick = () => { n.src = ''; BP.render.world(); BP.commit('Clear image'); };
  };

  function bindAlign(box) {
    box.querySelectorAll('[data-al]').forEach(b => b.onclick = () => BP.canvas.align(b.dataset.al));
    box.querySelectorAll('[data-di]').forEach(b => b.onclick = () => BP.canvas.distribute(b.dataset.di));
  }

  function renderFrameInspector(box, f) {
    const S = BP.state;
    const ref = f.reference && f.reference.src ? f.reference : null;
    const fidelity = ref && ref.fidelity ? ref.fidelity : null;
    const refSection = ref ? `
      <div class="section">
        <div class="section-head"><span>Source reference</span><span class="mono muted">${fidelity ? `${Math.round(fidelity.score)}% match` : 'available'}</span></div>
        <div class="seg" id="f-ref-modes">
          ${['blueprint', 'original', 'overlay', 'diff'].map(mode => `<button data-refmode="${mode}" class="${(S.ui.referenceMode || 'blueprint') === mode ? 'active' : ''}" ${mode === 'diff' && !ref.diffSrc ? 'disabled' : ''}>${mode[0].toUpperCase() + mode.slice(1)}</button>`).join('')}
        </div>
        <label class="field" id="f-ref-opacity-row" style="margin-top:8px;${S.ui.referenceMode === 'overlay' ? '' : 'display:none'}">
          <span>Reference opacity</span>
          <input type="range" id="f-ref-opacity" min="0.05" max="1" step="0.05" value="${Number(S.ui.referenceOpacity ?? 0.5)}" />
        </label>
        <div class="hint" style="margin-top:6px">${U.esc(ref.engine || 'Local reference')} · excluded from exports</div>
      </div>` : '';
    box.innerHTML = `
      <div class="section">
        <div class="section-head"><span>FRAME</span><span class="mono muted">${U.esc(f.id)}</span></div>
        <div class="field"><label>Frame name</label><input class="inp" data-k="name" value="${U.esc(f.name)}" /></div>
        <div class="field"><label>Preset</label>
          <select class="inp" id="f-preset">
            ${Object.entries(BP.PRESETS).map(([k, v]) => `<option value="${k}" ${f.preset === k ? 'selected' : ''}>${U.esc(v.label)} (${v.w}×${v.h})</option>`).join('')}
          </select>
        </div>
        <div class="field"><label>Output role</label>
          <select class="inp" data-k="role">
            ${Object.entries(BP.ROLES).map(([k, v]) => `<option value="${k}" ${f.role === k ? 'selected' : ''}>${U.esc(v)}</option>`).join('')}
          </select>
        </div>
        <div class="grid2">
          <div class="num"><span>X</span><input type="number" data-k="x" value="${Math.round(f.x)}" /></div>
          <div class="num"><span>Y</span><input type="number" data-k="y" value="${Math.round(f.y)}" /></div>
          <div class="num"><span>W</span><input type="number" data-k="w" value="${Math.round(f.w)}" /></div>
          <div class="num"><span>H</span><input type="number" data-k="h" value="${Math.round(f.h)}" /></div>
        </div>
      </div>
      <div class="section">
        <div class="section-head"><span>Background</span></div>
        ${colorFieldHtml('fill', f.fill, '')}
        <label class="check"><input type="checkbox" data-b="clip" ${f.clip !== false ? 'checked' : ''} /> Clip content</label>
      </div>
      <div class="section">
        <div class="section-head"><span>Speaker / Designer Notes</span></div>
        <textarea class="inp" rows="4" data-k="notes" placeholder="Notes become PowerPoint speaker notes and appear in BLUEPRINT.md">${U.esc(f.notes || '')}</textarea>
      </div>
      ${refSection}
      <div class="section">
        <div class="section-head"><span>Include Frame In</span></div>
        <div class="grid2">
          ${['pdf', 'pptx', 'docx', 'html', 'xlsx'].map(fmt => `<label class="check"><input type="checkbox" data-exp="${fmt}" ${f.export[fmt] !== false ? 'checked' : ''} /> ${fmt.toUpperCase()}</label>`).join('')}
        </div>
      </div>`;
    bindScrubs(box, () => BP.commit('Frame geometry'));
    box.querySelectorAll('[data-k]').forEach(el => {
      const k = el.dataset.k;
      const num = el.type === 'number';
      const apply = () => { f[k] = num ? Number(el.value) || 0 : el.value; BP.render.world(); if (k === 'name') P.renderLayers(); };
      el.oninput = apply;
      el.onchange = () => { apply(); BP.commit('Edit frame'); };
    });
    box.querySelector('#f-preset').onchange = (e) => {
      const k = e.target.value, p = BP.PRESETS[k];
      f.preset = k; if (p && k !== 'custom') { f.w = p.w; f.h = p.h; f.role = p.role; }
      BP.render.world(); BP.commit('Frame preset'); P.renderInspector();
    };
    box.querySelector('[data-b="clip"]').onchange = (e) => { f.clip = e.target.checked; BP.render.world(); BP.commit('Clip'); };
    box.querySelector('[data-cf="fill"]').onclick = (e) => P.openColorPicker(e.currentTarget, f.fill, (v, c) => { f.fill = v; BP.render.world(); if (c) { BP.commit('Frame fill'); P.renderInspector(); } });
    box.querySelectorAll('[data-exp]').forEach(el => el.onchange = () => { f.export[el.dataset.exp] = el.checked; BP.commit('Frame export'); });
    if (ref) {
      box.querySelectorAll('[data-refmode]').forEach(el => el.onclick = () => {
        S.ui.referenceMode = el.dataset.refmode;
        if (S.ui.referenceMode !== 'blueprint') BP.canvas.fit([f]);
        else BP.render.world();
        P.renderInspector();
      });
      const opacity = box.querySelector('#f-ref-opacity');
      if (opacity) opacity.oninput = (e) => {
        S.ui.referenceOpacity = Number(e.target.value);
        BP.render.world();
      };
    }
  }

  function renderDataTab(box, sel) {
    const ds = BP.datasets();
    const params = BP.state.doc.params || [];
    if (sel.length !== 1) {
      box.innerHTML = `<div class="section"><div class="hint">Select a single layer to edit its AI intent and pipeline data binding.</div></div>
        <div class="section"><div class="section-head"><span>Available Datasets (${ds.length})</span></div>${ds.length ? ds.map(d => `<div class="badge" style="margin:2px">${U.esc(d)}</div>`).join('') : '<div class="hint">Add a Publish → Dataset node in Data Flow.</div>'}</div>
        <div class="section"><div class="section-head"><span>Parameters (${params.length})</span></div>${params.length ? params.map(p => `<div class="mono" style="font-size:11px;margin:3px 0">{{${U.esc(p.name)}}} = ${U.esc(p.default)}</div>`).join('') : '<div class="hint">Define parameters in Blueprint &amp; Build.</div>'}</div>`;
      return;
    }
    const n = sel[0];
    const bindable = ['kpi', 'table', 'chart', 'text', 'rect', 'ellipse', 'note', 'image'].includes(n.type);
    const isScalarBind = ['kpi', 'text', 'rect', 'ellipse', 'note'].includes(n.type);
    const isChartBind = ['chart', 'image'].includes(n.type);
    const canAiText = ['text', 'rect', 'ellipse', 'note'].includes(n.type);
    const b = n.bind || {};
    const intentState = BP.intent ? BP.intent.classify(n) : '';
    box.innerHTML = `
      ${n.workbenchSlotId ? `<div class="section wb-inspector-card">
        <div class="section-head"><span>Workbench Slot</span><code class="mono" style="font-size:10px;color:var(--accent)">{{ ${U.esc(n.workbenchSlotId)} }}</code></div>
        <div class="row" style="gap:6px">
          <button class="btn sm grow" id="d-open-wb">${BP.icon('sparkles', true)}Edit in Workbench</button>
          ${b.dataset ? `<button class="btn sm" id="d-open-flow-top">${BP.icon('git-branch', true)}Data Flow</button>` : ''}
        </div>
      </div>` : ''}
      <div class="section">
        <div class="section-head"><span>AI / Developer Build Intent</span></div>
        <textarea class="inp" rows="4" id="d-intent" placeholder="Explain how this layer should behave, calculate or render when built by AI or Python…">${U.esc(n.intent || '')}</textarea>
      </div>
      ${intentState === 'build' ? `<div class="section ai-intent-card">
        <div class="section-head"><span>Visual update ready</span><span class="badge">Build</span></div>
        <div class="hint">This visual has a supported Build intent. Build will replace it automatically; apply it now to update the canvas immediately.</div>
        <button class="btn sm" id="d-apply-visual">${BP.icon('sparkles', true)}Apply to canvas now</button>
      </div>` : ''}
      ${intentState === 'ai' ? `<div class="section ai-intent-card">
        <div class="section-head"><span>AI update needed</span><span class="badge">AI queue</span></div>
        <div class="hint">This visual intent is not a deterministic Build handler. Export the AI prompt, then run the Agent Workflow to generate a replacement image or chart.</div>
        <button class="btn sm" id="d-export-visual">${BP.icon('download', true)}Export AI prompt</button>
      </div>` : ''}
      ${intentState === 'applied' ? `<div class="section ai-intent-card">
        <div class="section-head"><span>Visual intent applied</span><span class="badge">Done</span></div>
        <div class="hint">This visual was generated from its AI/Developer Build Intent. Edit the chart data directly to refine it.</div>
      </div>` : ''}
      ${canAiText ? aiTextSectionHtml(n) : ''}
      ${bindable ? `<div class="section">
        <div class="section-head"><span>Pipeline Data Binding</span>${b.dataset ? '<button class="btn sm ghost danger" id="d-unbind">Clear</button>' : ''}</div>
        <div class="field"><label>Dataset</label>
          <select class="inp" id="d-ds">
            <option value="">— Static (not bound) —</option>
            ${ds.map(d => `<option value="${U.esc(d)}" ${b.dataset === d ? 'selected' : ''}>${U.esc(d)}</option>`).join('')}
          </select>
        </div>
        ${b.dataset ? `<div class="row" style="margin:-2px 0 10px"><button class="btn sm" id="d-open-flow">${BP.icon('git-branch', true)}Open ${U.esc(b.dataset)} in Data Flow</button></div>` : ''}
        ${b.dataset && isScalarBind ? `
          <div class="field"><label>Column</label><input class="inp mono" data-bk="column" value="${U.esc(b.column || '')}" placeholder="e.g. headcount" /></div>
          <div class="grid2">
            <div class="field"><label>Aggregation</label><select class="inp" data-bk="agg">${['sum', 'avg', 'count', 'min', 'max', 'first', 'last'].map(a => `<option value="${a}" ${(b.agg || 'sum') === a ? 'selected' : ''}>${a}</option>`).join('')}</select></div>
            <div class="field"><label>Format spec</label><input class="inp mono" data-bk="format" value="${U.esc(b.format || '{:,.0f}')}" placeholder="{:,.0f}" /></div>
          </div>` : ''}
        ${b.dataset && n.type === 'table' ? `
          <div class="field"><label>Columns (comma-separated, blank = all)</label><input class="inp mono" id="d-cols" value="${U.esc((b.columns || []).join(', '))}" /></div>
          <div class="field"><label>Max rows</label><input class="inp mono" type="number" data-bk="limit" value="${b.limit || 25}" /></div>` : ''}
        ${b.dataset && isChartBind ? `
          <div class="field"><label>Category column (X axis)</label><input class="inp mono" data-bk="categoryColumn" value="${U.esc(b.categoryColumn || '')}" placeholder="e.g. month" /></div>
          <div class="field"><label>Value columns (comma-separated)</label><input class="inp mono" id="d-vcols" value="${U.esc((b.valueColumns || []).join(', '))}" placeholder="e.g. voluntary, involuntary" /></div>` : ''}
      </div>` : `<div class="section"><div class="hint">Text layers support <code>{{param_name}}</code>, <code>{{meta.name}}</code> and <code>{{today}}</code> placeholders.</div></div>`}
    `;
    const intEl = box.querySelector('#d-intent');
    intEl.onchange = () => {
      n.intent = intEl.value;
      if (n.intentStatus === 'applied') n.intentStatus = '';
      BP.commit('Edit intent');
      P.renderInspector();
      P.renderLayers();
      if (BP.render && BP.render.world) BP.render.world();
    };
    const applyVisual = box.querySelector('#d-apply-visual');
    if (applyVisual) applyVisual.onclick = async () => {
      if (!BP.blueprint || !BP.blueprint.applyVisualIntents) return;
      applyVisual.disabled = true;
      try {
        const res = await BP.blueprint.applyVisualIntents();
        const applied = (res.changes || []).filter(c => c.status === 'applied').length;
        const needsAi = (res.changes || []).filter(c => c.status === 'needs_ai').length;
        BP.toast(applied ? `Applied ${applied} visual intent(s)` : (needsAi ? 'Visual intent queued for AI' : 'No supported visual intent found'));
        P.renderInspector();
      } catch (e) {
        BP.toast('Apply visual intent failed: ' + e.message, true);
      } finally {
        applyVisual.disabled = false;
      }
    };
    const exportVisual = box.querySelector('#d-export-visual');
    if (exportVisual) exportVisual.onclick = () => {
      if (BP.blueprint && BP.blueprint.exportAiPrompts) BP.blueprint.exportAiPrompts();
    };
    if (canAiText) bindAiTextFields(box, n);
    const dsEl = box.querySelector('#d-ds');
    if (dsEl) dsEl.onchange = () => {
      if (!dsEl.value) n.bind = null;
      else { n.bind = Object.assign(n.type === 'kpi' ? { agg: 'sum', format: '{:,.0f}' } : n.type === 'table' ? { limit: 25 } : {}, n.bind || {}, { dataset: dsEl.value }); }
      BP.render.world(); BP.commit('Bind dataset'); P.renderInspector();
    };
    const unb = box.querySelector('#d-unbind');
    if (unb) unb.onclick = () => { n.bind = null; BP.render.world(); BP.commit('Unbind'); P.renderInspector(); };
    const openWbBtn = box.querySelector('#d-open-wb');
    if (openWbBtn) openWbBtn.onclick = () => BP.app && BP.app.openSlot && BP.app.openSlot(n.workbenchSlotId);
    const openFlowTopBtn = box.querySelector('#d-open-flow-top');
    if (openFlowTopBtn) openFlowTopBtn.onclick = () => BP.app && BP.app.openDataset && BP.app.openDataset(b.dataset);
    const openFlow = box.querySelector('#d-open-flow');
    if (openFlow) openFlow.onclick = () => BP.app.openDataset(b.dataset);
    box.querySelectorAll('[data-bk]').forEach(el => el.onchange = () => {
      if (!n.bind) return;
      n.bind[el.dataset.bk] = el.type === 'number' ? Number(el.value) || 25 : el.value;
      BP.commit('Edit binding');
    });
    const colsEl = box.querySelector('#d-cols');
    if (colsEl) colsEl.onchange = () => { n.bind.columns = colsEl.value.split(',').map(s => s.trim()).filter(Boolean); BP.commit('Edit binding'); };
    const vcolsEl = box.querySelector('#d-vcols');
    if (vcolsEl) vcolsEl.onchange = () => { n.bind.valueColumns = vcolsEl.value.split(',').map(s => s.trim()).filter(Boolean); BP.commit('Edit binding'); };
  }

  function renderExportTab(box) {
    const out = BP.state.doc.outputs;
    const frames = [];
    BP.state.doc.pages.forEach(p => p.nodes.filter(n => n.type === 'frame').forEach(f => frames.push({ page: p.name, frame: f })));
    box.innerHTML = `
      <div class="section">
        <div class="section-head"><span>Enabled Formats</span></div>
        ${['pdf', 'pptx', 'docx', 'xlsx', 'html', 'markdown'].map(fmt => `
          <label class="check"><input type="checkbox" data-out="${fmt}" ${out[fmt] && out[fmt].enabled ? 'checked' : ''} /> <b>${fmt.toUpperCase()}</b></label>`).join('')}
        ${(BP.state.projectFolder && BP.state.projectFolder.name)
          ? `<div class="hint" style="margin-top:8px">Build destination: <code>${U.esc(BP.state.projectFolder.name)}/output/</code></div>`
          : ''}
        <button class="btn primary block" id="e-build" style="margin-top:10px">${BP.icon('play', true)}Build all enabled</button>
        <button class="btn block" id="e-dl-folder" style="margin-top:6px">${BP.icon('folder', true)}Download outputs to folder…</button>
        <button class="btn block" id="e-bundle" style="margin-top:6px">${BP.icon('download', true)}Download standalone .zip</button>
      </div>
      <div class="section">
        <div class="section-head"><span>Frames in Document (${frames.length})</span></div>
        ${frames.map(({ page, frame }) => `<div class="row" style="padding:4px 0;border-bottom:1px solid var(--border)">
          <div class="grow"><div style="font-weight:500">${U.esc(frame.name)}</div><div class="hint">${U.esc(page)} · ${frame.w}×${frame.h}</div></div>
          <span class="badge">${U.esc(frame.role)}</span>
        </div>`).join('')}
      </div>`;
    box.querySelectorAll('[data-out]').forEach(el => el.onchange = () => { out[el.dataset.out] = { enabled: el.checked }; BP.commit('Outputs'); });
    box.querySelector('#e-build').onclick = () => { BP.app.switchWorkspace('blueprint'); BP.blueprint.renderOutputs(); };
    box.querySelector('#e-bundle').onclick = () => BP.blueprint.downloadBundle();
    const eFolder = box.querySelector('#e-dl-folder');
    if (eFolder) eFolder.onclick = () => BP.blueprint.downloadOutputsToFolder();
  }

  // ---------------------------------------------------------------- modal editors (table, chart, image)
  P.pickImage = function (node) {
    const inp = document.getElementById('image-file-input');
    inp.value = '';
    inp.onchange = async () => {
      const f = inp.files && inp.files[0]; if (!f) return;
      node.src = await U.readAs(f, 'dataurl');
      BP.render.world(); BP.commit('Set image'); P.renderInspector();
    };
    inp.click();
  };

  P.openDataEditor = function (n) {
    if (n.type === 'table') {
      let cols = U.clone(n.columns || ['Col 1', 'Col 2']);
      let rows = U.clone(n.rows || [['', '']]);
      const draw = (root) => {
        const host = root.querySelector('#ed-host');
        host.innerHTML = `<table class="grid-editor">
          <thead><tr>${cols.map((c, ci) => `<th><input data-c="${ci}" value="${U.esc(c)}" /></th>`).join('')}<th style="width:28px"></th></tr></thead>
          <tbody>${rows.map((r, ri) => `<tr>${cols.map((_, ci) => `<td><input data-r="${ri}" data-ci="${ci}" value="${U.esc(r[ci] != null ? r[ci] : '')}" /></td>`).join('')}<td><button class="icon-btn" data-dr="${ri}">${BP.icon('x', true)}</button></td></tr>`).join('')}</tbody>
        </table>`;
        host.querySelectorAll('[data-c]').forEach(el => el.oninput = () => cols[Number(el.dataset.c)] = el.value);
        host.querySelectorAll('[data-r]').forEach(el => el.oninput = () => rows[Number(el.dataset.r)][Number(el.dataset.ci)] = el.value);
        host.querySelectorAll('[data-dr]').forEach(b => b.onclick = () => { rows.splice(Number(b.dataset.dr), 1); draw(root); });
      };
      BP.modal({
        title: `Edit Table — ${n.name}`, wide: true,
        body: `<div class="row" style="margin-bottom:10px"><button class="btn sm" id="t-add-r">+ Row</button><button class="btn sm" id="t-add-c">+ Column</button><button class="btn sm" id="t-del-c">− Last Column</button></div><div id="ed-host" class="scroll"></div>`,
        onMount: (root) => {
          draw(root);
          root.querySelector('#t-add-r').onclick = () => { rows.push(cols.map(() => '')); draw(root); };
          root.querySelector('#t-add-c').onclick = () => { cols.push('Column ' + (cols.length + 1)); rows.forEach(r => r.push('')); draw(root); };
          root.querySelector('#t-del-c').onclick = () => { if (cols.length > 1) { cols.pop(); rows.forEach(r => r.pop()); draw(root); } };
        },
        buttons: [{ label: 'Cancel' }, { label: 'Apply', primary: true, onClick: () => { n.columns = cols; n.rows = rows; BP.render.world(); BP.commit('Edit table'); } }]
      });
    } else if (n.type === 'chart') {
      const data = U.clone(n.data || { categories: ['A', 'B', 'C'], series: [{ name: 'Series 1', values: [10, 20, 30], color: null }] });
      const draw = (root) => {
        const host = root.querySelector('#ed-host');
        host.innerHTML = `<table class="grid-editor">
          <thead><tr><th>Category</th>${data.series.map((s, si) => `<th><input data-sn="${si}" value="${U.esc(s.name)}" /></th>`).join('')}<th style="width:28px"></th></tr></thead>
          <tbody>${data.categories.map((cat, ci) => `<tr><td><input data-cat="${ci}" value="${U.esc(cat)}" /></td>${data.series.map((s, si) => `<td><input type="number" step="any" data-si="${si}" data-ci="${ci}" value="${s.values[ci] != null ? s.values[ci] : 0}" /></td>`).join('')}<td><button class="icon-btn" data-dc="${ci}">${BP.icon('x', true)}</button></td></tr>`).join('')}</tbody>
        </table>`;
        host.querySelectorAll('[data-sn]').forEach(el => el.oninput = () => data.series[Number(el.dataset.sn)].name = el.value);
        host.querySelectorAll('[data-cat]').forEach(el => el.oninput = () => data.categories[Number(el.dataset.cat)] = el.value);
        host.querySelectorAll('[data-si]').forEach(el => el.oninput = () => data.series[Number(el.dataset.si)].values[Number(el.dataset.ci)] = Number(el.value) || 0);
        host.querySelectorAll('[data-dc]').forEach(b => b.onclick = () => { const i = Number(b.dataset.dc); data.categories.splice(i, 1); data.series.forEach(s => s.values.splice(i, 1)); draw(root); });
      };
      BP.modal({
        title: `Edit Chart Data — ${n.name}`, wide: true,
        body: `<div class="row" style="margin-bottom:10px"><button class="btn sm" id="c-add-cat">+ Category</button><button class="btn sm" id="c-add-ser">+ Series</button><button class="btn sm" id="c-del-ser">− Last Series</button></div><div id="ed-host" class="scroll"></div>`,
        onMount: (root) => {
          draw(root);
          root.querySelector('#c-add-cat').onclick = () => { data.categories.push('Cat ' + (data.categories.length + 1)); data.series.forEach(s => s.values.push(0)); draw(root); };
          root.querySelector('#c-add-ser').onclick = () => { data.series.push({ name: 'Series ' + (data.series.length + 1), values: data.categories.map(() => 0), color: null }); draw(root); };
          root.querySelector('#c-del-ser').onclick = () => { if (data.series.length > 1) { data.series.pop(); draw(root); } };
        },
        buttons: [{ label: 'Cancel' }, { label: 'Apply', primary: true, onClick: () => { n.data = data; BP.render.world(); BP.commit('Edit chart data'); } }]
      });
    }
  };

  P.init = function () {
    document.querySelectorAll('[data-left-tab]').forEach(b => b.onclick = () => {
      BP.state.ui.leftTab = b.dataset.leftTab;
      document.querySelectorAll('[data-left-tab]').forEach(x => x.classList.toggle('active', x === b));
      document.getElementById('left-layers').classList.toggle('hidden', BP.state.ui.leftTab !== 'layers');
      document.getElementById('left-assets').classList.toggle('hidden', BP.state.ui.leftTab !== 'assets');
      if (BP.state.ui.leftTab === 'assets') P.renderAssets();
    });
    document.querySelectorAll('[data-right-tab]').forEach(b => b.onclick = () => {
      BP.state.ui.rightTab = b.dataset.rightTab;
      document.querySelectorAll('[data-right-tab]').forEach(x => x.classList.toggle('active', x === b));
      P.renderInspector();
    });
    document.getElementById('btn-add-page').onclick = () => {
      const pg = { id: U.uid('pg'), name: 'Page ' + (BP.state.doc.pages.length + 1), nodes: [BP.nodes.frame('slide-16x9', 0, 0, 'Slide 1')] };
      BP.state.doc.pages.push(pg);
      BP.app.openPage(pg.id);
      BP.commit('Add page');
    };
    BP.on('selection', () => { P.renderLayers(); P.renderInspector(); });
    BP.on('layers', () => { P.renderLayers(); P.renderInspector(); });
    BP.on('assets', () => { if (BP.state.ui.leftTab === 'assets') P.renderAssets(); });
    BP.on('doc', () => { P.renderPages(); P.renderLayers(); P.renderAssets(); P.renderInspector(); });
  };
})();
