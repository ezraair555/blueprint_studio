/* Blueprint Studio — Blueprint Spec, Parameters, Multi-Format Build & Bundle */
(function () {
  'use strict';
  const BP = window.BP;
  const U = BP.util;
  const B = (BP.blueprint = {});

  let files = {};
  let activeFile = 'BLUEPRINT.md';
  let viewMode = 'preview';
  let lastBuild = null;

  function fallbackBlueprintMd() {
    const d = BP.state.doc;
    const params = (d.params || []).map(p => `| \`${p.name}\` | ${p.type} | \`${p.default}\` | ${p.description || ''} |`).join('\n') || '| _none_ | — | — | — |';
    const pagesMd = d.pages.map(pg => {
      const frames = pg.nodes.filter(n => n.type === 'frame');
      return `### Page: ${pg.name}\n` + frames.map(f => {
        const rows = (f.children || []).map(c => `| \`${c.id}\` | ${c.type} | **${c.name}** | ${c.x},${c.y} ${c.w}×${c.h} | ${c.bind ? '`' + c.bind.dataset + '`' : '—'} | ${c.intent || c.text || '—'} |`).join('\n') || '| — | — | Empty frame | — | — | — |';
        return `#### Frame: ${f.name} (${f.role}, ${f.w}×${f.h})\n${f.notes ? `> Notes: ${f.notes}\n\n` : ''}| ID | Type | Name | Geometry | Binding | Intent / Content |\n| :--- | :--- | :--- | :--- | :--- | :--- |\n${rows}`;
      }).join('\n\n');
    }).join('\n\n');

    return `---
schema: "${d.schema}"
name: "${d.meta.name}"
slug: "${d.meta.slug}"
version: "${d.meta.version}"
theme: "${d.theme.name}"
---

# ${d.meta.name} — Blueprint Specification

## 1. Creative Brief
- **Idea:** ${d.brief.idea || '—'}
- **Audience:** ${d.brief.audience || '—'}
- **Tone:** ${d.brief.tone || '—'}
- **Theme:** ${d.theme.name} (see \`THEME.md\`)

## 2. Parameters
| Parameter | Type | Default | Description |
| :--- | :--- | :--- | :--- |
${params}

## 3. Design Architecture
${pagesMd}

## 4. ELT Data Pipeline
\`\`\`mermaid
${BP.flow.mermaid()}
\`\`\`

## 5. AI & Engineering Rules
${d.brief.aiRules || 'Follow THEME.md tokens and preserve layout geometry.'}
`;
  }

  B.generateFiles = async function () {
    const d = BP.state.doc;
    if (BP.state.engine.online) {
      try {
        const res = await BP.api('/api/generate', { blueprint: d });
        files = Object.assign({}, res.files || {}, { 'blueprint.json': JSON.stringify(d, null, 2) });
      } catch (e) {
        BP.toast('Generate error: ' + e.message, true);
        files = localFiles();
      }
    } else {
      files = localFiles();
    }
    if (!files[activeFile]) activeFile = Object.keys(files)[0];
    B.renderViewer();
  };

  function localFiles() {
    const d = BP.state.doc;
    return {
      'BLUEPRINT.md': fallbackBlueprintMd(),
      'THEME.md': BP.themes.fallbackMarkdown(d.theme),
      'pipeline.py': BP.flow.fallbackCode(),
      'blueprint.json': JSON.stringify(d, null, 2)
    };
  }

  B.renderOutputs = async function () {
    if (!BP.requireEngine('Rendering PDF, PPTX, DOCX, XLSX, HTML and Markdown outputs')) return;
    const d = BP.state.doc;
    const formats = Object.entries(d.outputs).filter(([, v]) => v && v.enabled).map(([k]) => k);
    if (!formats.length) { BP.toast('Enable at least one output format', true); return; }
    const runPipe = document.getElementById('bp-run-pipe') ? document.getElementById('bp-run-pipe').checked : true;
    const btn = document.getElementById('bp-btn-build');
    if (btn) btn.disabled = true;
    try {
      BP.toast('Building ' + formats.join(', ').toUpperCase() + '…');
      const res = await BP.api('/api/render', { blueprint: d, formats, runPipeline: runPipe, params: {} });
      lastBuild = res;
      B.renderLeft();
      BP.toast(`Built ${(res.outputs || []).length} output file(s)`);
    } catch (e) {
      BP.toast('Build failed: ' + e.message, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  };

  B.downloadBundle = async function () {
    if (!BP.requireEngine('Building the standalone Python + Markdown .ZIP bundle')) return;
    try {
      BP.toast('Packaging standalone .zip bundle…');
      const blob = await BP.api('/api/bundle', { blueprint: BP.state.doc }, { blob: true });
      U.download(blob, `${BP.state.doc.meta.slug || 'blueprint'}_bundle.zip`, 'application/zip');
      BP.toast('Downloaded standalone .zip bundle');
    } catch (e) {
      BP.toast('Bundle failed: ' + e.message, true);
    }
  };

  B.renderLeft = function () {
    const box = document.getElementById('bp-left');
    if (!box) return;
    const d = BP.state.doc;
    const caps = BP.state.engine.caps || {};
    const fmtMeta = [
      ['pdf', 'PDF (Exact Canvas)'],
      ['pptx', 'PowerPoint (.pptx)'],
      ['docx', 'Word (.docx)'],
      ['xlsx', 'Excel (.xlsx)'],
      ['html', 'HTML (Standalone)'],
      ['markdown', 'BLUEPRINT.md']
    ];
    const outsHtml = lastBuild && lastBuild.outputs ? `
      <div class="out-list" style="margin-top:10px">
        ${lastBuild.outputs.map(o => `<div class="out">
          <span class="badge">${U.esc(o.format)}</span>
          <a class="grow" href="${U.esc(BP.state.engine.base + o.url)}" target="_blank" download="${U.esc(o.file)}">${U.esc(o.file)}</a>
          <span class="muted mono">${Math.max(1, Math.round((o.bytes || 0) / 1024))} KB</span>
        </div>`).join('')}
      </div>
      ${lastBuild.log && lastBuild.log.length ? `<pre class="log" style="margin-top:8px">${U.esc(lastBuild.log.join('\n'))}</pre>` : ''}
    ` : '';

    box.innerHTML = `
      <div class="section">
        <div class="section-head"><span>Build Outputs</span></div>
        <div class="grid2" style="margin-bottom:8px">
          ${fmtMeta.map(([k, lbl]) => {
            const avail = !BP.state.engine.online || caps[k] !== false;
            return `<label class="check" title="${avail ? '' : 'Missing Python package'}"><input type="checkbox" data-bo="${k}" ${d.outputs[k] && d.outputs[k].enabled ? 'checked' : ''} /> ${lbl}</label>`;
          }).join('')}
        </div>
        <label class="check" style="margin-bottom:8px"><input type="checkbox" id="bp-run-pipe" checked /> Run ELT pipeline &amp; apply bindings</label>
        <div class="row">
          <button class="btn primary grow" id="bp-btn-build">${BP.icon('play', true)}Build Selected</button>
          <button class="btn" id="bp-btn-zip" title="Download standalone runnable .zip">${BP.icon('download', true)}.ZIP Bundle</button>
        </div>
        ${outsHtml}
      </div>

      <div class="section">
        <div class="section-head"><span>Parameters</span><button class="btn sm" id="bp-add-param">+ Param</button></div>
        <div class="hint" style="margin-bottom:8px">Reference as <code>{{name}}</code> in canvas text and <code>\${name}</code> in ELT nodes.</div>
        ${(d.params || []).map((p, i) => `<div class="param-row">
          <input class="inp mono" data-pn="${i}" value="${U.esc(p.name)}" placeholder="name" />
          <select class="inp" data-pt="${i}">${['string', 'number', 'date', 'bool'].map(t => `<option value="${t}" ${p.type === t ? 'selected' : ''}>${t}</option>`).join('')}</select>
          <input class="inp mono" data-pd="${i}" value="${U.esc(p.default)}" placeholder="default" />
          <button class="icon-btn" data-px="${i}">${BP.icon('x', true)}</button>
        </div>`).join('') || '<div class="hint">No parameters yet.</div>'}
      </div>

      <div class="section">
        <div class="section-head"><span>Project Brief &amp; AI Rules</span></div>
        <div class="grid2">
          <div class="field"><label>Version</label><input class="inp mono" id="bp-ver" value="${U.esc(d.meta.version)}" /></div>
          <div class="field"><label>Author</label><input class="inp" id="bp-auth" value="${U.esc(d.meta.author || '')}" /></div>
        </div>
        <div class="field"><label>Core idea</label><textarea class="inp" rows="3" id="bp-idea">${U.esc(d.brief.idea || '')}</textarea></div>
        <div class="field"><label>Target audience</label><input class="inp" id="bp-aud" value="${U.esc(d.brief.audience || '')}" /></div>
        <div class="field"><label>Visual tone</label><input class="inp" id="bp-tone" value="${U.esc(d.brief.tone || '')}" /></div>
        <div class="field"><label>AI / Developer rules</label><textarea class="inp mono" rows="4" id="bp-rules">${U.esc(d.brief.aiRules || '')}</textarea></div>
      </div>`;

    box.querySelectorAll('[data-bo]').forEach(el => el.onchange = () => { d.outputs[el.dataset.bo] = { enabled: el.checked }; BP.commit('Outputs'); });
    box.querySelector('#bp-btn-build').onclick = B.renderOutputs;
    box.querySelector('#bp-btn-zip').onclick = B.downloadBundle;
    box.querySelector('#bp-add-param').onclick = () => {
      d.params.push({ name: 'param_' + (d.params.length + 1), type: 'string', default: '', description: '' });
      BP.commit('Add parameter'); B.renderLeft(); B.generateFiles();
    };
    box.querySelectorAll('[data-pn]').forEach(el => el.onchange = () => { d.params[Number(el.dataset.pn)].name = U.ident(el.value); BP.commit('Param'); BP.render.world(); B.generateFiles(); });
    box.querySelectorAll('[data-pt]').forEach(el => el.onchange = () => { d.params[Number(el.dataset.pt)].type = el.value; BP.commit('Param'); B.generateFiles(); });
    box.querySelectorAll('[data-pd]').forEach(el => el.onchange = () => { d.params[Number(el.dataset.pd)].default = el.value; BP.commit('Param'); BP.render.world(); B.generateFiles(); });
    box.querySelectorAll('[data-px]').forEach(b => b.onclick = () => { d.params.splice(Number(b.dataset.px), 1); BP.commit('Remove param'); B.renderLeft(); B.generateFiles(); });

    const bindBrief = (id, obj, k) => { const el = box.querySelector(id); if (el) el.onchange = () => { obj[k] = el.value; BP.commit('Edit brief'); B.generateFiles(); }; };
    bindBrief('#bp-ver', d.meta, 'version');
    bindBrief('#bp-auth', d.meta, 'author');
    bindBrief('#bp-idea', d.brief, 'idea');
    bindBrief('#bp-aud', d.brief, 'audience');
    bindBrief('#bp-tone', d.brief, 'tone');
    bindBrief('#bp-rules', d.brief, 'aiRules');
  };

  B.renderViewer = function () {
    const tabs = document.getElementById('bp-file-tabs');
    const nameEl = document.getElementById('bp-file-name');
    const view = document.getElementById('bp-view');
    if (!tabs || !view) return;
    const names = Object.keys(files);
    tabs.innerHTML = names.map(n => `<button class="file-tab${n === activeFile ? ' active' : ''}" data-fn="${U.esc(n)}">${U.esc(n)}</button>`).join('');
    tabs.querySelectorAll('[data-fn]').forEach(b => b.onclick = () => { activeFile = b.dataset.fn; B.renderViewer(); });
    const content = files[activeFile] || '';
    if (nameEl) nameEl.textContent = `${activeFile} · ${content.split('\n').length} lines`;
    const isMd = activeFile.endsWith('.md');
    document.getElementById('bp-view-mode').classList.toggle('hidden', !isMd);
    if (isMd && viewMode === 'preview') view.innerHTML = `<div class="md-preview">${BP.markdown(content)}</div>`;
    else view.innerHTML = `<pre class="code">${U.esc(content)}</pre>`;
  };

  B.render = function () {
    B.renderLeft();
    B.generateFiles();
  };

  B.init = function () {
    document.querySelectorAll('#bp-view-mode button').forEach(b => b.onclick = () => {
      viewMode = b.dataset.m;
      document.querySelectorAll('#bp-view-mode button').forEach(x => x.classList.toggle('active', x === b));
      B.renderViewer();
    });
    document.getElementById('btn-bp-regen').onclick = () => { B.generateFiles(); BP.toast('Regenerated blueprint files'); };
    document.getElementById('btn-bp-copy').onclick = () => U.copy(files[activeFile] || '', activeFile);
    document.getElementById('btn-bp-dl').onclick = () => U.download(files[activeFile] || '', activeFile);
  };
})();
