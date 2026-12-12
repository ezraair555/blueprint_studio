/* Blueprint Studio — Local Project Folders (open, save, data/ sync, output/ & download-to-folder) */
(function () {
  'use strict';
  const BP = window.BP;
  const U = BP.util;
  const F = (BP.folders = {});

  const DB_NAME = 'bp_studio_folders';
  const STORE_NAME = 'recent_projects';
  const DATA_EXT_RE = /\.(csv|tsv|parquet|xlsx|xls|json|duckdb|db)$/i;

  function ensureState() {
    if (!BP.state.projectFolder) {
      BP.state.projectFolder = {
        name: '',
        handle: null,
        blueprintFileName: 'blueprint.json',
        dataFiles: [],
        hasDataDir: false,
        hasOutputDir: false,
        saveOutputsToFolder: true
      };
    }
    return BP.state.projectFolder;
  }

  F.supportsPicker = () => typeof window.showDirectoryPicker === 'function';

  // ---------------------------------------------------------------- IndexedDB recent handles
  function openDb() {
    return new Promise((resolve, reject) => {
      if (!window.indexedDB) { reject(new Error('IndexedDB unavailable')); return; }
      const req = indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(STORE_NAME)) {
          db.createObjectStore(STORE_NAME, { keyPath: 'id' });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error('Failed to open folder store'));
    });
  }

  async function saveRecentEntry(entry) {
    try {
      const db = await openDb();
      await new Promise((resolve, reject) => {
        const tx = db.transaction(STORE_NAME, 'readwrite');
        const store = tx.objectStore(STORE_NAME);
        store.put(entry);
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
      });
      const all = await F.listRecent();
      if (all.length > 12) {
        const drop = all.slice(12);
        const tx = db.transaction(STORE_NAME, 'readwrite');
        const store = tx.objectStore(STORE_NAME);
        drop.forEach(item => store.delete(item.id));
      }
    } catch (e) { /* non-fatal in private browsing */ }
  }

  F.listRecent = async function () {
    try {
      const db = await openDb();
      return await new Promise((resolve, reject) => {
        const tx = db.transaction(STORE_NAME, 'readonly');
        const req = tx.objectStore(STORE_NAME).getAll();
        req.onsuccess = () => {
          const items = (req.result || []).slice().sort((a, b) => String(b.updatedAt || '').localeCompare(String(a.updatedAt || '')));
          resolve(items);
        };
        req.onerror = () => reject(req.error);
      });
    } catch (e) {
      return [];
    }
  };

  F.removeRecent = async function (id) {
    try {
      const db = await openDb();
      await new Promise((resolve, reject) => {
        const tx = db.transaction(STORE_NAME, 'readwrite');
        tx.objectStore(STORE_NAME).delete(id);
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
      });
    } catch (e) { /* ignore */ }
  };

  F.ensurePermission = async function (handle, mode = 'readwrite') {
    if (!handle || typeof handle.queryPermission !== 'function') return true;
    const opts = { mode };
    if ((await handle.queryPermission(opts)) === 'granted') return true;
    return (await handle.requestPermission(opts)) === 'granted';
  };

  // ---------------------------------------------------------------- file helpers
  function arrayBufferToBase64(buf) {
    const bytes = new Uint8Array(buf);
    const chunk = 0x8000;
    let bin = '';
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(bin);
  }

  async function writeFileToDir(dirHandle, fileName, data) {
    const fh = await dirHandle.getFileHandle(fileName, { create: true });
    const writable = await fh.createWritable();
    await writable.write(data);
    await writable.close();
  }

  async function collectDataFilesFromHandle(dirHandle) {
    let dataDir = null;
    try {
      dataDir = await dirHandle.getDirectoryHandle('data');
    } catch (e) {
      return { hasDataDir: false, files: [] };
    }
    const collected = [];
    async function walk(handle, prefix) {
      for await (const [name, entry] of handle.entries()) {
        if (name.startsWith('.')) continue;
        const rel = prefix ? prefix + '/' + name : name;
        if (entry.kind === 'directory') {
          await walk(entry, rel);
        } else if (entry.kind === 'file' && DATA_EXT_RE.test(name)) {
          const file = await entry.getFile();
          collected.push({
            relPath: 'data/' + rel,
            subPath: rel,
            file
          });
        }
      }
    }
    await walk(dataDir, '');
    collected.sort((a, b) => a.relPath.localeCompare(b.relPath));
    return { hasDataDir: true, files: collected };
  }

  async function syncDataFilesToEngine(entries) {
    if (!BP.state.engine.online || !entries.length) {
      return entries.map(e => e.relPath);
    }
    const payloadFiles = [];
    for (const entry of entries) {
      const buf = await entry.file.arrayBuffer();
      payloadFiles.push({
        path: entry.subPath,
        data: arrayBufferToBase64(buf)
      });
    }
    const res = await BP.api('/api/project-folder/sync-data', { files: payloadFiles });
    return res.dataFiles || entries.map(e => e.relPath);
  }

  async function checkDirExists(dirHandle, name) {
    try {
      await dirHandle.getDirectoryHandle(name);
      return true;
    } catch (e) {
      return false;
    }
  }

  async function findBlueprintFile(dirHandle) {
    try {
      const fh = await dirHandle.getFileHandle('blueprint.json');
      return { name: 'blueprint.json', handle: fh };
    } catch (e) { /* check *.blueprint.json */ }

    const candidates = [];
    for await (const [name, entry] of dirHandle.entries()) {
      if (entry.kind === 'file' && name.toLowerCase().endsWith('.blueprint.json')) {
        candidates.push({ name, handle: entry });
      }
    }
    candidates.sort((a, b) => a.name.localeCompare(b.name));
    if (candidates.length === 1) return candidates[0];
    if (candidates.length > 1) {
      return await new Promise((resolve) => {
        BP.modal({
          title: 'Choose Blueprint File',
          body: '<div class="hint" style="margin-bottom:8px">Multiple blueprint files found in this folder:</div>' +
            candidates.map((c, idx) => `<div class="row" style="padding:6px 0;border-bottom:1px solid var(--border)">
              <span class="grow mono">${U.esc(c.name)}</span>
              <button class="btn sm primary" data-pick-bp="${idx}">Open</button>
            </div>`).join(''),
          buttons: [{ label: 'Cancel', onClick: () => resolve(null) }],
          onMount: (root) => {
            root.querySelectorAll('[data-pick-bp]').forEach(btn => btn.onclick = () => {
              const chosen = candidates[Number(btn.dataset.pickBp)];
              BP.closeModal();
              resolve(chosen);
            });
          }
        });
      });
    }
    return null;
  }

  async function attachFallbackFolderFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    const firstRel = files[0].webkitRelativePath || files[0].name;
    const folderName = firstRel.includes('/') ? firstRel.split('/')[0] : 'Project Folder';

    let bpFile = files.find(f => {
      const parts = (f.webkitRelativePath || f.name).split('/');
      return parts.length === 2 && parts[1] === 'blueprint.json';
    }) || files.find(f => {
      const parts = (f.webkitRelativePath || f.name).split('/');
      return parts.length === 2 && parts[1].toLowerCase().endsWith('.blueprint.json');
    });

    if (bpFile) {
      const parsed = JSON.parse(await bpFile.text());
      BP.setDoc(parsed);
      BP.canvas.fit();
    }

    const dataEntries = [];
    let hasDataDir = false;
    let hasOutputDir = false;
    for (const f of files) {
      const relParts = (f.webkitRelativePath || f.name).split('/').slice(1);
      if (!relParts.length) continue;
      if (relParts[0] === 'data') {
        hasDataDir = true;
        const sub = relParts.slice(1).join('/');
        if (sub && DATA_EXT_RE.test(sub)) {
          dataEntries.push({ relPath: 'data/' + sub, subPath: sub, file: f });
        }
      } else if (relParts[0] === 'output') {
        hasOutputDir = true;
      }
    }

    let syncedPaths = dataEntries.map(e => e.relPath);
    if (dataEntries.length && BP.state.engine.online) {
      try {
        syncedPaths = await syncDataFilesToEngine(dataEntries);
      } catch (e) {
        BP.toast('Data sync warning: ' + e.message, true);
      }
    }

    const pf = ensureState();
    pf.name = folderName;
    pf.handle = null;
    pf.blueprintFileName = bpFile ? bpFile.name : 'blueprint.json';
    pf.dataFiles = syncedPaths;
    pf.hasDataDir = hasDataDir;
    pf.hasOutputDir = hasOutputDir;
    BP.emit('projectFolder');
    BP.toast(`Opened folder "${folderName}" · ${syncedPaths.length} data file(s)`);
  }

  // ---------------------------------------------------------------- public actions
  F.openProjectFolder = async function (existingHandle) {
    if (!F.supportsPicker() && !existingHandle) {
      const inp = document.getElementById('open-folder-input');
      if (!inp) { BP.toast('Folder picker not supported in this browser', true); return; }
      inp.value = '';
      inp.onchange = async () => {
        try { await attachFallbackFolderFiles(inp.files); }
        catch (err) { BP.toast('Failed to open folder: ' + err.message, true); }
      };
      inp.click();
      return;
    }

    try {
      const dirHandle = existingHandle || await window.showDirectoryPicker({ mode: 'readwrite' });
      const granted = await F.ensurePermission(dirHandle, 'readwrite');
      if (!granted) {
        const readOnly = await F.ensurePermission(dirHandle, 'read');
        if (!readOnly) { BP.toast('Folder permission denied', true); return; }
      }

      const bpMatch = await findBlueprintFile(dirHandle);
      let loadedName = '';
      if (bpMatch) {
        const file = await bpMatch.handle.getFile();
        const json = JSON.parse(await file.text());
        BP.setDoc(json);
        BP.canvas.fit();
        loadedName = bpMatch.name;
      }

      const dataScan = await collectDataFilesFromHandle(dirHandle);
      let syncedPaths = dataScan.files.map(e => e.relPath);
      if (dataScan.files.length && BP.state.engine.online) {
        try {
          syncedPaths = await syncDataFilesToEngine(dataScan.files);
        } catch (e) {
          BP.toast('Data sync warning: ' + e.message, true);
        }
      }
      const hasOutputDir = await checkDirExists(dirHandle, 'output');

      const pf = ensureState();
      pf.name = dirHandle.name;
      pf.handle = dirHandle;
      pf.blueprintFileName = loadedName || 'blueprint.json';
      pf.dataFiles = syncedPaths;
      pf.hasDataDir = dataScan.hasDataDir;
      pf.hasOutputDir = hasOutputDir;

      const docMeta = (BP.state.doc && BP.state.doc.meta) || {};
      await saveRecentEntry({
        id: 'folder:' + dirHandle.name + ':' + (docMeta.slug || 'blueprint'),
        folderName: dirHandle.name,
        projectName: docMeta.name || dirHandle.name,
        slug: docMeta.slug || 'blueprint',
        blueprintFileName: pf.blueprintFileName,
        dataCount: syncedPaths.length,
        updatedAt: new Date().toISOString(),
        handle: dirHandle
      });

      BP.emit('projectFolder');
      const bpNote = loadedName ? `loaded ${loadedName}` : 'attached (Ctrl+S to save blueprint.json)';
      BP.toast(`Opened "${dirHandle.name}" (${bpNote}) · ${syncedPaths.length} data file(s)`);
    } catch (e) {
      if (e && e.name === 'AbortError') return;
      BP.toast('Open Project Folder failed: ' + e.message, true);
    }
  };

  F.saveToProjectFolder = async function (chooseNew) {
    if (!F.supportsPicker()) {
      const slug = (BP.state.doc && BP.state.doc.meta && BP.state.doc.meta.slug) || 'blueprint';
      U.download(JSON.stringify(BP.state.doc, null, 2), `${slug}.blueprint.json`, 'application/json');
      BP.toast('Downloaded blueprint JSON (browser lacks direct folder write)');
      return false;
    }

    const pf = ensureState();
    try {
      let dirHandle = (!chooseNew && pf.handle) ? pf.handle : null;
      if (!dirHandle) {
        dirHandle = await window.showDirectoryPicker({ mode: 'readwrite' });
      }
      const ok = await F.ensurePermission(dirHandle, 'readwrite');
      if (!ok) { BP.toast('Write permission denied for folder', true); return false; }

      BP.state.doc.meta.updated = new Date().toISOString();
      const targetName = pf.handle === dirHandle && pf.blueprintFileName ? pf.blueprintFileName : 'blueprint.json';
      await writeFileToDir(dirHandle, targetName, JSON.stringify(BP.state.doc, null, 2));

      const dataScan = await collectDataFilesFromHandle(dirHandle);
      let syncedPaths = dataScan.files.map(e => e.relPath);
      if (dataScan.files.length && BP.state.engine.online) {
        try {
          syncedPaths = await syncDataFilesToEngine(dataScan.files);
        } catch (e) { /* keep local list */ }
      }
      const hasOutputDir = await checkDirExists(dirHandle, 'output');

      pf.name = dirHandle.name;
      pf.handle = dirHandle;
      pf.blueprintFileName = targetName;
      pf.dataFiles = syncedPaths;
      pf.hasDataDir = dataScan.hasDataDir;
      pf.hasOutputDir = hasOutputDir;

      const docMeta = BP.state.doc.meta || {};
      await saveRecentEntry({
        id: 'folder:' + dirHandle.name + ':' + (docMeta.slug || 'blueprint'),
        folderName: dirHandle.name,
        projectName: docMeta.name || dirHandle.name,
        slug: docMeta.slug || 'blueprint',
        blueprintFileName: targetName,
        dataCount: syncedPaths.length,
        updatedAt: new Date().toISOString(),
        handle: dirHandle
      });

      BP.emit('projectFolder');
      BP.toast(`Saved ${targetName} to "${dirHandle.name}"`);
      return true;
    } catch (e) {
      if (e && e.name === 'AbortError') return false;
      BP.toast('Save to Project Folder failed: ' + e.message, true);
      return false;
    }
  };

  F.rescanDataFolder = async function () {
    const pf = ensureState();
    if (pf.handle) {
      try {
        const dataScan = await collectDataFilesFromHandle(pf.handle);
        let syncedPaths = dataScan.files.map(e => e.relPath);
        if (dataScan.files.length && BP.state.engine.online) {
          syncedPaths = await syncDataFilesToEngine(dataScan.files);
        }
        pf.hasDataDir = dataScan.hasDataDir;
        pf.dataFiles = syncedPaths;
        BP.emit('projectFolder');
        BP.toast(`Scanned data/: ${syncedPaths.length} workflow file(s)`);
        return syncedPaths;
      } catch (e) {
        BP.toast('Data folder scan failed: ' + e.message, true);
        return pf.dataFiles || [];
      }
    }
    if (BP.state.engine.online) {
      try {
        const res = await BP.api('/api/project-folder/data-files');
        pf.dataFiles = res.dataFiles || [];
        pf.hasDataDir = pf.dataFiles.length > 0;
        BP.emit('projectFolder');
        return pf.dataFiles;
      } catch (e) { /* ignore */ }
    }
    return pf.dataFiles || [];
  };

  async function fetchOutputBlob(output) {
    if (!output || !output.url) throw new Error('Output URL unavailable');
    const url = (BP.state.engine.base || '') + output.url;
    const res = await fetch(url, { credentials: 'same-origin' });
    if (!res.ok) throw new Error(`Failed to fetch ${output.file}: HTTP ${res.status}`);
    return await res.blob();
  }

  F.saveOutputsToProjectOutput = async function (outputs) {
    const pf = ensureState();
    const list = (outputs || []).filter(o => o && o.url && o.file);
    if (!pf.handle || !pf.saveOutputsToFolder || !list.length) return { saved: 0, files: [] };

    const ok = await F.ensurePermission(pf.handle, 'readwrite');
    if (!ok) throw new Error('Write permission denied for project folder');
    const outDir = await pf.handle.getDirectoryHandle('output', { create: true });
    const saved = [];
    for (const o of list) {
      const blob = await fetchOutputBlob(o);
      await writeFileToDir(outDir, o.file, blob);
      saved.push(o.file);
    }
    pf.hasOutputDir = true;
    BP.emit('projectFolder');
    return { saved: saved.length, files: saved, folderName: pf.name + '/output' };
  };

  F.downloadOutputsToFolder = async function (outputs, opts) {
    const options = opts || {};
    const list = (outputs || []).filter(o => o && o.url && o.file);
    if (!list.length) {
      BP.toast('Build outputs first before saving to a folder', true);
      return { saved: 0, files: [] };
    }
    if (!F.supportsPicker()) {
      list.forEach(o => {
        const a = document.createElement('a');
        a.href = (BP.state.engine.base || '') + o.url;
        a.download = o.file;
        a.click();
      });
      BP.toast(`Downloaded ${list.length} file(s) via browser downloads`);
      return { saved: list.length, files: list.map(o => o.file) };
    }

    try {
      const pf = ensureState();
      let targetDir = null;
      let destLabel = '';
      if (options.useProjectOutput && pf.handle) {
        const ok = await F.ensurePermission(pf.handle, 'readwrite');
        if (!ok) { BP.toast('Write permission denied for project folder', true); return { saved: 0, files: [] }; }
        targetDir = await pf.handle.getDirectoryHandle('output', { create: true });
        pf.hasOutputDir = true;
        destLabel = pf.name + '/output';
      } else {
        targetDir = await window.showDirectoryPicker({ mode: 'readwrite' });
        const ok = await F.ensurePermission(targetDir, 'readwrite');
        if (!ok) { BP.toast('Write permission denied for selected folder', true); return { saved: 0, files: [] }; }
        destLabel = targetDir.name;
      }

      if (BP.buildProgress) BP.buildProgress.start('Saving to folder…', 20, 90);
      const saved = [];
      for (let i = 0; i < list.length; i++) {
        const o = list[i];
        if (BP.buildProgress) BP.buildProgress.update(20 + Math.round(((i + 0.5) / list.length) * 70), `Saving ${o.file}…`);
        const blob = await fetchOutputBlob(o);
        await writeFileToDir(targetDir, o.file, blob);
        saved.push(o.file);
      }
      if (BP.buildProgress) BP.buildProgress.finish(`Saved ${saved.length} to ${destLabel}`);
      BP.emit('projectFolder');
      BP.toast(`Saved ${saved.length} file(s) to "${destLabel}"`);
      return { saved: saved.length, files: saved, folderName: destLabel };
    } catch (e) {
      if (e && e.name === 'AbortError') return { saved: 0, files: [] };
      if (BP.buildProgress) BP.buildProgress.fail('Folder save failed');
      BP.toast('Download to folder failed: ' + e.message, true);
      return { saved: 0, files: [] };
    }
  };

  F.downloadSingleToFolder = async function (output) {
    if (!output) return;
    return await F.downloadOutputsToFolder([output]);
  };

  F.downloadBundleToFolder = async function () {
    if (!BP.requireEngine('Packaging standalone .ZIP bundle')) return;
    const slug = (BP.state.doc && BP.state.doc.meta && BP.state.doc.meta.slug) || 'blueprint';
    const fileName = `${slug}_bundle.zip`;
    if (!F.supportsPicker()) {
      return await BP.blueprint.downloadBundle();
    }
    try {
      const targetDir = await window.showDirectoryPicker({ mode: 'readwrite' });
      const ok = await F.ensurePermission(targetDir, 'readwrite');
      if (!ok) { BP.toast('Write permission denied for selected folder', true); return; }
      if (BP.buildProgress) BP.buildProgress.start('Packaging .zip…', 15, 90);
      const blob = await BP.api('/api/bundle', { blueprint: BP.state.doc }, { blob: true });
      await writeFileToDir(targetDir, fileName, blob);
      if (BP.buildProgress) BP.buildProgress.finish(`Saved ${fileName}`);
      BP.toast(`Saved ${fileName} to "${targetDir.name}"`);
    } catch (e) {
      if (e && e.name === 'AbortError') return;
      if (BP.buildProgress) BP.buildProgress.fail('Bundle save failed');
      BP.toast('Save bundle to folder failed: ' + e.message, true);
    }
  };

  F.closeFolder = function () {
    const pf = ensureState();
    pf.name = '';
    pf.handle = null;
    pf.blueprintFileName = 'blueprint.json';
    pf.dataFiles = [];
    pf.hasDataDir = false;
    pf.hasOutputDir = false;
    BP.emit('projectFolder');
    BP.toast('Closed project folder');
  };

  F.openRecentModal = async function () {
    const recents = await F.listRecent();
    BP.modal({
      title: 'Open Recent Project',
      body: recents.length
        ? recents.map((item, idx) => `
          <div class="row" style="padding:8px 0;border-bottom:1px solid var(--border)">
            <div class="grow">
              <b>${U.esc(item.projectName || item.folderName)}</b>
              <div class="hint mono">${U.esc(item.folderName)}/${U.esc(item.blueprintFileName || 'blueprint.json')} · ${item.dataCount || 0} data file(s) · ${U.esc((item.updatedAt || '').slice(0, 16))}</div>
            </div>
            <button class="btn sm primary" data-recent-open="${idx}">Open</button>
            <button class="icon-btn" data-recent-del="${idx}" title="Remove from recent">${BP.icon('x', true)}</button>
          </div>`).join('')
        : '<div class="empty">No recent project folders yet. Click <b>Open Project Folder…</b> to choose one.</div>',
      buttons: [
        { label: 'Open Project Folder…', primary: !recents.length, onClick: () => F.openProjectFolder() },
        { label: 'Close' }
      ],
      onMount: (root) => {
        root.querySelectorAll('[data-recent-open]').forEach(btn => btn.onclick = async () => {
          const item = recents[Number(btn.dataset.recentOpen)];
          BP.closeModal();
          if (item && item.handle) await F.openProjectFolder(item.handle);
        });
        root.querySelectorAll('[data-recent-del]').forEach(btn => btn.onclick = async () => {
          const item = recents[Number(btn.dataset.recentDel)];
          if (item) await F.removeRecent(item.id);
          BP.closeModal();
          F.openRecentModal();
        });
      }
    });
  };

  F.manageFolderModal = function () {
    const pf = ensureState();
    const filesHtml = (pf.dataFiles || []).length
      ? pf.dataFiles.map(f => `<div class="mono" style="font-size:11px;padding:2px 0">${U.esc(f)}</div>`).join('')
      : '<div class="hint">No files found in <code>data/</code>.</div>';
    BP.modal({
      title: pf.name ? `Project Folder — ${pf.name}` : 'Project Folder',
      body: `
        <div class="grid2" style="margin-bottom:10px">
          <div><b>Folder:</b> <span class="mono">${U.esc(pf.name || 'None')}</span></div>
          <div><b>Blueprint:</b> <span class="mono">${U.esc(pf.blueprintFileName || 'blueprint.json')}</span></div>
          <div><b>Data dir:</b> <span class="mono">${pf.hasDataDir ? 'data/ (' + (pf.dataFiles || []).length + ' file(s))' : 'not found'}</span></div>
          <div><b>Output dir:</b> <span class="mono">${U.esc((pf.name || 'project') + '/output/')}</span></div>
        </div>
        <div class="field"><label>Discovered <code>data/</code> workflow files</label><div class="scroll" style="max-height:140px;padding:6px;background:var(--panel-2);border-radius:6px">${filesHtml}</div></div>
      `,
      buttons: [
        { label: 'Rescan data/', onClick: () => F.rescanDataFolder() },
        { label: 'Save (Ctrl+S)', primary: true, onClick: () => F.saveToProjectFolder(false) },
        { label: 'Switch Folder…', onClick: () => F.openProjectFolder() },
        { label: 'Close Folder', onClick: () => F.closeFolder() },
        { label: 'Done' }
      ]
    });
  };
})();
