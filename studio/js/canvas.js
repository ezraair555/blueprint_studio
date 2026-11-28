/* Blueprint Studio — Figma-style Interactive Canvas Controller */
(function () {
  'use strict';
  const BP = window.BP;
  const U = BP.util;
  const C = (BP.canvas = {});

  let clipboard = [];
  let spaceDown = false;
  let editingId = null;

  const TOOLS = [
    { id: 'select', icon: 'pointer', title: 'Move / Select (V)' },
    { id: 'hand', icon: 'hand', title: 'Hand / Pan (H or Space)' },
    'sep',
    { id: 'frame', icon: 'frame', title: 'Frame / Artboard (F)' },
    { id: 'rect', icon: 'square', title: 'Rectangle (R)' },
    { id: 'ellipse', icon: 'circle', title: 'Ellipse (O)' },
    { id: 'line', icon: 'line', title: 'Line (L)' },
    { id: 'arrow', icon: 'arrow', title: 'Arrow (Shift+L)' },
    { id: 'text', icon: 'type', title: 'Text (T)' },
    { id: 'image', icon: 'image', title: 'Image (I)' },
    { id: 'icon', icon: 'star', title: 'Icon (J)' },
    'sep',
    { id: 'kpi', icon: 'kpi', title: 'KPI Card (K)' },
    { id: 'chart', icon: 'chart', title: 'Chart (C)' },
    { id: 'table', icon: 'table', title: 'Table (G)' },
    { id: 'note', icon: 'note', title: 'Designer / AI Note (N)' }
  ];

  C.setTool = function (tool) {
    BP.state.ui.tool = tool;
    C.renderToolbar();
    const vp = document.getElementById('viewport');
    if (!vp) return;
    vp.classList.toggle('tool-hand', tool === 'hand');
    vp.classList.toggle('tool-draw', tool !== 'select' && tool !== 'hand');
    const hint = document.getElementById('canvas-hint');
    if (hint) {
      hint.textContent = tool === 'select'
        ? 'Drag to move · Space+drag to pan · Ctrl+wheel to zoom · Double-click text to edit'
        : tool === 'hand'
        ? 'Drag to pan canvas · Press V to return to Select'
        : `Click or drag on canvas to draw ${tool} · Esc to cancel`;
    }
  };

  C.renderToolbar = function () {
    const tb = document.getElementById('toolbar');
    if (!tb) return;
    const cur = BP.state.ui.tool;
    tb.innerHTML = TOOLS.map(t => {
      if (t === 'sep') return '<div class="sep"></div>';
      return `<button class="tb${cur === t.id ? ' active' : ''}" data-tool="${t.id}" title="${U.esc(t.title)}">${BP.icon(t.icon)}</button>`;
    }).join('');
    tb.querySelectorAll('[data-tool]').forEach(b => b.addEventListener('click', () => C.setTool(b.dataset.tool)));
  };

  // ---------------------------------------------------------------- coords & view
  function viewportRect() { return document.getElementById('viewport').getBoundingClientRect(); }
  C.toWorld = function (clientX, clientY) {
    const r = viewportRect();
    return {
      x: (clientX - r.left - BP.state.ui.panX) / BP.state.ui.zoom,
      y: (clientY - r.top - BP.state.ui.panY) / BP.state.ui.zoom
    };
  };

  C.setZoom = function (z, pivotClientX, pivotClientY) {
    const ui = BP.state.ui;
    const oldZ = ui.zoom;
    const newZ = U.clamp(Math.round(z * 100) / 100, 0.1, 4);
    const r = viewportRect();
    const px = pivotClientX != null ? pivotClientX - r.left : r.width / 2;
    const py = pivotClientY != null ? pivotClientY - r.top : r.height / 2;
    ui.panX = px - ((px - ui.panX) / oldZ) * newZ;
    ui.panY = py - ((py - ui.panY) / oldZ) * newZ;
    ui.zoom = newZ;
    C.updateZoomReadout();
    BP.render.world();
  };

  C.updateZoomReadout = function () {
    const el = document.getElementById('zoom-val');
    if (el) el.textContent = Math.round(BP.state.ui.zoom * 100) + '%';
  };

  C.fit = function (nodes) {
    const list = nodes && nodes.length ? nodes : BP.page().nodes;
    const r = viewportRect();
    if (!r.width || !r.height) return;
    if (!list.length) { BP.state.ui.zoom = 0.75; BP.state.ui.panX = 80; BP.state.ui.panY = 80; C.updateZoomReadout(); BP.render.world(); return; }
    let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
    list.forEach(n => { const b = BP.abs(n); x1 = Math.min(x1, b.x); y1 = Math.min(y1, b.y); x2 = Math.max(x2, b.x + b.w); y2 = Math.max(y2, b.y + b.h); });
    const pad = 70;
    const bw = Math.max(100, x2 - x1), bh = Math.max(100, y2 - y1);
    const z = U.clamp(Math.min((r.width - pad * 2) / bw, (r.height - pad * 2) / bh), 0.15, 1.5);
    BP.state.ui.zoom = Math.round(z * 100) / 100;
    BP.state.ui.panX = (r.width - bw * BP.state.ui.zoom) / 2 - x1 * BP.state.ui.zoom;
    BP.state.ui.panY = (r.height - bh * BP.state.ui.zoom) / 2 - y1 * BP.state.ui.zoom;
    C.updateZoomReadout();
    BP.render.world();
  };

  C.select = function (ids) {
    BP.state.ui.selection = Array.from(new Set((ids || []).filter(id => BP.node(id))));
    BP.render.overlay();
    BP.emit('selection');
  };

  // ---------------------------------------------------------------- hit testing & snapping
  function frameAt(wx, wy, ignoreId) {
    const frames = BP.page().nodes.filter(n => n.type === 'frame' && n.visible !== false && n.id !== ignoreId);
    for (let i = frames.length - 1; i >= 0; i--) {
      const f = frames[i];
      if (wx >= f.x && wx <= f.x + f.w && wy >= f.y && wy <= f.y + f.h) return f;
    }
    return null;
  }

  function findTargetId(domEl) {
    const lbl = domEl.closest('[data-frame-label]');
    if (lbl) return lbl.dataset.frameLabel;
    let el = domEl.closest('[data-id]');
    if (!el) return null;
    let id = el.dataset.id;
    // Bubble to top-level group unless we have entered it
    let r = BP.find(id);
    while (r && r.parent && r.parent.type === 'group' && BP.state.ui.enteredGroup !== r.parent.id) {
      id = r.parent.id;
      r = BP.find(id);
    }
    return id;
  }

  function collectSnapTargets(movingIds) {
    const set = new Set(movingIds);
    const targets = [];
    const first = BP.find(movingIds[0]);
    const frame = first && first.frame;
    if (frame) {
      targets.push({ x: frame.x, y: frame.y, w: frame.w, h: frame.h });
      (frame.children || []).forEach(c => { if (!set.has(c.id) && c.visible !== false) targets.push(BP.abs(c)); });
    } else {
      BP.page().nodes.forEach(n => { if (!set.has(n.id) && n.visible !== false) targets.push(BP.abs(n)); });
    }
    return targets;
  }

  function snapDelta(box, targets) {
    if (!BP.state.ui.snap) return { dx: 0, dy: 0, guides: [] };
    const thr = 6 / BP.state.ui.zoom;
    let bestDx = null, bestDistX = thr, gx = null;
    let bestDy = null, bestDistY = thr, gy = null;
    const bx = [box.x, box.x + box.w / 2, box.x + box.w];
    const by = [box.y, box.y + box.h / 2, box.y + box.h];
    for (const t of targets) {
      const tx = [t.x, t.x + t.w / 2, t.x + t.w];
      const ty = [t.y, t.y + t.h / 2, t.y + t.h];
      for (const a of bx) for (const b of tx) {
        const d = Math.abs(b - a);
        if (d < bestDistX) { bestDistX = d; bestDx = b - a; gx = { dir: 'v', pos: b, from: Math.min(box.y, t.y) - 16, to: Math.max(box.y + box.h, t.y + t.h) + 16 }; }
      }
      for (const a of by) for (const b of ty) {
        const d = Math.abs(b - a);
        if (d < bestDistY) { bestDistY = d; bestDy = b - a; gy = { dir: 'h', pos: b, from: Math.min(box.x, t.x) - 16, to: Math.max(box.x + box.w, t.x + t.w) + 16 }; }
      }
    }
    const guides = [];
    if (gx) guides.push(gx);
    if (gy) guides.push(gy);
    return { dx: bestDx || 0, dy: bestDy || 0, guides };
  }

  function moveNodeBy(n, dx, dy) {
    n.x = Math.round((n.x + dx) * 10) / 10;
    n.y = Math.round((n.y + dy) * 10) / 10;
    if (n.type === 'group' && n.children) n.children.forEach(c => moveNodeBy(c, dx, dy));
  }

  function scaleGroupChildren(g, oldB, newB) {
    const sx = oldB.w ? newB.w / oldB.w : 1;
    const sy = oldB.h ? newB.h / oldB.h : 1;
    const scaleOne = (c) => {
      c.x = Math.round((newB.x + (c.x - oldB.x) * sx) * 10) / 10;
      c.y = Math.round((newB.y + (c.y - oldB.y) * sy) * 10) / 10;
      c.w = Math.max(4, Math.round(c.w * sx * 10) / 10);
      c.h = Math.max(4, Math.round(c.h * sy * 10) / 10);
      if (c.type === 'group' && c.children) c.children.forEach(scaleOne);
    };
    (g.children || []).forEach(scaleOne);
  }

  // ---------------------------------------------------------------- operations
  C.deleteSelection = function () {
    const sel = BP.state.ui.selection;
    if (!sel.length) return;
    const delSet = new Set(sel);
    const prune = (list) => {
      for (let i = list.length - 1; i >= 0; i--) {
        if (delSet.has(list[i].id)) { list.splice(i, 1); continue; }
        if (list[i].children) { prune(list[i].children); if (list[i].type === 'group') BP.fitGroup(list[i]); }
      }
    };
    prune(BP.page().nodes);
    BP.reindex();
    C.select([]);
    BP.render.world();
    BP.commit('Delete');
    BP.emit('layers');
  };

  function reId(n) {
    const c = U.clone(n);
    const walk = (x) => { x.id = U.uid(x.type === 'frame' ? 'f' : 'n'); if (x.children) x.children.forEach(walk); };
    walk(c);
    return c;
  }

  C.copy = function () {
    const nodes = BP.state.ui.selection.map(id => BP.node(id)).filter(Boolean);
    if (!nodes.length) return;
    clipboard = nodes.map(n => ({ node: U.clone(n), frameId: (BP.find(n.id) && BP.find(n.id).frame) ? BP.find(n.id).frame.id : null }));
    BP.toast(`Copied ${nodes.length} item${nodes.length > 1 ? 's' : ''}`);
  };

  C.paste = function (offset) {
    if (!clipboard.length) return;
    offset = offset == null ? 24 : offset;
    const newIds = [];
    clipboard.forEach(item => {
      const copy = reId(item.node);
      if (copy.type === 'frame') {
        copy.x += copy.w + 80;
        copy.name += ' Copy';
        BP.page().nodes.push(copy);
      } else {
        moveNodeBy(copy, offset, offset);
        const f = item.frameId && BP.node(item.frameId);
        if (f && f.children) f.children.push(copy);
        else BP.page().nodes.push(copy);
      }
      newIds.push(copy.id);
    });
    BP.reindex();
    C.select(newIds);
    BP.render.world();
    BP.commit('Paste');
    BP.emit('layers');
  };

  C.duplicate = function () {
    if (!BP.state.ui.selection.length) return;
    C.copy();
    C.paste(24);
  };

  C.group = function () {
    const ids = BP.state.ui.selection;
    if (ids.length < 2) return;
    const recs = ids.map(id => BP.find(id)).filter(r => r && r.node.type !== 'frame');
    if (recs.length < 2) return;
    const parent = recs[0].parent;
    const list = recs[0].list;
    if (!recs.every(r => r.list === list)) { BP.toast('Select layers inside the same frame to group', true); return; }
    const set = new Set(recs.map(r => r.node.id));
    const ordered = list.filter(n => set.has(n.id));
    const insertAt = list.indexOf(ordered[0]);
    for (let i = list.length - 1; i >= 0; i--) if (set.has(list[i].id)) list.splice(i, 1);
    const g = { id: U.uid('g'), type: 'group', name: 'Group', x: 0, y: 0, w: 0, h: 0, opacity: 1, visible: true, locked: false, children: ordered };
    BP.fitGroup(g);
    list.splice(insertAt, 0, g);
    BP.reindex();
    C.select([g.id]);
    BP.render.world();
    BP.commit('Group');
    BP.emit('layers');
  };

  C.ungroup = function () {
    const ids = BP.state.ui.selection;
    const out = [];
    let changed = false;
    ids.forEach(id => {
      const r = BP.find(id);
      if (!r || r.node.type !== 'group') { out.push(id); return; }
      const idx = r.list.indexOf(r.node);
      r.list.splice(idx, 1, ...(r.node.children || []));
      (r.node.children || []).forEach(c => out.push(c.id));
      changed = true;
    });
    if (!changed) return;
    BP.state.ui.enteredGroup = null;
    BP.reindex();
    C.select(out);
    BP.render.world();
    BP.commit('Ungroup');
    BP.emit('layers');
  };

  C.createComponent = function () {
    const nodes = BP.state.ui.selection.map(id => BP.node(id)).filter(n => n && n.type !== 'frame');
    if (!nodes.length) { BP.toast('Select layer(s) to save as a component', true); return; }
    let x1 = Infinity, y1 = Infinity;
    nodes.forEach(n => { x1 = Math.min(x1, n.x); y1 = Math.min(y1, n.y); });
    const cloned = nodes.map(n => { const c = reId(n); moveNodeBy(c, -x1, -y1); return c; });
    const name = nodes.length === 1 ? nodes[0].name : 'Component ' + (BP.state.doc.components.length + 1);
    BP.state.doc.components.push({ id: U.uid('cmp'), name, nodes: cloned });
    BP.commit('Create component');
    BP.emit('assets');
    BP.toast(`Saved "${name}" to Assets`);
  };

  C.reorder = function (dir) {
    const ids = BP.state.ui.selection;
    if (!ids.length) return;
    ids.forEach(id => {
      const r = BP.find(id);
      if (!r) return;
      const idx = r.list.indexOf(r.node);
      if (dir === 'front') { r.list.splice(idx, 1); r.list.push(r.node); }
      else if (dir === 'back') { r.list.splice(idx, 1); r.list.unshift(r.node); }
      else if (dir === 'up' && idx < r.list.length - 1) { r.list.splice(idx, 1); r.list.splice(idx + 1, 0, r.node); }
      else if (dir === 'down' && idx > 0) { r.list.splice(idx, 1); r.list.splice(idx - 1, 0, r.node); }
    });
    BP.reindex(); BP.render.world(); BP.commit('Reorder'); BP.emit('layers');
  };

  C.align = function (how) {
    const nodes = BP.state.ui.selection.map(id => BP.node(id)).filter(n => n && !n.locked);
    if (!nodes.length) return;
    let ref;
    if (nodes.length === 1) {
      const r = BP.find(nodes[0].id);
      if (!r || !r.frame) return;
      ref = { x: 0, y: 0, w: r.frame.w, h: r.frame.h };
    } else {
      let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
      nodes.forEach(n => { x1 = Math.min(x1, n.x); y1 = Math.min(y1, n.y); x2 = Math.max(x2, n.x + n.w); y2 = Math.max(y2, n.y + n.h); });
      ref = { x: x1, y: y1, w: x2 - x1, h: y2 - y1 };
    }
    nodes.forEach(n => {
      let dx = 0, dy = 0;
      if (how === 'left') dx = ref.x - n.x;
      if (how === 'hcenter') dx = ref.x + (ref.w - n.w) / 2 - n.x;
      if (how === 'right') dx = ref.x + ref.w - n.w - n.x;
      if (how === 'top') dy = ref.y - n.y;
      if (how === 'vcenter') dy = ref.y + (ref.h - n.h) / 2 - n.y;
      if (how === 'bottom') dy = ref.y + ref.h - n.h - n.y;
      moveNodeBy(n, dx, dy);
      BP.fitAncestors(n.id);
    });
    BP.render.world(); BP.commit('Align'); BP.emit('selection');
  };

  C.distribute = function (axis) {
    const nodes = BP.state.ui.selection.map(id => BP.node(id)).filter(n => n && !n.locked);
    if (nodes.length < 3) return;
    if (axis === 'h') {
      nodes.sort((a, b) => a.x - b.x);
      const first = nodes[0], last = nodes[nodes.length - 1];
      const totalW = nodes.reduce((s, n) => s + n.w, 0);
      const gap = (last.x + last.w - first.x - totalW) / (nodes.length - 1);
      let cur = first.x;
      nodes.forEach(n => { moveNodeBy(n, cur - n.x, 0); cur += n.w + gap; });
    } else {
      nodes.sort((a, b) => a.y - b.y);
      const first = nodes[0], last = nodes[nodes.length - 1];
      const totalH = nodes.reduce((s, n) => s + n.h, 0);
      const gap = (last.y + last.h - first.y - totalH) / (nodes.length - 1);
      let cur = first.y;
      nodes.forEach(n => { moveNodeBy(n, 0, cur - n.y); cur += n.h + gap; });
    }
    BP.render.world(); BP.commit('Distribute'); BP.emit('selection');
  };

  C.addFrame = function (preset) {
    const frames = BP.page().nodes.filter(n => n.type === 'frame');
    let x = 0, y = 0;
    if (frames.length) {
      const last = frames[frames.length - 1];
      x = last.x + last.w + 100;
      y = last.y;
    }
    const p = BP.PRESETS[preset] || BP.PRESETS['slide-16x9'];
    const f = BP.nodes.frame(preset || 'slide-16x9', x, y, `${p.label} ${frames.length + 1}`);
    BP.page().nodes.push(f);
    BP.reindex();
    C.select([f.id]);
    BP.render.world();
    BP.commit('Add frame');
    BP.emit('layers');
    return f;
  };

  // ---------------------------------------------------------------- inline text edit
  function startTextEdit(id) {
    const n = BP.node(id);
    if (!n || !['text', 'rect', 'ellipse', 'note'].includes(n.type) || n.locked) return;
    const dom = document.querySelector(`#world [data-id="${CSS.escape(id)}"] .tx`);
    if (!dom) return;
    editingId = id;
    dom.contentEditable = 'true';
    dom.textContent = n.text || '';
    dom.focus();
    const sel = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(dom);
    sel.removeAllRanges(); sel.addRange(range);
    const finish = () => {
      if (editingId !== id) return;
      editingId = null;
      dom.contentEditable = 'false';
      n.text = dom.innerText.replace(/\r/g, '');
      BP.render.world();
      BP.commit('Edit text');
      BP.emit('selection');
    };
    dom.addEventListener('blur', finish, { once: true });
    dom.addEventListener('keydown', e => {
      if (e.key === 'Escape') { e.preventDefault(); dom.blur(); }
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); dom.blur(); }
      e.stopPropagation();
    });
  }

  // ---------------------------------------------------------------- pointer events
  C.init = function () {
    C.renderToolbar();
    const vp = document.getElementById('viewport');
    const stage = document.getElementById('stage');

    vp.addEventListener('wheel', e => {
      e.preventDefault();
      if (e.ctrlKey || e.metaKey) {
        const factor = Math.exp(-e.deltaY * 0.0022);
        C.setZoom(BP.state.ui.zoom * factor, e.clientX, e.clientY);
      } else {
        BP.state.ui.panX -= e.deltaX;
        BP.state.ui.panY -= e.deltaY;
        BP.render.world();
      }
    }, { passive: false });

    vp.addEventListener('pointermove', e => {
      if (e.buttons || BP.state.ui.tool !== 'select') return;
      const hid = findTargetId(e.target);
      BP.render.overlay({ hoverId: hid });
    });

    vp.addEventListener('dblclick', e => {
      const id = findTargetId(e.target);
      if (!id) return;
      const n = BP.node(id);
      if (!n) return;
      if (n.type === 'group') { BP.state.ui.enteredGroup = n.id; BP.toast('Entered group (Esc to exit)'); return; }
      if (['text', 'rect', 'ellipse', 'note'].includes(n.type)) startTextEdit(id);
      else if (n.type === 'table' || n.type === 'chart') BP.panels.openDataEditor(n);
    });

    vp.addEventListener('contextmenu', e => {
      e.preventDefault();
      const id = findTargetId(e.target);
      if (id && !BP.state.ui.selection.includes(id)) C.select([id]);
      const sel = BP.state.ui.selection;
      const n = sel.length === 1 ? BP.node(sel[0]) : null;
      BP.menu(e.clientX, e.clientY, [
        { label: 'Copy', icon: 'copy', kbd: 'Ctrl+C', disabled: !sel.length, action: C.copy },
        { label: 'Paste', icon: 'file', kbd: 'Ctrl+V', disabled: !clipboard.length, action: () => C.paste(24) },
        { label: 'Duplicate', icon: 'copy', kbd: 'Ctrl+D', disabled: !sel.length, action: C.duplicate },
        'sep',
        { label: 'Group selection', icon: 'group', kbd: 'Ctrl+G', disabled: sel.length < 2, action: C.group },
        { label: 'Ungroup', icon: 'group', kbd: 'Ctrl+Shift+G', disabled: !sel.some(i => BP.node(i) && BP.node(i).type === 'group'), action: C.ungroup },
        { label: 'Create component', icon: 'component', kbd: 'Ctrl+Alt+K', disabled: !sel.length || (n && n.type === 'frame'), action: C.createComponent },
        'sep',
        { label: 'Bring to front', icon: 'bring-front', kbd: ']', disabled: !sel.length, action: () => C.reorder('front') },
        { label: 'Send to back', icon: 'send-back', kbd: '[', disabled: !sel.length, action: () => C.reorder('back') },
        'sep',
        { label: n && n.locked ? 'Unlock' : 'Lock', icon: n && n.locked ? 'unlock' : 'lock', disabled: !sel.length, action: () => { sel.forEach(i => { const x = BP.node(i); if (x) x.locked = !x.locked; }); BP.render.world(); BP.commit('Lock'); BP.emit('layers'); } },
        { label: 'Delete', icon: 'trash', kbd: 'Del', disabled: !sel.length, action: C.deleteSelection }
      ]);
    });

    vp.addEventListener('pointerdown', e => {
      if (editingId) return;
      if (e.button === 2) return;
      stage.focus({ preventScroll: true });

      // Green binding badge: navigate to the matching Publish → Dataset card
      // instead of selecting or dragging the layer underneath it.
      if (e.target.closest('[data-bind-dataset]')) return;

      // 1. Pan (middle click, hand tool, or space held)
      if (e.button === 1 || BP.state.ui.tool === 'hand' || spaceDown) {
        vp.classList.add('panning');
        const sx = e.clientX, sy = e.clientY, ox = BP.state.ui.panX, oy = BP.state.ui.panY;
        const move = (ev) => { BP.state.ui.panX = ox + ev.clientX - sx; BP.state.ui.panY = oy + ev.clientY - sy; BP.render.world(); };
        const up = () => { vp.classList.remove('panning'); window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); };
        window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
        return;
      }

      // 2. Resize handle
      const handleEl = e.target.closest('[data-handle]');
      if (handleEl && BP.state.ui.selection.length) {
        const h = handleEl.dataset.handle;
        const nodes = BP.state.ui.selection.map(id => BP.node(id)).filter(n => n && !n.locked);
        if (!nodes.length) return;
        const start = C.toWorld(e.clientX, e.clientY);
        const orig = nodes.map(n => ({ n, x: n.x, y: n.y, w: n.w, h: n.h, abs: BP.abs(n), snap: n.type === 'group' ? U.clone(n) : null }));
        let gx1 = Infinity, gy1 = Infinity, gx2 = -Infinity, gy2 = -Infinity;
        orig.forEach(o => { gx1 = Math.min(gx1, o.abs.x); gy1 = Math.min(gy1, o.abs.y); gx2 = Math.max(gx2, o.abs.x + o.abs.w); gy2 = Math.max(gy2, o.abs.y + o.abs.h); });
        const gw = Math.max(1, gx2 - gx1), gh = Math.max(1, gy2 - gy1);
        const move = (ev) => {
          const cur = C.toWorld(ev.clientX, ev.clientY);
          let dx = cur.x - start.x, dy = cur.y - start.y;
          let nx1 = gx1, ny1 = gy1, nx2 = gx2, ny2 = gy2;
          if (h.includes('w')) nx1 = Math.min(gx2 - 4, gx1 + dx);
          if (h.includes('e')) nx2 = Math.max(gx1 + 4, gx2 + dx);
          if (h.includes('n')) ny1 = Math.min(gy2 - 4, gy1 + dy);
          if (h.includes('s')) ny2 = Math.max(gy1 + 4, gy2 + dy);
          if (ev.shiftKey && h.length === 2) {
            const ratio = gw / gh;
            const nw = nx2 - nx1, nh = ny2 - ny1;
            if (nw / nh > ratio) { const th = nw / ratio; if (h.includes('n')) ny1 = ny2 - th; else ny2 = ny1 + th; }
            else { const tw = nh * ratio; if (h.includes('w')) nx1 = nx2 - tw; else nx2 = nx1 + tw; }
          }
          const sx = (nx2 - nx1) / gw, sy = (ny2 - ny1) / gh;
          orig.forEach(o => {
            const nw = Math.max(o.n.type === 'line' ? 0 : 8, Math.round(o.w * sx));
            const nh = Math.max(o.n.type === 'line' ? 0 : 8, Math.round(o.h * sy));
            const ndx = (nx1 - gx1) + (o.abs.x - gx1) * (sx - 1);
            const ndy = (ny1 - gy1) + (o.abs.y - gy1) * (sy - 1);
            o.n.x = Math.round(o.x + ndx); o.n.y = Math.round(o.y + ndy); o.n.w = nw; o.n.h = nh;
            if (o.n.type === 'group' && o.snap) {
              o.n.children = U.clone(o.snap.children);
              scaleGroupChildren(o.n, { x: o.x, y: o.y, w: o.w, h: o.h }, { x: o.n.x, y: o.n.y, w: o.n.w, h: o.n.h });
            }
            BP.fitAncestors(o.n.id);
          });
          BP.render.world();
        };
        const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); BP.commit('Resize'); BP.emit('selection'); };
        window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
        return;
      }

      // 3. Drawing a new node/frame
      const tool = BP.state.ui.tool;
      if (tool !== 'select') {
        const start = C.toWorld(e.clientX, e.clientY);
        const parentFrame = tool === 'frame' ? null : frameAt(start.x, start.y);
        const lx = parentFrame ? start.x - parentFrame.x : start.x;
        const ly = parentFrame ? start.y - parentFrame.y : start.y;
        const created = tool === 'frame'
          ? BP.nodes.frame(BP.state.ui.framePreset, Math.round(start.x), Math.round(start.y))
          : BP.nodes.make(tool, Math.round(lx), Math.round(ly), 1, 1);
        const defW = tool === 'frame' ? created.w : BP.nodes.make(tool, 0, 0).w;
        const defH = tool === 'frame' ? created.h : BP.nodes.make(tool, 0, 0).h;
        if (tool === 'frame') { created.w = 1; created.h = 1; }
        (parentFrame ? parentFrame.children : BP.page().nodes).push(created);
        BP.reindex();
        C.select([created.id]);
        let dragged = false;
        const move = (ev) => {
          const cur = C.toWorld(ev.clientX, ev.clientY);
          const cx = parentFrame ? cur.x - parentFrame.x : cur.x;
          const cy = parentFrame ? cur.y - parentFrame.y : cur.y;
          if (Math.hypot(cx - lx, cy - ly) > 4) dragged = true;
          if (!dragged) return;
          if (created.type === 'line') {
            created.x = Math.round(Math.min(lx, cx)); created.y = Math.round(Math.min(ly, cy));
            created.w = Math.round(Math.abs(cx - lx)); created.h = Math.round(Math.abs(cy - ly));
            created.flipY = (cx - lx) * (cy - ly) < 0;
          } else {
            let w = Math.abs(cx - lx), h = Math.abs(cy - ly);
            if (ev.shiftKey) { const s = Math.max(w, h); w = h = s; }
            created.x = Math.round(cx < lx ? lx - w : lx);
            created.y = Math.round(cy < ly ? ly - h : ly);
            created.w = Math.max(12, Math.round(w)); created.h = Math.max(12, Math.round(h));
          }
          BP.render.world();
        };
        const up = () => {
          window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up);
          if (!dragged) { created.w = defW; created.h = defH; }
          C.setTool('select');
          BP.render.world(); BP.commit('Add ' + created.type); BP.emit('layers'); BP.emit('selection');
          if (created.type === 'icon') {
            BP.iconPng(created).then(src => {
              if (!src) return;
              created.src = src;
              BP.render.world(); BP.commit('Render icon');
            });
          }
          if (created.type === 'text') startTextEdit(created.id);
          if (created.type === 'image') BP.panels.pickImage(created);
        };
        window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
        return;
      }

      // 4. Select / drag / marquee
      const hitId = findTargetId(e.target);
      const hitRec = hitId ? BP.find(hitId) : null;
      // Clicking empty area inside a frame starts marquee (like Figma) unless user clicked the frame label
      const clickedFrameBody = hitRec && hitRec.node.type === 'frame' && !e.target.closest('[data-frame-label]');

      if (!hitId || clickedFrameBody) {
        BP.state.ui.enteredGroup = null;
        if (!e.shiftKey) C.select(clickedFrameBody && e.detail === 1 ? [] : []);
        const r = viewportRect();
        const sx = e.clientX - r.left, sy = e.clientY - r.top;
        const wStart = C.toWorld(e.clientX, e.clientY);
        let moved = false;
        const move = (ev) => {
          const cx = ev.clientX - r.left, cy = ev.clientY - r.top;
          if (Math.hypot(cx - sx, cy - sy) > 3) moved = true;
          const mx = Math.min(sx, cx), my = Math.min(sy, cy), mw = Math.abs(cx - sx), mh = Math.abs(cy - sy);
          const wCur = C.toWorld(ev.clientX, ev.clientY);
          const wx1 = Math.min(wStart.x, wCur.x), wy1 = Math.min(wStart.y, wCur.y), wx2 = Math.max(wStart.x, wCur.x), wy2 = Math.max(wStart.y, wCur.y);
          const hit = [];
          BP.page().nodes.forEach(top => {
            if (top.visible === false) return;
            if (top.type === 'frame') {
              (top.children || []).forEach(c => {
                if (c.visible === false) return;
                const b = BP.abs(c);
                if (b.x < wx2 && b.x + b.w > wx1 && b.y < wy2 && b.y + b.h > wy1) hit.push(c.id);
              });
            } else {
              const b = BP.abs(top);
              if (b.x < wx2 && b.x + b.w > wx1 && b.y < wy2 && b.y + b.h > wy1) hit.push(top.id);
            }
          });
          BP.state.ui.selection = hit;
          BP.render.overlay({ marquee: { x: mx, y: my, w: mw, h: mh } });
        };
        const up = () => {
          window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up);
          if (!moved && clickedFrameBody) C.select([hitId]);
          else C.select(BP.state.ui.selection);
        };
        window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
        return;
      }

      // Select hit node
      if (e.shiftKey) {
        const cur = BP.state.ui.selection.slice();
        const i = cur.indexOf(hitId);
        if (i >= 0) cur.splice(i, 1); else cur.push(hitId);
        C.select(cur);
      } else if (!BP.state.ui.selection.includes(hitId)) {
        C.select([hitId]);
      }

      // Drag selected nodes
      const moving = BP.state.ui.selection.map(id => BP.node(id)).filter(n => n && !n.locked);
      if (!moving.length) return;
      const startW = C.toWorld(e.clientX, e.clientY);
      const orig = moving.map(n => ({ n, x: n.x, y: n.y, abs: BP.abs(n), snap: n.type === 'group' ? U.clone(n) : null }));
      const targets = collectSnapTargets(moving.map(n => n.id));
      let dragged = false;
      const move = (ev) => {
        const curW = C.toWorld(ev.clientX, ev.clientY);
        let dx = curW.x - startW.x, dy = curW.y - startW.y;
        if (!dragged && Math.hypot(dx, dy) < 2 / BP.state.ui.zoom) return;
        dragged = true;
        if (ev.shiftKey) { if (Math.abs(dx) > Math.abs(dy)) dy = 0; else dx = 0; }
        // compute moving group bbox
        let bx1 = Infinity, by1 = Infinity, bx2 = -Infinity, by2 = -Infinity;
        orig.forEach(o => { bx1 = Math.min(bx1, o.abs.x + dx); by1 = Math.min(by1, o.abs.y + dy); bx2 = Math.max(bx2, o.abs.x + o.abs.w + dx); by2 = Math.max(by2, o.abs.y + o.abs.h + dy); });
        const sn = ev.altKey ? { dx: 0, dy: 0, guides: [] } : snapDelta({ x: bx1, y: by1, w: bx2 - bx1, h: by2 - by1 }, targets);
        const fdx = Math.round(dx + sn.dx), fdy = Math.round(dy + sn.dy);
        orig.forEach(o => {
          if (o.n.type === 'group' && o.snap) { o.n.x = o.x; o.n.y = o.y; o.n.children = U.clone(o.snap.children); moveNodeBy(o.n, fdx, fdy); }
          else { o.n.x = o.x + fdx; o.n.y = o.y + fdy; }
          BP.fitAncestors(o.n.id);
        });
        BP.render.world();
        BP.render.overlay({ guides: sn.guides });
      };
      const up = () => {
        window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up);
        if (!dragged) return;
        // Auto-reparent non-frame top-level/frame-child nodes if center enters another frame
        moving.forEach(n => {
          if (n.type === 'frame') return;
          const r = BP.find(n.id);
          if (!r || (r.parent && r.parent.type === 'group')) return;
          const b = BP.abs(n);
          const nf = frameAt(b.x + b.w / 2, b.y + b.h / 2);
          if (nf !== r.frame) {
            const idx = r.list.indexOf(n);
            if (idx >= 0) r.list.splice(idx, 1);
            const oldOx = r.frame ? r.frame.x : 0, oldOy = r.frame ? r.frame.y : 0;
            const newOx = nf ? nf.x : 0, newOy = nf ? nf.y : 0;
            moveNodeBy(n, oldOx - newOx, oldOy - newOy);
            (nf ? nf.children : BP.page().nodes).push(n);
          }
        });
        BP.reindex(); BP.render.world(); BP.commit('Move'); BP.emit('layers'); BP.emit('selection');
      };
      window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
    });

    vp.addEventListener('click', e => {
      const badge = e.target.closest('[data-bind-dataset]');
      if (!badge) return;
      e.preventDefault();
      e.stopPropagation();
      if (BP.app && BP.app.openDataset) BP.app.openDataset(badge.dataset.bindDataset);
    });

    // Zoom controls
    document.getElementById('btn-zoom-in').onclick = () => C.setZoom(BP.state.ui.zoom * 1.25);
    document.getElementById('btn-zoom-out').onclick = () => C.setZoom(BP.state.ui.zoom / 1.25);
    document.getElementById('zoom-val').onclick = (e) => {
      const r = e.currentTarget.getBoundingClientRect();
      BP.menu(r.left - 80, r.top - 220, [
        { label: 'Zoom to fit', kbd: 'Shift+1', action: () => C.fit() },
        { label: 'Zoom to selection', kbd: 'Shift+2', disabled: !BP.state.ui.selection.length, action: () => C.fit(BP.state.ui.selection.map(id => BP.node(id)).filter(Boolean)) },
        'sep',
        { label: '50%', action: () => C.setZoom(0.5) },
        { label: '100%', kbd: 'Shift+0', action: () => C.setZoom(1) },
        { label: '200%', action: () => C.setZoom(2) },
        'sep',
        { label: (BP.state.ui.showGrid ? '✓ ' : '') + 'Show frame grid', action: () => { BP.state.ui.showGrid = !BP.state.ui.showGrid; BP.render.world(); } },
        { label: (BP.state.ui.snap ? '✓ ' : '') + 'Snap to guides', action: () => { BP.state.ui.snap = !BP.state.ui.snap; } }
      ]);
    };

    // Keyboard shortcuts
    window.addEventListener('keydown', e => {
      if (e.code === 'Space' && !isTyping(e)) { spaceDown = true; vp.classList.add('tool-hand'); e.preventDefault(); }
      if (BP.state.ui.ws !== 'design' || isTyping(e) || editingId) return;
      const mod = e.ctrlKey || e.metaKey;
      const k = e.key.toLowerCase();
      if (mod && k === 'z') { e.preventDefault(); if (e.shiftKey) BP.redo(); else BP.undo(); return; }
      if (mod && k === 'y') { e.preventDefault(); BP.redo(); return; }
      if (mod && k === 'c') { e.preventDefault(); C.copy(); return; }
      if (mod && k === 'v') { e.preventDefault(); C.paste(24); return; }
      if (mod && k === 'd') { e.preventDefault(); C.duplicate(); return; }
      if (mod && k === 'g') { e.preventDefault(); if (e.shiftKey) C.ungroup(); else C.group(); return; }
      if (mod && e.altKey && k === 'k') { e.preventDefault(); C.createComponent(); return; }
      if (mod && k === 'a') { e.preventDefault(); C.select(BP.page().nodes.map(n => n.id)); return; }
      if (mod && (k === '=' || k === '+')) { e.preventDefault(); C.setZoom(BP.state.ui.zoom * 1.25); return; }
      if (mod && k === '-') { e.preventDefault(); C.setZoom(BP.state.ui.zoom / 1.25); return; }
      if (mod && k === '0') { e.preventDefault(); C.setZoom(1); return; }
      if (mod) return;

      if (e.shiftKey && e.key === '!') { C.fit(); return; }
      if (e.shiftKey && e.key === '@') { C.fit(BP.state.ui.selection.map(id => BP.node(id)).filter(Boolean)); return; }
      if (e.shiftKey && e.key === ')') { C.setZoom(1); return; }
      if (e.shiftKey && k === 'l') { C.setTool('arrow'); return; }

      const toolMap = { v: 'select', h: 'hand', f: 'frame', r: 'rect', o: 'ellipse', l: 'line', t: 'text', i: 'image', j: 'icon', k: 'kpi', c: 'chart', g: 'table', n: 'note' };
      if (toolMap[k]) { C.setTool(toolMap[k]); return; }
      if (k === 'escape') { C.setTool('select'); BP.state.ui.enteredGroup = null; C.select([]); return; }
      if (k === 'delete' || k === 'backspace') { e.preventDefault(); C.deleteSelection(); return; }
      if (k === ']') { C.reorder('front'); return; }
      if (k === '[') { C.reorder('back'); return; }
      if (['arrowleft', 'arrowright', 'arrowup', 'arrowdown'].includes(k) && BP.state.ui.selection.length) {
        e.preventDefault();
        const step = e.shiftKey ? 10 : 1;
        const dx = k === 'arrowleft' ? -step : k === 'arrowright' ? step : 0;
        const dy = k === 'arrowup' ? -step : k === 'arrowdown' ? step : 0;
        BP.state.ui.selection.forEach(id => { const n = BP.node(id); if (n && !n.locked) { moveNodeBy(n, dx, dy); BP.fitAncestors(id); } });
        BP.render.world(); BP.commit('Nudge'); BP.emit('selection');
      }
    });
    window.addEventListener('keyup', e => {
      if (e.code === 'Space') { spaceDown = false; if (BP.state.ui.tool !== 'hand') vp.classList.remove('tool-hand'); }
    });
  };

  function isTyping(e) {
    const t = e.target;
    return t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable);
  }
})();
