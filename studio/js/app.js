/* Blueprint Studio — Application Bootstrap, Topbar Menus & Workspace Router */
(function () {
  'use strict';
  const BP = window.BP;
  const U = BP.util;
  const A = (BP.app = {});

  const workspaces = ['workbench', 'design', 'flow', 'themes', 'blueprint', 'airflow'];
  let activeWorkspace = null;

  function isAirflowDisabled() {
    return Boolean(BP.state.engine && BP.state.engine.online && BP.state.engine.airflowEnabled === false);
  }

  function writeWorkspaceHash(replace) {
    // History stores only a destination, never a snapshot of the shared project.
    const page = activeWorkspace === 'design' ? BP.state.ui.pageId : null;
    const hash = '#ws-' + activeWorkspace + (page ? '/' + encodeURIComponent(page) : '');
    if (location.hash !== hash) {
      history[replace ? 'replaceState' : 'pushState'](history.state, '', hash);
    }
  }

  function restoreWorkspace() {
    const route = location.hash.match(/^#ws-([a-z]+)(?:\/([^/]+))?$/);
    let pageId;
    if (route && route[1] === 'design' && route[2]) {
      try { pageId = decodeURIComponent(route[2]); } catch (_) { /* stale or malformed link */ }
    }
    A.switchWorkspace(route ? route[1] : 'workbench', { pageId, replace: true });
  }

  function syncOptionalWorkspaces() {
    const disabled = isAirflowDisabled();
    const tab = document.querySelector('.ws-tab[data-ws="airflow"]');
    if (tab) tab.classList.toggle('hidden', disabled);
    if (disabled && activeWorkspace === 'airflow') {
      A.switchWorkspace('workbench', { replace: true });
    }
  }

  A.switchWorkspace = function (ws, { pageId, replace = false } = {}) {
    if (!workspaces.includes(ws) || (ws === 'airflow' && isAirflowDisabled())) {
      ws = 'workbench';
    }
    const changed = ws !== activeWorkspace;
    if (changed) {
      // Commit inputs that use change/blur before hiding their workspace.
      const focused = document.activeElement;
      if (activeWorkspace && focused?.closest('#ws-' + activeWorkspace)) focused.blur?.();
      activeWorkspace = ws;
      BP.state.ui.ws = ws;
      document.querySelectorAll('.ws-tab').forEach(b => {
        const current = b.dataset.ws === ws;
        b.classList.toggle('active', current);
        if (current) b.setAttribute('aria-current', 'page');
        else b.removeAttribute('aria-current');
      });
      workspaces.forEach(k => {
        const el = document.getElementById('ws-' + k);
        if (el) el.classList.toggle('hidden', k !== ws);
      });
    }
    const pageChanged = ws === 'design' && BP.panels.selectPage(pageId);
    writeWorkspaceHash(replace);
    // Both popstate and hashchange can fire on the same history traversal.
    if (!changed && !pageChanged) return;
    if (ws === 'workbench') { if (BP.workbench) BP.workbench.render(); }
    else if (ws === 'design' && !pageChanged) { BP.render.world(); BP.panels.renderInspector(); }
    else if (ws === 'flow') BP.flow.render();
    else if (ws === 'themes') BP.themes.render();
    else if (ws === 'blueprint') BP.blueprint.render();
    else if (ws === 'airflow') { if (BP.airflow) BP.airflow.open(); }
    if (BP.textbar && BP.textbar.update) BP.textbar.update();
  };

  A.openPage = function (pageId) {
    A.switchWorkspace('design', { pageId });
  };

  /** Open the Data Flow workspace and select the Publish → Dataset card for a binding. */
  A.openDataset = function (dataset) {
    if (!dataset) return false;
    const pipeline = BP.state.doc.pipeline || {};
    const target = (pipeline.nodes || []).find(n => n.op === 'dataset' && n.name === dataset);
    BP.state.ui.flowSel = target ? target.id : null;
    BP.state.ui.flowSelSet = target ? [target.id] : [];
    A.switchWorkspace('flow');
    if (!target) {
      BP.toast(`No Publish → Dataset card named “${dataset}”. Add one in Data Flow.`, true);
      return false;
    }
    if (BP.flow && BP.flow.focusNode) BP.flow.focusNode(target.id);
    BP.toast(`Data Flow → ${dataset}`);
    return true;
  };

  /** Jump from Design or Data Flow straight to a Workbench slot in the Binding Inspector. */
  A.openSlot = function (slotId) {
    if (!slotId) return false;
    A.switchWorkspace('workbench');
    if (BP.workbench && BP.workbench.selectSlot) {
      BP.workbench.selectSlot(slotId);
      return true;
    }
    return false;
  };

  /** Jump from a Data Flow dataset to a bound canvas layer, opening the Data tab. */
  A.openLayer = function (pageId, nodeId) {
    const page = BP.state.doc.pages.find(p => p.id === pageId);
    const hasLayer = nodes => nodes.some(n => n.id === nodeId || (n.children && hasLayer(n.children)));
    if (!page || !hasLayer(page.nodes)) {
      BP.toast('Bound layer not found on that page.', true);
      return false;
    }
    A.openPage(pageId);
    BP.state.ui.enteredGroup = null;
    BP.state.ui.selection = [nodeId];
    BP.state.ui.rightTab = 'data';
    document.querySelectorAll('[data-right-tab]').forEach(b => b.classList.toggle('active', b.dataset.rightTab === 'data'));
    BP.emit('selection');
    BP.canvas.fit([BP.node(nodeId)]);
    return true;
  };

  function updateHistoryBtns() {
    document.getElementById('btn-undo').disabled = BP.history.idx <= 0;
    document.getElementById('btn-redo').disabled = BP.history.idx >= BP.history.stack.length - 1;
  }

  function updateEnginePill() {
    const pill = document.getElementById('engine-pill');
    const eng = BP.state.engine;
    pill.classList.toggle('on', eng.online);
    pill.classList.toggle('off', !eng.online);
    pill.querySelector('.lbl').textContent = eng.online ? 'Engine online' : 'Engine offline';
  }

  let buildHideTimer = null;
  let buildCrawlTimer = null;
  let buildPct = 0;

  function renderBuildProgress(pct, label, isError) {
    const box = document.getElementById('build-progress');
    const fill = document.getElementById('build-progress-fill');
    const lbl = document.getElementById('build-progress-label');
    if (!box || !fill || !lbl) return;
    const clamped = Math.max(0, Math.min(100, Math.round(pct)));
    buildPct = clamped;
    box.classList.remove('hidden');
    box.classList.toggle('error', !!isError);
    box.setAttribute('aria-valuenow', String(clamped));
    fill.style.width = clamped + '%';
    if (label) lbl.textContent = label;
  }

  function clearBuildTimers() {
    if (buildHideTimer) { clearTimeout(buildHideTimer); buildHideTimer = null; }
    if (buildCrawlTimer) { clearInterval(buildCrawlTimer); buildCrawlTimer = null; }
  }

  BP.buildProgress = {
    start(label, initialPct = 10, maxAutoPct = 90) {
      clearBuildTimers();
      renderBuildProgress(initialPct, label || 'Building…', false);
      buildCrawlTimer = setInterval(() => {
        if (buildPct >= maxAutoPct) return;
        const step = Math.max(1, (maxAutoPct - buildPct) * 0.14);
        renderBuildProgress(Math.min(maxAutoPct, buildPct + step), null, false);
      }, 260);
    },
    update(pct, label) {
      renderBuildProgress(Math.max(buildPct, pct), label, false);
    },
    finish(label) {
      clearBuildTimers();
      renderBuildProgress(100, label || 'Build complete', false);
      buildHideTimer = setTimeout(() => {
        const box = document.getElementById('build-progress');
        if (box) box.classList.add('hidden');
      }, 900);
    },
    fail(label) {
      clearBuildTimers();
      renderBuildProgress(100, label || 'Build failed', true);
      buildHideTimer = setTimeout(() => {
        const box = document.getElementById('build-progress');
        if (box) {
          box.classList.add('hidden');
          box.classList.remove('error');
        }
      }, 1800);
    }
  };

  function applyUiTheme() {
    document.documentElement.classList.toggle('light', BP.state.ui.uiTheme === 'light');
  }

  function openServerProjectsModal() {
    if (!BP.requireEngine('Opening workspace projects')) return;
    BP.api('/api/projects').then(res => {
      const list = res.projects || [];
      BP.modal({
        title: 'Workspace Projects',
        body: list.length ? list.map(p => `
          <div class="row" style="padding:8px;border-bottom:1px solid var(--border)">
            <div class="grow"><b>${U.esc(p.name)}</b><div class="hint mono">${U.esc(p.slug)} · ${U.esc((p.updated || '').slice(0, 16))}</div></div>
            <button class="btn sm primary" data-open-slug="${U.esc(p.slug)}">Open</button>
          </div>`).join('') : '<div class="empty">No saved projects in workspace yet. Use File → Save to Workspace.</div>',
        onMount: (root) => {
          root.querySelectorAll('[data-open-slug]').forEach(b => b.onclick = async () => {
            try {
              const r = await BP.api('/api/projects/' + encodeURIComponent(b.dataset.openSlug));
              if (r.blueprint) { BP.setDoc(r.blueprint); BP.canvas.fit(); BP.toast('Opened ' + r.blueprint.meta.name); }
              BP.closeModal();
            } catch (e) { BP.toast(e.message, true); }
          });
        }
      });
    }).catch(e => BP.toast(e.message, true));
  }

  function openShortcutsModal() {
    const rows = [
      ['Select / Move', 'V'], ['Hand / Pan', 'H or Space+Drag'], ['Frame / Artboard', 'F'],
      ['Rectangle / Ellipse', 'R / O'], ['Line / Arrow', 'L / Shift+L'], ['Text / Image / Icon', 'T / I / J'],
      ['KPI / Chart / Table / Note', 'K / C / G / N'],
      ['Zoom in / out / 100%', 'Ctrl + / - / 0'], ['Zoom to fit / selection', 'Shift+1 / Shift+2'],
      ['Undo / Redo', 'Ctrl+Z / Ctrl+Shift+Z'], ['Copy / Paste / Duplicate', 'Ctrl+C / V / D'],
      ['Group / Ungroup', 'Ctrl+G / Ctrl+Shift+G'], ['Create Component', 'Ctrl+Alt+K'],
      ['Bring to front / Send to back', '] / ['], ['Nudge 1px / 10px', 'Arrows / Shift+Arrows'],
      ['Save to Project Folder', 'Ctrl+S'],
      ['Hard refresh Studio', 'Ctrl+Shift+B']
    ];
    BP.modal({
      title: 'Keyboard Shortcuts',
      body: `<div class="kbd-list">${rows.map(([a, b]) => `<span>${U.esc(a)}</span><kbd>${U.esc(b)}</kbd>`).join('')}</div>`
    });
  }

  function isTabularImportFile(name) {
    return /\.(csv|xlsx|xltx|xls)$/i.test(String(name || ''));
  }

  function appendImportedSourceNodes(pipeline, source, fileName) {
    pipeline.nodes = pipeline.nodes || [];
    pipeline.edges = pipeline.edges || [];
    const existingIds = new Set(pipeline.nodes.map(n => n.id));
    const existingNames = new Set(pipeline.nodes.map(n => n.name));
    const nextUid = (prefix) => {
      let id = U.uid(prefix);
      while (existingIds.has(id)) id = U.uid(prefix);
      existingIds.add(id);
      return id;
    };
    const nextName = (base) => {
      const clean = U.ident(base) || 'imported_data';
      if (!existingNames.has(clean)) { existingNames.add(clean); return clean; }
      let i = 2;
      while (existingNames.has(`${clean}_${i}`)) i += 1;
      const picked = `${clean}_${i}`;
      existingNames.add(picked);
      return picked;
    };

    const stem = String(fileName || 'imported').replace(/\.[^.]+$/, '');
    const extId = nextUid('p');
    const pubId = nextUid('p');
    const edgeId = U.uid('e');
    const extName = nextName(stem + '_source');
    const dsName = nextName(stem + '_file_data');
    const maxY = pipeline.nodes.reduce((m, n) => Math.max(m, Number(n.y || 0)), 0);
    const yPos = pipeline.nodes.length ? maxY + 140 : 80;
    const isExcel = source.kind === 'excel';

    pipeline.nodes.push({
      id: extId,
      kind: 'extract',
      op: isExcel ? 'excel' : 'csv',
      name: extName,
      x: 40,
      y: yPos,
      note: `Saved import source (${source.rows || 0} row(s))`,
      config: isExcel
        ? { path: source.path, sheet: 0 }
        : { path: source.path, delimiter: ',', header: true }
    });
    pipeline.nodes.push({
      id: pubId,
      kind: 'publish',
      op: 'dataset',
      name: dsName,
      x: 340,
      y: yPos,
      note: `Published from ${source.path}`,
      config: {}
    });
    pipeline.edges.push({ id: edgeId, from: extId, to: pubId });
    return { extractName: extName, datasetName: dsName };
  }

  function openImportReportModal(fileName, report, sourceInfo, dsInfo) {
    const lines = Array.isArray(report) ? report : [];
    const itemsHtml = lines.map(line => {
      const s = String(line || '');
      const isWarn = /warning|approximat|not preserved|skipped|truncated|no extractable/i.test(s);
      return `<li style="margin-bottom:6px;${isWarn ? 'color:var(--warn, #f79f1f)' : ''}">${U.esc(s)}</li>`;
    }).join('') || '<li class="muted">No report details returned.</li>';
    const srcHtml = sourceInfo ? `
      <div style="margin-bottom:12px;padding:10px;border-radius:8px;background:var(--panel-2);border:1px solid var(--border)">
        <div style="font-weight:600;margin-bottom:4px">Saved Data Flow Source</div>
        <div class="mono" style="font-size:11.5px">${U.esc(sourceInfo.path)}</div>
        <div class="hint" style="margin-top:4px">
          Kind: <b>${U.esc(sourceInfo.kind)}</b> · Rows: <b>${U.esc(String(sourceInfo.rows ?? 0))}</b>${dsInfo ? ` · Dataset: <code>${U.esc(dsInfo.datasetName)}</code>` : ''}
        </div>
      </div>` : '';
    const buttons = [];
    if (sourceInfo) {
      buttons.push({
        label: 'Open Data Flow',
        onClick: () => { A.switchWorkspace('flow'); }
      });
    }
    buttons.push({ label: 'Done', primary: true });
    BP.modal({
      title: `Import Report — ${fileName}`,
      body: `
        ${srcHtml}
        <div class="lbl" style="margin-bottom:6px">What was imported &amp; approximated</div>
        <ul style="margin:0;padding-left:18px;font-size:12.5px;line-height:1.5">${itemsHtml}</ul>
      `,
      buttons
    });
  }

  function openImportDocModal(preloadedFile) {
    if (!BP.requireEngine('Importing PDF, PPTX, DOCX, XLSX, CSV or HTML documents into the editable canvas')) return;
    let pickedFile = preloadedFile || null;
    BP.modal({
      title: 'Import File to Editable Canvas',
      body: `
        <div class="dropzone" id="imp-drop">
          <div style="margin:0 auto 6px;width:22px">${BP.icon('upload')}</div>
          <div id="imp-drop-lbl"><b>${pickedFile ? U.esc(pickedFile.name) : 'Drop a document here or click to browse'}</b></div>
          <div class="hint">.pptx · .potx · .docx · .dotx · .xlsx · .xltx · .xls · .csv · .html · .pdf · .fig · .svg</div>
        </div>
        <input type="file" id="imp-file-inp" accept=".pptx,.potx,.docx,.dotx,.xlsx,.xltx,.xls,.csv,.html,.htm,.pdf,.fig,.svg" class="hidden" />
        <div style="margin-top:12px">
          <div class="lbl" style="margin-bottom:4px">Import mode</div>
          <label class="check"><input type="radio" name="imp-mode" value="new" checked /> Start a new blueprint from this file</label>
          <label class="check"><input type="radio" name="imp-mode" value="append" /> Add imported page(s) to my current blueprint</label>
          <label class="check" style="margin-top:6px"><input type="checkbox" id="imp-theme" checked /> Also extract &amp; apply corporate theme (colors, fonts, THEME.md)</label>
          <label class="check${pickedFile && !isTabularImportFile(pickedFile.name) ? ' hidden' : ''}" id="imp-save-source-row" style="margin-top:6px"><input type="checkbox" id="imp-save-source" checked /> Also save as a Data Flow source (extract + publish dataset)</label>
        </div>
        <div class="hint" style="margin-top:8px">PDF, Office, and Figma URL imports also get a local source-reference render and fidelity report. References stay out of exports.</div>
        <div id="imp-status" class="hint" style="margin-top:10px"></div>`,
      onMount: (root) => {
        const dz = root.querySelector('#imp-drop');
        const fi = root.querySelector('#imp-file-inp');
        const lbl = root.querySelector('#imp-drop-lbl');
        const srcRow = root.querySelector('#imp-save-source-row');
        const syncTabular = (f) => {
          if (srcRow) srcRow.classList.toggle('hidden', !(f && isTabularImportFile(f.name)));
        };
        const setFile = (f) => {
          if (!f) return;
          pickedFile = f;
          lbl.innerHTML = `<b>${U.esc(f.name)}</b> <span class="muted">(${Math.max(1, Math.round(f.size / 1024))} KB)</span>`;
          syncTabular(f);
        };
        syncTabular(pickedFile);
        dz.onclick = () => fi.click();
        fi.onchange = () => { if (fi.files && fi.files[0]) setFile(fi.files[0]); };
        dz.ondragover = (e) => { e.preventDefault(); dz.classList.add('over'); };
        dz.ondragleave = () => dz.classList.remove('over');
        dz.ondrop = (e) => { e.preventDefault(); dz.classList.remove('over'); if (e.dataTransfer.files && e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]); };
      },
      buttons: [
        { label: 'Cancel' },
        {
          label: 'Import to Canvas', primary: true,
          onClick: (root) => {
            if (!pickedFile) { BP.toast('Choose a file first', true); return false; }
            const mode = root.querySelector('input[name="imp-mode"]:checked').value;
            const extractTheme = root.querySelector('#imp-theme').checked;
            const saveSourceEl = root.querySelector('#imp-save-source');
            const saveSource = isTabularImportFile(pickedFile.name) && !!(saveSourceEl && saveSourceEl.checked);
            const st = root.querySelector('#imp-status');
            st.textContent = `Importing ${pickedFile.name}…`;
            (async () => {
              try {
                const data = await U.fileToBase64(pickedFile);
                const res = await BP.api('/api/import', { name: pickedFile.name, data, extractTheme, saveSource });
                const imp = res.blueprint;
                let dsInfo = null;
                if (res.source) {
                  imp.pipeline = imp.pipeline || { engine: 'duckdb', nodes: [], edges: [] };
                  dsInfo = appendImportedSourceNodes(imp.pipeline, res.source, pickedFile.name);
                }
                if (mode === 'append' && BP.state.doc) {
                  (imp.pages || []).forEach(pg => BP.state.doc.pages.push(pg));
                  if (imp.pipeline && imp.pipeline.nodes && imp.pipeline.nodes.length) {
                    const existingNodes = BP.state.doc.pipeline.nodes || [];
                    const maxY = existingNodes.reduce((m, n) => Math.max(m, Number(n.y || 0)), 0);
                    const baseY = existingNodes.length ? maxY + 140 : 0;
                    imp.pipeline.nodes.forEach(n => { n.y = (n.y || 0) + baseY; BP.state.doc.pipeline.nodes.push(n); });
                    (imp.pipeline.edges || []).forEach(e => BP.state.doc.pipeline.edges.push(e));
                  }
                  if (extractTheme && imp.theme) BP.state.doc.theme = imp.theme;
                  BP.state.ui.pageId = imp.pages[0].id;
                  BP.reindex(); BP.commit('Import ' + pickedFile.name); BP.emit('doc');
                } else {
                  BP.setDoc(imp);
                }
                A.switchWorkspace('design');
                setTimeout(() => BP.canvas.fit(), 30);
                BP.closeModal();
                BP.toast((res.report && res.report[0]) || `Imported ${pickedFile.name}`);
                openImportReportModal(pickedFile.name, res.report || [], res.source || null, dsInfo);
              } catch (err) {
                st.textContent = 'Error: ' + err.message;
                BP.toast('Import failed: ' + err.message, true);
              }
            })();
            return false;
          }
        }
      ]
    });
  }

  function openFigmaUrlModal() {
    if (!BP.requireEngine('Importing a Figma design by URL')) return;
    BP.modal({
      title: 'Import from Figma URL',
      body: `
        <div class="field"><label>Figma file URL or key</label><input class="inp" id="figma-url" placeholder="https://www.figma.com/design/ABC123/My-File" /></div>
        <div class="field"><label>Personal access token</label><input class="inp" id="figma-token" type="password" placeholder="figd_…" autocomplete="off" /></div>
        <div class="hint">The token is sent only to your local Blueprint Studio engine to fetch this file. It is not saved in the blueprint or logged.</div>
        <div id="figma-status" class="hint" style="margin-top:10px"></div>`,
      buttons: [
        { label: 'Cancel' },
        {
          label: 'Import from Figma', primary: true,
          onClick: (root) => {
            const url = root.querySelector('#figma-url').value.trim();
            const token = root.querySelector('#figma-token').value.trim();
            const st = root.querySelector('#figma-status');
            if (!url || !token) { st.textContent = 'Enter both a Figma URL/key and a token.'; return false; }
            st.textContent = 'Fetching Figma file…';
            (async () => {
              try {
                const res = await BP.api('/api/import/figma-url', { url, token });
                BP.setDoc(res.blueprint);
                A.switchWorkspace('design');
                setTimeout(() => BP.canvas.fit(), 30);
                BP.closeModal();
                openImportReportModal('Figma URL', res.report || [], null, null);
              } catch (err) {
                st.textContent = 'Error: ' + err.message;
                BP.toast('Figma import failed: ' + err.message, true);
              }
            })();
            return false;
          }
        }
      ]
    });
  }

  /** Reload the Studio from disk, clearing browser caches and preserving the auth query. */
  A.hardReload = function () {
    const reload = () => {
      const url = new URL(window.location.href);
      url.searchParams.set('_bp_reload', String(Date.now()));
      window.location.replace(url.toString());
    };
    if (window.caches && caches.keys) {
      caches.keys()
        .then(keys => Promise.all(keys.map(key => caches.delete(key))))
        .catch(() => {})
        .then(reload);
    } else {
      reload();
    }
  };

  function initTopbar() {
    const nameInp = document.getElementById('project-name');
    const syncName = () => { nameInp.value = BP.state.doc.meta.name || 'Untitled Blueprint'; };
    nameInp.onchange = () => {
      BP.state.doc.meta.name = nameInp.value.trim() || 'Untitled Blueprint';
      BP.state.doc.meta.slug = U.slug(BP.state.doc.meta.name);
      BP.commit('Rename project');
    };
    BP.on('doc', syncName);
    syncName();

    document.querySelectorAll('.ws-tab').forEach(b => b.onclick = () => A.switchWorkspace(b.dataset.ws));
    document.getElementById('btn-undo').onclick = BP.undo;
    document.getElementById('btn-redo').onclick = BP.redo;
    document.getElementById('btn-shortcuts').onclick = openShortcutsModal;
    document.getElementById('btn-ui-theme').onclick = () => {
      BP.state.ui.uiTheme = BP.state.ui.uiTheme === 'dark' ? 'light' : 'dark';
      applyUiTheme(); BP.save();
    };
    document.getElementById('engine-pill').onclick = () => {
      BP.checkEngine().then(ok => BP.toast(ok ? 'Python engine connected' : 'Python engine offline', !ok));
    };
    document.getElementById('btn-quick-build').onclick = () => {
      A.switchWorkspace('blueprint');
      BP.blueprint.renderOutputs();
    };

    const openInp = document.getElementById('open-file-input');
    openInp.onchange = async () => {
      const f = openInp.files && openInp.files[0]; if (!f) return;
      try {
        const json = JSON.parse(await U.readAs(f, 'text'));
        BP.setDoc(json); BP.canvas.fit(); BP.toast('Opened ' + BP.state.doc.meta.name);
      } catch (e) { BP.toast('Invalid blueprint JSON: ' + e.message, true); }
      openInp.value = '';
    };

    document.getElementById('btn-import-doc').onclick = () => openImportDocModal();
    document.getElementById('btn-file-menu').onclick = (e) => {
      const r = e.currentTarget.getBoundingClientRect();
      BP.menu(r.left, r.bottom + 4, [
        { label: 'New blank blueprint', icon: 'file', action: () => { BP.setDoc(BP.newDoc('Untitled Blueprint')); BP.canvas.fit(); } },
        { label: 'Load starter demo (Workforce)', icon: 'sparkles', action: () => { BP.setDoc(BP.starterDoc()); BP.canvas.fit(); } },
        'sep',
        { label: 'Import PDF / PPTX / DOCX / XLSX / HTML / Figma…', icon: 'upload', action: () => openImportDocModal() },
        { label: 'Import from Figma URL…', icon: 'figma', action: () => openFigmaUrlModal() },
        { label: 'Open Project Folder…', icon: 'folder', action: () => BP.folders && BP.folders.openProjectFolder() },
        { label: 'Open Recent Project…', icon: 'clock', action: () => BP.folders && BP.folders.openRecentModal() },
        { label: 'Save to Project Folder', icon: 'save', kbd: 'Ctrl+S', action: () => BP.folders && BP.folders.saveToProjectFolder(false) },
        'sep',
        { label: 'Open .blueprint.json…', icon: 'folder', action: () => openInp.click() },
        { label: 'Open from Engine Workspace…', icon: 'database', action: openServerProjectsModal },
        { label: 'Save to Engine Workspace', icon: 'save', action: async () => {
          if (!BP.requireEngine('Saving to the workspace folder')) return;
          try { await BP.api('/api/projects', { blueprint: BP.state.doc }); BP.toast(`Saved ${BP.state.doc.meta.slug}.blueprint.json`); }
          catch (err) { BP.toast(err.message, true); }
        }},
        'sep',
        { label: 'Export .blueprint.json', icon: 'download', action: () => U.download(JSON.stringify(BP.state.doc, null, 2), `${BP.state.doc.meta.slug}.blueprint.json`, 'application/json') },
        { label: 'Export standalone .ZIP bundle', icon: 'download', action: () => BP.blueprint.downloadBundle() },
        { label: 'Download Outputs to Folder…', icon: 'folder', action: () => BP.blueprint && BP.blueprint.downloadOutputsToFolder() }
      ]);
    };

    document.getElementById('btn-edit-menu').onclick = (e) => {
      const r = e.currentTarget.getBoundingClientRect();
      const sel = BP.state.ui.selection;
      BP.menu(r.left, r.bottom + 4, [
        { label: 'Undo', icon: 'undo', kbd: 'Ctrl+Z', disabled: BP.history.idx <= 0, action: BP.undo },
        { label: 'Redo', icon: 'redo', kbd: 'Ctrl+Shift+Z', disabled: BP.history.idx >= BP.history.stack.length - 1, action: BP.redo },
        'sep',
        { label: 'Copy', icon: 'copy', kbd: 'Ctrl+C', disabled: !sel.length, action: BP.canvas.copy },
        { label: 'Paste', icon: 'file', kbd: 'Ctrl+V', action: () => BP.canvas.paste(24) },
        { label: 'Duplicate', icon: 'copy', kbd: 'Ctrl+D', disabled: !sel.length, action: BP.canvas.duplicate },
        'sep',
        { label: 'Group', icon: 'group', kbd: 'Ctrl+G', disabled: sel.length < 2, action: BP.canvas.group },
        { label: 'Ungroup', icon: 'group', kbd: 'Ctrl+Shift+G', disabled: !sel.length, action: BP.canvas.ungroup },
        { label: 'Create component', icon: 'component', kbd: 'Ctrl+Alt+K', disabled: !sel.length, action: BP.canvas.createComponent },
        'sep',
        { label: 'Delete', icon: 'trash', kbd: 'Del', disabled: !sel.length, action: BP.canvas.deleteSelection }
      ]);
    };

    window.addEventListener('keydown', e => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && String(e.key).toLowerCase() === 's') {
        e.preventDefault();
        if (BP.folders) BP.folders.saveToProjectFolder(false);
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && String(e.key).toLowerCase() === 'b') {
        e.preventDefault();
        A.hardReload();
        return;
      }
      const t = e.target;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) return;
      if (e.key === '?') openShortcutsModal();
    });
  }

  document.addEventListener('DOMContentLoaded', () => {
    BP.hydrateIcons();
    if (!BP.load()) BP.state.doc = BP.starterDoc();
    BP.state.ui.pageId = BP.state.ui.pageId && BP.state.doc.pages.some(p => p.id === BP.state.ui.pageId)
      ? BP.state.ui.pageId : BP.state.doc.pages[0].id;
    BP.reindex();
    applyUiTheme();

    BP.canvas.init();
    BP.panels.init();
    BP.flow.init();
    BP.themes.init();
    if (BP.workbench) BP.workbench.init();
    BP.blueprint.init();
    initTopbar();

    BP.on('history', updateHistoryBtns);
    const syncFolderPill = () => {
      const pill = document.getElementById('project-folder-pill');
      if (!pill) return;
      const pf = BP.state.projectFolder;
      const has = !!(pf && pf.name);
      pill.classList.toggle('hidden', !has);
      if (has) {
        const dc = (pf.dataFiles || []).length;
        pill.querySelector('.lbl').textContent = dc ? `${pf.name} (${dc})` : pf.name;
      }
    };
    const folderPill = document.getElementById('project-folder-pill');
    if (folderPill) folderPill.onclick = () => BP.folders && BP.folders.manageFolderModal();
    BP.on('projectFolder', syncFolderPill);
    syncFolderPill();
    BP.on('engine', () => {
      updateEnginePill();
      syncOptionalWorkspaces();
      if (BP.state.engine.online && BP.folders && !(BP.state.projectFolder && BP.state.projectFolder.handle)) {
        BP.folders.rescanDataFolder();
      }
    });
    BP.resetHistory();

    BP.panels.renderPages();
    BP.panels.renderLayers();
    BP.panels.renderInspector();
    // Undo, page deletion and opening another project can invalidate a page URL.
    BP.on('doc', () => {
      if (activeWorkspace === 'design') writeWorkspaceHash(true);
    });
    window.addEventListener('popstate', restoreWorkspace);
    window.addEventListener('hashchange', restoreWorkspace);
    restoreWorkspace();
    setTimeout(() => { if (activeWorkspace === 'design') BP.canvas.fit(); }, 30);

    // Allow dragging & dropping a PDF/PPTX/DOCX/XLSX/CSV/HTML file directly onto the Design stage
    const stage = document.getElementById('stage');
    if (stage) {
      stage.addEventListener('dragover', e => {
        if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) e.preventDefault();
      });
      stage.addEventListener('drop', e => {
        const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
        if (!f) return;
        if (/\.(pptx|potx|docx|dotx|xlsx|xltx|xls|csv|html|htm|pdf|fig|svg)$/i.test(f.name)) {
          e.preventDefault();
          openImportDocModal(f);
        }
      });
    }

    BP.checkEngine();
  });
})();
