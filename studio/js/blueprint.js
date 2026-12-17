/* Blueprint Studio — Blueprint Spec, Parameters, Multi-Format Build & Bundle */
(function () {
  'use strict';
  const BP = window.BP;
  const U = BP.util;
  const B = (BP.blueprint = {});

  let files = {};
  let activeFile = 'BLUEPRINT.md';
  let workbenchMarkdownLoaded = false;
  let viewMode = 'preview';
  let lastBuild = null;
  let lastQa = null;
  let lastMetrics = null;

  const PREFERRED_FILE_ORDER = [
    'AGENT_RUNBOOK.md',
    'BLUEPRINT.md',
    'THEME.md',
    'ai_prompts.json',
    'ai_answers.template.json',
    'workflow.json',
    'pipeline.py',
    'build_all.py',
    'verify_workflow.py',
    'blueprint.json',
    'workflow_manifest.json'
  ];

  function orderedFileNames(fileMap) {
    const keys = Object.keys(fileMap || {});
    const preferred = PREFERRED_FILE_ORDER.filter(k => Object.prototype.hasOwnProperty.call(fileMap, k));
    const rest = keys.filter(k => !preferred.includes(k));
    return preferred.concat(rest);
  }

  function paramDefaults(doc) {
    const out = {};
    (doc.params || []).forEach(p => {
      if (p && p.name) out[p.name] = p.default !== undefined ? p.default : '';
    });
    return out;
  }

  function fallbackBlueprintMd() {
    const d = BP.state.doc;
    const globalRules = (BP.state.dataRules && BP.state.dataRules.markdown || '').trim();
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

## 6. Global Data Rules
${globalRules || '_No global data rules loaded. Open Data Flow → Data Rules to create them._'}
`;
  }

  B.generateFiles = async function () {
    const d = BP.state.doc;
    if (BP.state.engine.online) {
      try {
        const res = await BP.api('/api/generate', { blueprint: d });
        files = Object.assign({}, files, res.files || {}, { 'blueprint.json': JSON.stringify(d, null, 2) });
      } catch (e) {
        BP.toast('Generate error: ' + e.message, true);
        files = Object.assign({}, files, localFiles());
      }
    } else {
      files = Object.assign({}, files, localFiles());
    }
    const names = orderedFileNames(files);
    if (!files[activeFile]) activeFile = names[0] || 'BLUEPRINT.md';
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

  B.visualIntentSummary = function () {
    const summary = { build: 0, ai: 0, applied: 0 };
    const walk = (nodes) => {
      (nodes || []).forEach(n => {
        if (!n || typeof n !== 'object') return;
        if (n.children) walk(n.children);
        const state = BP.intent ? BP.intent.classify(n) : '';
        if (state && summary[state] !== undefined) summary[state]++;
      });
    };
    (BP.state.doc.pages || []).forEach(pg => walk(pg.nodes));
    return summary;
  };

  B.applyVisualIntents = async function (options = {}) {
    if (!BP.requireEngine('Applying visual Build intents')) return { changes: [], log: [] };
    const res = await BP.api('/api/intents/apply', { blueprint: BP.state.doc });
    const applied = (res.changes || []).filter(c => c.status === 'applied');
    if (applied.length) {
      BP.state.doc = BP.normalizeDoc(res.blueprint);
      BP.reindex();
      BP.commit('Apply visual intent');
      BP.emit('doc');
      BP.render.world();
      await B.generateFiles();
      B.renderLeft();
    }
    if (!options.quiet) {
      const needsAi = (res.changes || []).filter(c => c.status === 'needs_ai').length;
      if (applied.length) BP.toast(`Applied ${applied.length} visual intent(s)`);
      else if (needsAi) BP.toast(`${needsAi} visual intent(s) need AI generation`, true);
    }
    return res;
  };

  B.prepareWorkflow = async function () {
    if (!BP.requireEngine('Preparing the Agent Workflow directory')) return;
    const btn = document.getElementById('bp-btn-wf-prepare');
    if (btn) btn.disabled = true;
    try {
      BP.toast('Preparing Agent Workflow…');
      const res = await BP.api('/api/workflow/prepare', { blueprint: BP.state.doc });
      files = Object.assign({}, files, res.files || {});
      if (files['AGENT_RUNBOOK.md']) activeFile = 'AGENT_RUNBOOK.md';
      B.renderViewer();
      const wfPath = res.workflow || res.slug || 'workflows/';
      BP.toast(`Prepared Agent Workflow: ${wfPath}`);
    } catch (e) {
      BP.toast('Prepare workflow failed: ' + e.message, true);
    } finally {
      if (btn) btn.disabled = false;
    }
  };

  B.runWorkflow = async function () {
    if (!BP.requireEngine('Running the reproducible Agent Workflow')) return;
    const d = BP.state.doc;
    const formats = Object.entries(d.outputs).filter(([, v]) => v && v.enabled).map(([k]) => k);
    if (!formats.length) { BP.toast('Enable at least one output format', true); return; }
    const params = paramDefaults(d);
    const btn = document.getElementById('bp-btn-wf-run');
    const topBtn = document.getElementById('btn-quick-build');
    if (btn) btn.disabled = true;
    if (topBtn) topBtn.disabled = true;
    if (BP.buildProgress) BP.buildProgress.start('Workflow (' + formats.join(', ').toUpperCase() + ')…', 15, 92);
    try {
      BP.toast('Running workflow (' + formats.join(', ').toUpperCase() + ')…');
      const res = await BP.api('/api/workflow/run', { blueprint: d, formats, params });
      lastBuild = {
        outputs: res.outputs || [],
        log: res.log || [],
        workflow: res.workflow || '',
        errors: res.errors || []
      };
      lastQa = res.qa || null;
      lastMetrics = res.metrics || null;
      if (BP.folders && BP.state.projectFolder && BP.state.projectFolder.handle && BP.state.projectFolder.saveOutputsToFolder) {
        if (BP.buildProgress) BP.buildProgress.update(94, 'Saving to output/…');
        try {
          const savedOut = await BP.folders.saveOutputsToProjectOutput(res.outputs || []);
          if (savedOut.saved) lastBuild.log.push(`[folder] Saved ${savedOut.saved} file(s) to ${savedOut.folderName}/`);
        } catch (ferr) {
          lastBuild.log.push(`[folder] Warning: ${ferr.message}`);
        }
      }
      B.renderLeft();
      if (BP.buildProgress) BP.buildProgress.finish(`Built ${(res.outputs || []).length} file(s)`);
      BP.toast(`Workflow built ${(res.outputs || []).length} output file(s)`);
    } catch (e) {
      if (BP.buildProgress) BP.buildProgress.fail('Workflow failed');
      BP.toast('Workflow run failed: ' + e.message, true);
    } finally {
      if (btn) btn.disabled = false;
      if (topBtn) topBtn.disabled = false;
    }
  };

  B.exportAiPrompts = async function () {
    if (!BP.requireEngine('Exporting AI writing prompts')) return;
    try {
      const res = await BP.api('/api/ai/prompts', { blueprint: BP.state.doc });
      const payload = {
        slug: (BP.state.doc.meta && BP.state.doc.meta.slug) || 'blueprint',
        count: res.count || (res.prompts || []).length,
        prompts: res.prompts || []
      };
      U.download(JSON.stringify(payload, null, 2), 'ai_prompts.json', 'application/json');
      BP.toast(`Exported ${payload.count} AI prompt(s) to ai_prompts.json`);
    } catch (e) {
      BP.toast('Export AI prompts failed: ' + e.message, true);
    }
  };

  B.importAiAnswersFile = async function (file) {
    if (!file) return;
    if (!BP.requireEngine('Applying AI answers to the blueprint')) return;
    try {
      const raw = await file.text();
      const answers = JSON.parse(raw);
      const res = await BP.api('/api/ai/apply', { blueprint: BP.state.doc, answers });
      BP.state.doc = BP.normalizeDoc(res.blueprint);
      BP.reindex();
      BP.commit('Apply AI answers');
      BP.emit('doc');
      BP.render.world();
      await B.generateFiles();
      B.renderLeft();
      const rep = res.report || {};
      const applied = rep.applied || [];
      const unknown = rep.unknown_ids || [];
      const unanswered = rep.unanswered_ids || [];
      const skipped = rep.skipped_empty || [];
      BP.toast(`AI answers applied: ${applied.length} updated` + (unknown.length ? `, ${unknown.length} unknown` : ''));
      BP.modal({
        title: 'AI Answers Import Report',
        body: `
          <div class="hint" style="margin-bottom:10px">Applied answers from <b>${U.esc(file.name)}</b> into the current blueprint without modifying layout geometry.</div>
          <div class="grid2" style="margin-bottom:10px">
            <div><b>Updated nodes:</b> <span class="mono">${applied.length}</span> / <span class="mono">${rep.total_prompts || 0}</span></div>
            <div><b>Unknown IDs:</b> <span class="mono">${unknown.length}</span></div>
            <div><b>Skipped empty:</b> <span class="mono">${skipped.length}</span></div>
            <div><b>Unanswered prompts:</b> <span class="mono">${unanswered.length}</span></div>
          </div>
          ${applied.length ? `<div class="field"><label>Updated node IDs</label><pre class="log">${U.esc(applied.join('\n'))}</pre></div>` : ''}
          ${unknown.length ? `<div class="field"><label>Unknown node IDs (ignored)</label><pre class="log">${U.esc(unknown.join('\n'))}</pre></div>` : ''}
          ${unanswered.length ? `<div class="field"><label>Unanswered prompt IDs</label><pre class="log">${U.esc(unanswered.join('\n'))}</pre></div>` : ''}
        `,
        buttons: [{ label: 'Close', primary: true }]
      });
    } catch (e) {
      BP.toast('Import AI answers failed: ' + e.message, true);
    }
  };

  B.renderOutputs = async function () {
    if (!BP.requireEngine('Rendering PDF, PPTX, DOCX, XLSX, HTML and Markdown outputs')) return;
    const preFormats = Object.entries((BP.state.doc && BP.state.doc.outputs) || {}).filter(([, v]) => v && v.enabled).map(([k]) => k);
    if (!preFormats.length) { BP.toast('Enable at least one output format', true); return; }
    const btn = document.getElementById('bp-btn-build');
    const topBtn = document.getElementById('btn-quick-build');
    if (btn) btn.disabled = true;
    if (topBtn) topBtn.disabled = true;
    if (BP.buildProgress) BP.buildProgress.start('Applying intents…', 10, 92);
    let visualIntentResult = { changes: [], log: [] };
    try {
      visualIntentResult = await B.applyVisualIntents({ quiet: true });
    } catch (e) {
      BP.toast('Visual intent pre-build failed: ' + e.message, true);
    }
    const d = BP.state.doc;
    const formats = Object.entries(d.outputs).filter(([, v]) => v && v.enabled).map(([k]) => k);
    if (!formats.length) {
      if (btn) btn.disabled = false;
      if (topBtn) topBtn.disabled = false;
      if (BP.buildProgress) BP.buildProgress.fail('No formats selected');
      BP.toast('Enable at least one output format', true);
      return;
    }
    const runPipe = document.getElementById('bp-run-pipe') ? document.getElementById('bp-run-pipe').checked : true;
    if (BP.buildProgress) BP.buildProgress.update(25, 'Building ' + formats.join(', ').toUpperCase() + '…');
    try {
      BP.toast('Building ' + formats.join(', ').toUpperCase() + '…');
      const res = await BP.api('/api/render', { blueprint: d, formats, runPipeline: runPipe, params: {} });
      const needsAiNotes = (visualIntentResult.changes || [])
        .filter(c => c.status === 'needs_ai')
        .map(c => `[ai] ${c.message || 'Visual intent needs AI generation'}${c.node_id ? ' (' + c.node_id + ')' : ''}`);
      res.log = [...(visualIntentResult.log || []), ...needsAiNotes, ...(res.log || [])];
      lastBuild = res;
      lastQa = res.qa || null;
      lastMetrics = res.metrics || null;
      if (BP.folders && BP.state.projectFolder && BP.state.projectFolder.handle && BP.state.projectFolder.saveOutputsToFolder) {
        if (BP.buildProgress) BP.buildProgress.update(94, 'Saving to output/…');
        try {
          const savedOut = await BP.folders.saveOutputsToProjectOutput(res.outputs || []);
          if (savedOut.saved) res.log.push(`[folder] Saved ${savedOut.saved} file(s) to ${savedOut.folderName}/`);
        } catch (ferr) {
          res.log.push(`[folder] Warning: ${ferr.message}`);
        }
      }
      B.renderLeft();
      if (BP.buildProgress) BP.buildProgress.finish(`Built ${(res.outputs || []).length} file(s)`);
      BP.toast(`Built ${(res.outputs || []).length} output file(s)`);
    } catch (e) {
      if (BP.buildProgress) BP.buildProgress.fail('Build failed');
      BP.toast('Build failed: ' + e.message, true);
    } finally {
      if (btn) btn.disabled = false;
      if (topBtn) topBtn.disabled = false;
    }
  };

  B.downloadOutputsToFolder = async function (opts) {
    if (!BP.folders) return;
    const outs = (lastBuild && lastBuild.outputs) || [];
    if (!outs.length) {
      BP.toast('Build outputs first before saving to a folder', true);
      return;
    }
    return await BP.folders.downloadOutputsToFolder(outs, opts);
  };

  B.downloadBundle = async function () {
    if (!BP.requireEngine('Building the standalone Python + Markdown .ZIP bundle')) return;
    if (BP.buildProgress) BP.buildProgress.start('Packaging .zip…', 15, 90);
    try {
      BP.toast('Packaging standalone .zip bundle…');
      const blob = await BP.api('/api/bundle', { blueprint: BP.state.doc }, { blob: true });
      U.download(blob, `${BP.state.doc.meta.slug || 'blueprint'}_bundle.zip`, 'application/zip');
      if (BP.buildProgress) BP.buildProgress.finish('Bundle ready');
      BP.toast('Downloaded standalone .zip bundle');
    } catch (e) {
      if (BP.buildProgress) BP.buildProgress.fail('Bundle failed');
      BP.toast('Bundle failed: ' + e.message, true);
    }
  };

  B.captureScenario = async function () {
    if (!BP.requireEngine('Capturing a scenario')) return;
    const name = window.prompt('Scenario name', 'Base case');
    if (!name) return;
    try {
      const res = await BP.api('/api/scenarios', {
        blueprint: BP.state.doc,
        name,
        params: paramDefaults(BP.state.doc),
      });
      BP.toast('Captured scenario ' + res.scenario.name);
    } catch (e) { BP.toast('Scenario capture failed: ' + e.message, true); }
  };

  B.compareScenarios = async function () {
    if (!BP.requireEngine('Comparing scenarios')) return;
    try {
      const res = await BP.api('/api/scenarios?slug=' + encodeURIComponent(BP.state.doc.meta.slug));
      const scenarios = res.scenarios || [];
      if (scenarios.length < 2) { BP.toast('Capture at least two scenarios first', true); return; }
      const opts = scenarios.map(s => `<option value="${U.esc(s.id)}">${U.esc(s.name)} · ${U.esc((s.createdAt || '').slice(0, 16))}</option>`).join('');
      BP.modal({
        title: 'Compare Scenarios',
        body: `
          <div class="grid2">
            <div class="field"><label>Baseline</label><select class="inp" id="sc-left">${opts}</select></div>
            <div class="field"><label>Comparison</label><select class="inp" id="sc-right">${opts}</select></div>
          </div>
          <div id="sc-diff" style="margin-top:10px"></div>`,
        buttons: [
          { label: 'Close' },
          {
            label: 'Compare', primary: true,
            onClick: (root) => {
              const left = root.querySelector('#sc-left').value;
              const right = root.querySelector('#sc-right').value;
              (async () => {
                try {
                  const diff = await BP.api('/api/scenarios/compare', { slug: BP.state.doc.meta.slug, left, right });
                  const rows = Object.entries(diff.metrics || {}).map(([id, m]) => `
                    <tr><td>${U.esc(m.label || id)}</td><td>${U.esc(m.leftFormatted ?? m.left ?? '—')}</td><td>${U.esc(m.rightFormatted ?? m.right ?? '—')}</td><td>${m.delta == null ? '—' : U.esc(m.delta.toFixed(2))}</td></tr>`).join('');
                  const params = Object.entries(diff.params || {}).map(([k, v]) => `<div class="hint">${U.esc(k)}: ${U.esc(v.left)} → ${U.esc(v.right)}</div>`).join('');
                  root.querySelector('#sc-diff').innerHTML = `
                    <table class="data-table"><thead><tr><th>Metric</th><th>Baseline</th><th>Comparison</th><th>Δ</th></tr></thead><tbody>${rows || '<tr><td colspan="4">No metric changes</td></tr>'}</tbody></table>
                    ${params}`;
                } catch (e) { BP.toast('Compare failed: ' + e.message, true); }
              })();
              return false;
            }
          }
        ]
      });
    } catch (e) { BP.toast('Scenario list failed: ' + e.message, true); }
  };

  function reidFrame(frame) {
    const copy = JSON.parse(JSON.stringify(frame));
    const seen = new Set();
    const walk = (n) => {
      let id = U.uid(n.type === 'frame' ? 'f' : 'n');
      while (seen.has(id)) id = U.uid(n.type === 'frame' ? 'f' : 'n');
      seen.add(id);
      n.id = id;
      (n.children || []).forEach(walk);
    };
    walk(copy);
    copy.x = (Number(copy.x) || 0) + 40;
    copy.y = (Number(copy.y) || 0) + 40;
    return copy;
  }

  B.saveFrameTemplate = async function () {
    if (!BP.requireEngine('Saving a frame template')) return;
    const sel = BP.state.ui.selection || [];
    let frame = null;
    for (const id of sel) {
      const hit = BP.find(id);
      if (hit && hit.frame) { frame = hit.frame; break; }
    }
    if (!frame) { BP.toast('Select a frame or a layer inside it first', true); return; }
    const name = window.prompt('Template name', frame.name || 'Frame template');
    if (!name) return;
    try {
      await BP.api('/api/templates', { name, frame, description: BP.state.doc.meta.name || '' });
      BP.toast('Saved template ' + name);
    } catch (e) { BP.toast('Template save failed: ' + e.message, true); }
  };

  B.insertTemplate = async function () {
    if (!BP.requireEngine('Inserting a template')) return;
    try {
      const res = await BP.api('/api/templates');
      const templates = res.templates || [];
      if (!templates.length) { BP.toast('No templates saved yet', true); return; }
      BP.modal({
        title: 'Insert Template',
        body: templates.map(t => `
          <div class="row" style="padding:8px;border-bottom:1px solid var(--border)">
            <div class="grow"><b>${U.esc(t.name)}</b><div class="hint">${U.esc(t.description || '')}</div></div>
            <button class="btn sm" data-template="${U.esc(t.id)}">Insert</button>
          </div>`).join(''),
        onMount: (root) => {
          root.querySelectorAll('[data-template]').forEach(btn => btn.onclick = async () => {
            try {
              const r = await BP.api('/api/templates/' + encodeURIComponent(btn.dataset.template));
              const frame = reidFrame(r.template.frame);
              const page = BP.state.doc.pages.find(p => p.id === BP.state.ui.pageId) || BP.state.doc.pages[0];
              page.nodes.push(frame);
              BP.state.ui.selection = [frame.id];
              BP.reindex();
              BP.commit('Insert template');
              BP.closeModal();
              BP.app.switchWorkspace('design');
              BP.panels.renderPages();
              BP.panels.renderLayers();
              BP.canvas.fit([frame]);
              BP.toast('Inserted ' + r.template.name);
            } catch (e) { BP.toast('Insert failed: ' + e.message, true); }
          });
        }
      });
    } catch (e) { BP.toast('Template list failed: ' + e.message, true); }
  };

  B.renderQa = function () {
    const box = document.getElementById('bp-qa-body');
    if (!box) return;
    if (!lastQa) {
      box.innerHTML = '<div class="hint">Run QA to check layout, data bindings, accessibility, and narrative claims.</div>';
      return;
    }
    const badge = lastQa.status === 'pass' ? 'ok' : (lastQa.status === 'fail' ? 'danger' : 'warn');
    const checks = (lastQa.checks || []).slice(0, 12);
    box.innerHTML = `
      <div class="row" style="margin-bottom:6px">
        <span class="badge ${badge}">${U.esc(String(lastQa.status || '').toUpperCase())} · ${lastQa.score}/100</span>
        <span class="muted" style="margin-left:8px">${lastQa.errors || 0} errors · ${lastQa.warnings || 0} warnings</span>
      </div>
      ${checks.length ? checks.map(c => `<div class="hint" style="margin:3px 0"><b>${U.esc(c.severity)}</b> · ${U.esc(c.id)} — ${U.esc(c.message)}</div>`).join('') : '<div class="hint">No issues found.</div>'}`;
  };

  B.refreshQa = async function () {
    if (!BP.requireEngine('Running document QA')) return;
    try {
      const res = await BP.api('/api/qa', { blueprint: BP.state.doc });
      lastQa = res;
      B.renderQa();
      BP.toast(`QA ${res.status} · ${res.score}/100`);
    } catch (e) { BP.toast('QA failed: ' + e.message, true); }
  };

  B.renderMetricValues = function () {
    const box = document.getElementById('bp-metric-values');
    if (!box) return;
    if (!lastMetrics) { box.innerHTML = ''; return; }
    const entries = Object.values(lastMetrics);
    box.innerHTML = entries.length ? `<div style="margin-top:8px">${entries.map(m => `
      <div class="row" style="padding:4px 0;border-bottom:1px solid var(--border)">
        <span class="grow"><b>${U.esc(m.label || m.id)}</b> <span class="muted mono">${U.esc(m.id)}</span></span>
        <span class="mono">${U.esc(m.formatted)}</span>
        <span class="badge ${m.status === 'ok' ? 'ok' : 'warn'}" style="margin-left:6px">${U.esc(m.status)}</span>
      </div>`).join('')}</div>` : '';
  };

  B.refreshMetrics = async function () {
    if (!BP.requireEngine('Computing certified metrics')) return;
    try {
      const res = await BP.api('/api/metrics/compute', { blueprint: BP.state.doc, params: {} });
      lastMetrics = res.metrics || {};
      B.renderMetricValues();
      BP.toast(`Computed ${Object.keys(lastMetrics).length} metric(s)`);
    } catch (e) { BP.toast('Metric computation failed: ' + e.message, true); }
  };

  B.saveVersion = async function () {
    if (!BP.requireEngine('Saving a version snapshot')) return;
    const message = window.prompt('Version message', 'Studio snapshot');
    if (message === null) return;
    try {
      const res = await BP.api('/api/versions', {
        blueprint: BP.state.doc,
        message,
        author: BP.state.doc.meta.author || '',
      });
      BP.toast('Saved version ' + res.version.id);
    } catch (e) { BP.toast('Version save failed: ' + e.message, true); }
  };

  B.openHistory = async function () {
    if (!BP.requireEngine('Opening version history')) return;
    try {
      const res = await BP.api('/api/versions?slug=' + encodeURIComponent(BP.state.doc.meta.slug));
      const versions = res.versions || [];
      BP.modal({
        title: 'Version History',
        body: versions.length ? versions.map(v => `
          <div class="row" style="padding:8px;border-bottom:1px solid var(--border)">
            <div class="grow"><b>${U.esc(v.id)}</b><div class="hint">${U.esc(v.message || 'No message')} · ${U.esc(v.author || 'unknown')} · ${U.esc(v.status || 'draft')}</div></div>
            <button class="btn sm" data-restore="${U.esc(v.id)}">Restore</button>
          </div>`).join('') : '<div class="empty">No saved versions yet.</div>',
        onMount: (root) => {
          root.querySelectorAll('[data-restore]').forEach(btn => btn.onclick = async () => {
            try {
              const r = await BP.api('/api/versions/restore', { slug: BP.state.doc.meta.slug, versionId: btn.dataset.restore });
              BP.setDoc(r.blueprint);
              BP.closeModal();
              B.renderLeft();
              B.generateFiles();
              BP.toast('Restored ' + btn.dataset.restore);
            } catch (e) { BP.toast('Restore failed: ' + e.message, true); }
          });
        }
      });
    } catch (e) { BP.toast('History failed: ' + e.message, true); }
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
    const pf = BP.state.projectFolder || {};
    const destHtml = pf.name
      ? `<div class="hint" style="margin-bottom:6px">Build destination: <code>${U.esc(pf.name)}/output/</code></div>
         <label class="check" style="margin-bottom:8px"><input type="checkbox" id="bp-save-out-folder" ${pf.saveOutputsToFolder !== false ? 'checked' : ''} /> Save built outputs to <code>output/</code></label>`
      : '';
    const outsHtml = lastBuild && lastBuild.outputs ? `
      <div class="out-list" style="margin-top:10px">
        ${lastBuild.outputs.map((o, idx) => `<div class="out">
          <span class="badge">${U.esc(o.format)}</span>
          ${o.url
            ? `<a class="grow" href="${U.esc(BP.state.engine.base + o.url)}" target="_blank" download="${U.esc(o.file)}">${U.esc(o.file)}</a>`
            : `<span class="grow mono">${U.esc(o.file || o.path || '')}</span>`}
          <span class="muted mono">${Math.max(1, Math.round((o.bytes || 0) / 1024))} KB</span>
          ${o.url ? `<button class="icon-btn" data-dl-one="${idx}" title="Save ${U.esc(o.file)} to folder">${BP.icon('folder', true)}</button>` : ''}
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
        ${destHtml}
        ${BP.state.manifest ? `<div class="row" style="margin-bottom:6px"><button class="btn grow" id="bp-btn-compile" title="Bake Workbench slot values into this blueprint, then render every enabled format">${BP.icon('sparkles', true)}Compile Final Output (Workbench)</button></div>` : ''}
        <div class="row">
          <button class="btn primary grow" id="bp-btn-build">${BP.icon('play', true)}Build Selected</button>
          <button class="btn" id="bp-btn-dl-folder" title="Download built outputs to a folder">${BP.icon('folder', true)}To Folder…</button>
          <button class="btn" id="bp-btn-zip" title="Download standalone runnable .zip">${BP.icon('download', true)}.ZIP</button>
        </div>
        ${outsHtml}
      </div>

      <div class="section">
        <div class="section-head"><span>Agent Workflow</span></div>
        ${(() => {
          const s = B.visualIntentSummary();
          if (!s.build && !s.ai && !s.applied) return '';
          const parts = [];
          if (s.build) parts.push(`${s.build} Build-ready visual${s.build === 1 ? '' : 's'}`);
          if (s.ai) parts.push(`${s.ai} need${s.ai === 1 ? 's' : ''} AI generation`);
          if (s.applied) parts.push(`${s.applied} applied`);
          return `<div class="hint" style="margin-bottom:6px">Visual intents: <b>${U.esc(parts.join(' · '))}</b></div>`;
        })()}
        <div class="grid2" style="margin-bottom:6px">
          <button class="btn primary" id="bp-btn-wf-prepare">${BP.icon('sparkles', true)}Prepare Agent Workflow</button>
          <button class="btn" id="bp-btn-wf-run">${BP.icon('play', true)}Run Workflow</button>
          <button class="btn" id="bp-btn-ai-prompts">${BP.icon('download', true)}Export AI Prompts</button>
          <button class="btn" id="bp-btn-ai-import">${BP.icon('upload', true)}Import AI Answers…</button>
          <button class="btn" id="bp-btn-scenario">Capture scenario</button>
          <button class="btn" id="bp-btn-compare">Compare scenarios</button>
        </div>
        <input type="file" id="bp-ai-answers-inp" accept=".json,application/json" class="hidden" />
        <div class="hint">Design + Data Flow + Theme → Prepare Agent Workflow → run <code>pipeline.py</code> for data → agent writes <code>ai_answers.json</code> → <code>build_all.py --ai-answers ai_answers.json</code> → final document.</div>
      </div>

      <div class="section">
        <div class="section-head"><span>Quality &amp; Metrics</span><button class="btn sm" id="bp-btn-qa">Run QA</button></div>
        <div id="bp-qa-body"><div class="hint">Run QA to check layout, data bindings, accessibility, and narrative claims.</div></div>
        <div class="row" style="margin-top:8px">
          <button class="btn sm" id="bp-add-metric">+ Metric</button>
          <button class="btn sm" id="bp-btn-metrics">Compute metrics</button>
          <button class="btn sm" id="bp-btn-save-template">Save frame template</button>
          <button class="btn sm" id="bp-btn-insert-template">Insert template</button>
        </div>
        <div id="bp-metric-editor">${(d.metrics || []).map((m, i) => `<div class="param-row">
          <input class="inp mono" data-mi="${i}" data-mf="id" value="${U.esc(m.id || '')}" placeholder="id" />
          <input class="inp" data-mi="${i}" data-mf="label" value="${U.esc(m.label || '')}" placeholder="label" />
          <input class="inp mono" data-mi="${i}" data-mf="dataset" value="${U.esc(m.dataset || '')}" placeholder="dataset" />
          <input class="inp mono" data-mi="${i}" data-mf="column" value="${U.esc(m.column || '')}" placeholder="column" />
          <select class="inp" data-mi="${i}" data-mf="agg">${['sum','avg','count','min','max','first','last'].map(a => `<option value="${a}" ${m.agg === a ? 'selected' : ''}>${a}</option>`).join('')}</select>
          <input class="inp mono" data-mi="${i}" data-mf="format" value="${U.esc(m.format || '')}" placeholder="format" />
          <input class="inp" data-mi="${i}" data-mf="owner" value="${U.esc(m.owner || '')}" placeholder="owner" />
          <input class="inp mono" data-mi="${i}" data-mf="target" value="${U.esc(m.target || '')}" placeholder="target" />
          <button class="icon-btn" data-mx="${i}">${BP.icon('x', true)}</button>
        </div>`).join('') || '<div class="hint">No certified metrics yet. Add one to bind KPIs and cite narratives.</div>'}</div>
        <div id="bp-metric-values"></div>
      </div>

      <div class="section">
        <div class="section-head"><span>Review &amp; Versions</span></div>
        <div class="row">
          <select class="inp" id="bp-review-status">
            ${['draft','in_review','approved'].map(st => `<option value="${st}" ${(d.meta.review && d.meta.review.status === st) ? 'selected' : ''}>${st.replace('_',' ')}</option>`).join('')}
          </select>
          <button class="btn" id="bp-btn-version">Save version</button>
          <button class="btn" id="bp-btn-history">History</button>
        </div>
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
    const compileBtn = box.querySelector('#bp-btn-compile');
    if (compileBtn) compileBtn.onclick = async () => {
      if (!BP.workbench) return;
      compileBtn.disabled = true;
      const label = compileBtn.innerHTML;
      compileBtn.innerHTML = BP.icon('refresh', true) + 'Compiling…';
      try {
        await BP.workbench.build(false);
        await B.renderOutputs();
      } catch (e) {
        BP.toast('Compile failed: ' + e.message, true);
      } finally {
        compileBtn.disabled = false;
        compileBtn.innerHTML = label;
      }
    };
    box.querySelector('#bp-btn-zip').onclick = B.downloadBundle;
    const dlFolderBtn = box.querySelector('#bp-btn-dl-folder');
    if (dlFolderBtn) dlFolderBtn.onclick = () => B.downloadOutputsToFolder();
    const saveOutChk = box.querySelector('#bp-save-out-folder');
    if (saveOutChk) saveOutChk.onchange = () => {
      if (BP.state.projectFolder) BP.state.projectFolder.saveOutputsToFolder = saveOutChk.checked;
    };
    box.querySelectorAll('[data-dl-one]').forEach(btn => {
      btn.onclick = () => {
        const out = lastBuild && lastBuild.outputs && lastBuild.outputs[Number(btn.dataset.dlOne)];
        if (out && BP.folders) BP.folders.downloadSingleToFolder(out);
      };
    });
    box.querySelector('#bp-btn-wf-prepare').onclick = B.prepareWorkflow;
    box.querySelector('#bp-btn-wf-run').onclick = B.runWorkflow;
    box.querySelector('#bp-btn-ai-prompts').onclick = B.exportAiPrompts;
    const aiInp = box.querySelector('#bp-ai-answers-inp');
    box.querySelector('#bp-btn-ai-import').onclick = () => { if (aiInp) aiInp.click(); };
    if (aiInp) {
      aiInp.onchange = () => {
        const f = aiInp.files && aiInp.files[0];
        aiInp.value = '';
        if (f) B.importAiAnswersFile(f);
      };
    }
    box.querySelector('#bp-btn-qa').onclick = B.refreshQa;
    box.querySelector('#bp-btn-metrics').onclick = B.refreshMetrics;
    box.querySelector('#bp-btn-scenario').onclick = B.captureScenario;
    box.querySelector('#bp-btn-compare').onclick = B.compareScenarios;
    box.querySelector('#bp-btn-save-template').onclick = B.saveFrameTemplate;
    box.querySelector('#bp-btn-insert-template').onclick = B.insertTemplate;
    box.querySelector('#bp-add-metric').onclick = () => {
      d.metrics = d.metrics || [];
      d.metrics.push({ id: 'metric_' + (d.metrics.length + 1), label: 'New metric', dataset: '', column: '', agg: 'sum', format: '{:,.0f}', owner: '', formula: '', source: '', refresh: '', target: '' });
      BP.commit('Add metric'); B.renderLeft(); B.generateFiles();
    };
    box.querySelectorAll('[data-mi]').forEach(el => el.onchange = () => {
      const idx = Number(el.dataset.mi);
      if (!d.metrics[idx]) return;
      d.metrics[idx][el.dataset.mf] = el.value;
      BP.commit('Edit metric'); B.generateFiles();
    });
    box.querySelectorAll('[data-mx]').forEach(btn => btn.onclick = () => {
      d.metrics.splice(Number(btn.dataset.mx), 1);
      BP.commit('Remove metric'); B.renderLeft(); B.generateFiles();
    });
    box.querySelector('#bp-review-status').onchange = async (e) => {
      try {
        const res = await BP.api('/api/review/status', {
          blueprint: BP.state.doc,
          status: e.target.value,
          reviewer: BP.state.doc.meta.author || '',
          note: '',
        });
        BP.state.doc = res.blueprint;
        BP.commit('Review status');
        B.generateFiles();
        BP.toast('Review status: ' + e.target.value);
      } catch (err) { BP.toast('Review status failed: ' + err.message, true); }
    };
    box.querySelector('#bp-btn-version').onclick = B.saveVersion;
    box.querySelector('#bp-btn-history').onclick = B.openHistory;
    B.renderQa();
    B.renderMetricValues();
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
    const names = orderedFileNames(files);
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
    B.loadWorkbenchMarkdown();
  };

  /** Pull the Workbench-authored blueprint.md into the file viewer. */
  B.loadWorkbenchMarkdown = async function () {
    const m = BP.state.manifest;
    if (!m || !m.project_id) return;
    try {
      const res = await fetch(BP.state.engine.base + '/blueprint-files/' + encodeURIComponent(m.project_id) + '/blueprint.md',
        { credentials: 'same-origin' });
      if (!res.ok) return;
      const text = await res.text();
      if (!text) return;
      files['blueprint.md'] = text;
      if (!workbenchMarkdownLoaded) {
        workbenchMarkdownLoaded = true;
        activeFile = 'blueprint.md';
        viewMode = 'preview';
        document.querySelectorAll('#bp-view-mode button').forEach(x => x.classList.toggle('active', x.dataset.m === 'preview'));
      }
      if (BP.state.ui.ws === 'blueprint') B.renderViewer();
    } catch (e) { /* engine offline */ }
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
    BP.on('projectFolder', () => { if (BP.state.ui.ws === 'blueprint') B.renderLeft(); });
  };
})();
