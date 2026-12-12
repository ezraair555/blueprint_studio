/* Blueprint Studio — contextual text formatting toolbar */
(function () {
  'use strict';
  const BP = window.BP;
  const U = BP.util;
  const T = BP.tokens;
  const TB = (BP.textbar = {});

  let root = null;
  let current = null;
  let themeId = null;

  const TEXT_TYPES = ['text', 'rect', 'ellipse', 'note'];
  const FONT_OPTIONS = [
    ['token:heading', 'Theme heading'],
    ['token:body', 'Theme body'],
    ['token:mono', 'Theme mono'],
    ['Segoe UI', 'Segoe UI'],
    ['Calibri', 'Calibri'],
    ['Century New Gothic', 'Century New Gothic'],
    ['Arial', 'Arial'],
    ['Georgia', 'Georgia'],
    ['Times New Roman', 'Times New Roman'],
    ['Consolas', 'Consolas']
  ];

  function selectedNode() {
    const S = BP.state;
    if (!S || S.ui.ws !== 'design' || S.ui.selection.length !== 1) return null;
    const n = BP.node(S.ui.selection[0]);
    if (!n || !TEXT_TYPES.includes(n.type) || n.locked || n.visible === false) return null;
    return n;
  }

  function build() {
    const stage = document.getElementById('stage');
    if (!stage) return;
    root = document.createElement('div');
    root.id = 'text-toolbar';
    root.className = 'text-toolbar hidden';
    root.setAttribute('role', 'toolbar');
    root.setAttribute('aria-label', 'Text formatting');
    root.innerHTML = `
      <span class="tt-label">Text</span>
      <select class="tt-font" id="tt-font" title="Font family"></select>
      <input class="tt-size" id="tt-size" type="number" min="8" max="200" step="1" title="Font size (px)" />
      <span class="tt-sep"></span>
      <button class="tt-btn" id="tt-bold" data-tt="bold" title="Bold"><b>B</b></button>
      <button class="tt-btn" id="tt-italic" data-tt="italic" title="Italic"><i>I</i></button>
      <button class="tt-btn" id="tt-underline" data-tt="underline" title="Underline"><u>U</u></button>
      <span class="tt-sep"></span>
      <button class="tt-btn" data-align="left" title="Align left">${BP.icon('text-left', true)}</button>
      <button class="tt-btn" data-align="center" title="Align center">${BP.icon('text-center', true)}</button>
      <button class="tt-btn" data-align="right" title="Align right">${BP.icon('text-right', true)}</button>`;
    stage.appendChild(root);

    // Keep buttons from stealing focus from an active contenteditable editor.
    root.addEventListener('pointerdown', (e) => {
      if (e.target.closest('button')) e.preventDefault();
    });
    root.addEventListener('click', onClick);
    root.addEventListener('change', onChange);
    themeId = null;
  }

  function syncFont(n, ts) {
    const sel = root.querySelector('#tt-font');
    if (!sel) return;
    const value = n.fontFamily || '';
    const known = FONT_OPTIONS.some(([v]) => v === value) || value === '';
    if (!known) {
      const opt = document.createElement('option');
      opt.value = value;
      opt.textContent = value;
      sel.appendChild(opt);
    }
    sel.options[0].textContent = `From style (${ts.family})`;
    sel.value = value;
  }

  function sync(n) {
    const ts = T.text(n);
    syncFont(n, ts);
    const size = root.querySelector('#tt-size');
    if (size) size.value = Math.round(ts.size);
    const setActive = (selector, active) => {
      const el = root.querySelector(selector);
      if (el) el.classList.toggle('active', !!active);
    };
    setActive('#tt-bold', Number(ts.weight) >= 600);
    setActive('#tt-italic', !!n.italic);
    setActive('#tt-underline', !!n.underline);
    root.querySelectorAll('[data-align]').forEach(b => {
      b.classList.toggle('active', (n.align || 'left') === b.dataset.align);
    });
  }

  function position(n) {
    const stage = document.getElementById('stage');
    const world = document.getElementById('world');
    if (!stage || !world) return;
    const dom = world.querySelector(`[data-id="${CSS.escape(n.id)}"]`);
    if (!dom) {
      root.classList.add('hidden');
      return;
    }
    const sr = stage.getBoundingClientRect();
    const nr = dom.getBoundingClientRect();
    const gap = 8;
    let left = nr.left - sr.left + Math.min(0, (nr.width - root.offsetWidth) / 2);
    let top = nr.top - sr.top - root.offsetHeight - gap;
    if (top < gap) top = nr.bottom - sr.top + gap;
    left = Math.max(gap, Math.min(left, sr.width - root.offsetWidth - gap));
    top = Math.max(gap, Math.min(top, sr.height - root.offsetHeight - gap));
    root.style.left = left + 'px';
    root.style.top = top + 'px';
  }

  function rebuildFontOptions() {
    const theme = T.theme();
    const sel = root.querySelector('#tt-font');
    sel.innerHTML = `<option value="">From style</option>` + FONT_OPTIONS.map(([value, label]) => {
      const text = value.startsWith('token:') ? `${label} (${theme.fonts[value.slice(6)] || label})` : label;
      return `<option value="${U.esc(value)}">${U.esc(text)}</option>`;
    }).join('');
    themeId = theme.id;
  }

  TB.update = function () {
    if (!root) build();
    if (!root) return;
    const n = selectedNode();
    if (!n) {
      current = null;
      root.classList.add('hidden');
      return;
    }
    if (themeId !== T.theme().id) rebuildFontOptions();
    if (current !== n) {
      current = n;
      root.classList.remove('hidden');
    }
    root.classList.remove('hidden');
    sync(n);
    position(n);
  };

  function apply(fn) {
    // Commit an active inline edit before restyling so the text and style cannot diverge.
    const editor = document.querySelector('.tx[contenteditable="true"]');
    if (editor) editor.blur();
    const n = selectedNode();
    if (!n) return;
    fn(n);
    BP.render.world();
    if (BP.panels && BP.panels.renderInspector) BP.panels.renderInspector();
    BP.commit('Format text');
    TB.update();
  }

  function onClick(e) {
    const btn = e.target.closest('[data-tt], [data-align]');
    if (!btn) return;
    if (btn.dataset.align) {
      apply(n => { n.align = btn.dataset.align; });
      return;
    }
    const action = btn.dataset.tt;
    if (action === 'italic') apply(n => { n.italic = !n.italic; });
    else if (action === 'underline') apply(n => { n.underline = !n.underline; });
    else if (action === 'bold') apply(n => { n.fontWeight = Number(T.text(n).weight) >= 600 ? 400 : 700; });
  }

  function onChange(e) {
    if (e.target.id === 'tt-font') {
      apply(n => { n.fontFamily = e.target.value || null; });
    } else if (e.target.id === 'tt-size') {
      const value = U.clamp(Number(e.target.value) || 0, 8, 200);
      e.target.value = Math.round(value);
      apply(n => { n.fontSize = value; });
    }
  }

  // Rebuild font options once the theme is available, then react to document changes.
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => { build(); rebuildFontOptions(); TB.update(); }, { once: true });
  } else {
    build();
    rebuildFontOptions();
    TB.update();
  }

  BP.on('selection', TB.update);
  BP.on('layers', TB.update);
  BP.on('doc', () => { themeId = null; TB.update(); });
  window.addEventListener('resize', TB.update);
})();
