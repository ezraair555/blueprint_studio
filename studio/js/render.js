/* Blueprint Studio — Canvas & Overlay Renderer */
(function () {
  'use strict';
  const BP = window.BP;
  const U = BP.util;
  const T = BP.tokens;
  const R = (BP.render = {});

  function valignCss(v) {
    if (v === 'middle') return 'center';
    if (v === 'bottom') return 'flex-end';
    return 'flex-start';
  }

  /** Render an inline SVG chart for chart nodes (used on canvas and thumbnails). */
  R.chartSvg = function (n, theme) {
    theme = theme || T.theme();
    const data = n.data || { categories: [], series: [] };
    const cats = data.categories || [];
    const series = data.series || [];
    const palette = (theme.chartPalette && theme.chartPalette.length) ? theme.chartPalette : ['#1F3A93', '#2E86DE', '#10AC84', '#F79F1F', '#EE5253', '#8E44AD'];
    const textCol = T.color('token:text', theme);
    const mutedCol = T.color('token:textMuted', theme);
    const borderCol = T.color('token:border', theme);
    const type = n.chartType || 'column';
    const W = Math.max(120, n.w - 24);
    const H = Math.max(80, n.h - (n.text ? 46 : 20));
    const legendH = n.showLegend && series.length ? 22 : 0;
    const padL = type === 'bar' ? 76 : 36;
    const padR = 14;
    const padT = 12;
    const padB = 26 + legendH;
    const pw = Math.max(20, W - padL - padR);
    const ph = Math.max(20, H - padT - padB);

    const wfSteps = [];
    if (type === 'waterfall') {
      const raw0 = (series[0] && series[0].values) || [];
      let running = 0;
      cats.forEach((cname, ci) => {
        const v = Number(raw0[ci]) || 0;
        const isTotal = ci === 0 || (ci === cats.length - 1 && /^(total|net|end|ending|final|summary|balance)/i.test(String(cname || "").trim()));
        if (isTotal) {
          const target = (ci > 0 && v === 0 && running !== 0) ? running : v;
          wfSteps.push({ start: 0, end: target, val: target, kind: "total" });
          running = target;
        } else {
          const start = running;
          const end = running + v;
          wfSteps.push({ start, end, val: v, kind: v >= 0 ? "pos" : "neg" });
          running = end;
        }
      });
    }
    const allVals = type === "waterfall"
      ? wfSteps.flatMap(st => [st.start, st.end])
      : series.flatMap(s => (s.values || []).map(Number).filter(v => !isNaN(v)));
    const rawMaxV = Math.max(1, ...allVals);
    const minV = Math.min(0, ...allVals);
    const maxV = minV + Math.max(1e-6, rawMaxV - minV) * (type === "waterfall" || type === "combo" ? 1.1 : 1.0);
    const span = Math.max(1e-6, maxV - minV);

    let body = '';
    const serColor = (s, i) => s.color ? T.color(s.color, theme) : palette[i % palette.length];

    if (type === 'pie' || type === 'doughnut') {
      const vals = (series[0] && series[0].values) || [];
      const total = vals.reduce((a, b) => a + Math.max(0, Number(b) || 0), 0) || 1;
      const cx = W / 2, cy = padT + (H - padT - legendH) / 2;
      const r = Math.max(16, Math.min(W * 0.42, (H - padT - legendH) * 0.44));
      const ir = type === 'doughnut' ? r * 0.55 : 0;
      let ang = -Math.PI / 2;
      vals.forEach((raw, idx) => {
        const v = Math.max(0, Number(raw) || 0);
        const a2 = ang + (v / total) * Math.PI * 2;
        const large = (a2 - ang) > Math.PI ? 1 : 0;
        const x1 = cx + r * Math.cos(ang), y1 = cy + r * Math.sin(ang);
        const x2 = cx + r * Math.cos(a2), y2 = cy + r * Math.sin(a2);
        const col = palette[idx % palette.length];
        if (ir > 0) {
          const ix1 = cx + ir * Math.cos(a2), iy1 = cy + ir * Math.sin(a2);
          const ix2 = cx + ir * Math.cos(ang), iy2 = cy + ir * Math.sin(ang);
          body += `<path d="M ${x1} ${y1} A ${r} ${r} 0 ${large} 1 ${x2} ${y2} L ${ix1} ${iy1} A ${ir} ${ir} 0 ${large} 0 ${ix2} ${iy2} Z" fill="${col}"/>`;
        } else {
          body += `<path d="M ${cx} ${cy} L ${x1} ${y1} A ${r} ${r} 0 ${large} 1 ${x2} ${y2} Z" fill="${col}"/>`;
        }
        ang = a2;
      });
      if (n.showLegend && cats.length) {
        const ly = H - 8;
        let lx = 8;
        cats.forEach((c, idx) => {
          const col = palette[idx % palette.length];
          body += `<rect x="${lx}" y="${ly - 8}" width="8" height="8" rx="2" fill="${col}"/><text x="${lx + 11}" y="${ly}" fill="${mutedCol}" font-size="10">${U.esc(c)}</text>`;
          lx += Math.min(100, String(c).length * 6 + 24);
        });
      }
    } else if (type === 'bar') {
      // horizontal bars
      const count = Math.max(1, cats.length);
      const groupH = ph / count;
      const barH = Math.max(4, (groupH * 0.72) / Math.max(1, series.length));
      for (let g = 0; g <= 4; g++) {
        const gx = padL + (pw * g) / 4;
        const val = minV + (span * g) / 4;
        body += `<line x1="${gx}" y1="${padT}" x2="${gx}" y2="${padT + ph}" stroke="${borderCol}" stroke-opacity=".5"/>`;
        body += `<text x="${gx}" y="${padT + ph + 14}" fill="${mutedCol}" font-size="9.5" text-anchor="middle">${Math.round(val * 10) / 10}</text>`;
      }
      cats.forEach((c, ci) => {
        const gy = padT + ci * groupH;
        body += `<text x="${padL - 6}" y="${gy + groupH / 2 + 3}" fill="${mutedCol}" font-size="10" text-anchor="end">${U.esc(String(c).slice(0, 12))}</text>`;
        series.forEach((s, si) => {
          const v = Number((s.values || [])[ci]) || 0;
          const bw = Math.max(1, ((v - minV) / span) * pw);
          const by = gy + groupH * 0.14 + si * barH;
          body += `<rect x="${padL}" y="${by}" width="${bw}" height="${Math.max(2, barH - 2)}" rx="2" fill="${serColor(s, si)}"/>`;
          if (n.showValues) body += `<text x="${padL + bw + 4}" y="${by + barH * 0.75}" fill="${textCol}" font-size="9.5">${v}</text>`;
        });
      });
    } else {
      // column, line, area
      for (let g = 0; g <= 4; g++) {
        const gy = padT + ph - (ph * g) / 4;
        const val = minV + (span * g) / 4;
        body += `<line x1="${padL}" y1="${gy}" x2="${padL + pw}" y2="${gy}" stroke="${borderCol}" stroke-opacity=".5"/>`;
        body += `<text x="${padL - 6}" y="${gy + 3}" fill="${mutedCol}" font-size="9.5" text-anchor="end">${Math.round(val * 10) / 10}</text>`;
      }
      const count = Math.max(1, cats.length);
      const step = pw / count;
      cats.forEach((c, ci) => {
        const cx = padL + ci * step + step / 2;
        body += `<text x="${cx}" y="${padT + ph + 14}" fill="${mutedCol}" font-size="10" text-anchor="middle">${U.esc(String(c).slice(0, 10))}</text>`;
      });

      if (type === 'column') {
        const barW = Math.max(4, (step * 0.7) / Math.max(1, series.length));
        series.forEach((s, si) => {
          const col = serColor(s, si);
          cats.forEach((_, ci) => {
            const v = Number((s.values || [])[ci]) || 0;
            const bh = Math.max(1, ((v - minV) / span) * ph);
            const bx = padL + ci * step + step * 0.15 + si * barW;
            const by = padT + ph - bh;
            body += `<rect x="${bx}" y="${by}" width="${Math.max(2, barW - 2)}" height="${bh}" rx="2" fill="${col}"/>`;
            if (n.showValues) body += `<text x="${bx + barW / 2}" y="${by - 3}" fill="${textCol}" font-size="9" text-anchor="middle">${v}</text>`;
          });
        });
      } else if (type === 'waterfall') {
        const posCol = T.color('token:success', theme) || '#10AC84';
        const negCol = T.color('token:danger', theme) || '#EE5253';
        const totCol = serColor(series[0] || {}, 0);
        const barW = Math.max(8, step * 0.56);
        const yFor = (val) => padT + ph - ((val - minV) / span) * ph;
        if (minV < 0) {
          const zy = yFor(0);
          body += `<line x1="${padL}" y1="${zy.toFixed(1)}" x2="${padL + pw}" y2="${zy.toFixed(1)}" stroke="${mutedCol}" stroke-opacity=".55" stroke-width="1"/>`;
        }
        wfSteps.forEach((st, ci) => {
          const yA = yFor(st.start);
          const yB = yFor(st.end);
          const topY = Math.min(yA, yB);
          const bh = Math.max(2, Math.abs(yB - yA));
          const bx = padL + ci * step + (step - barW) / 2;
          const col = st.kind === 'total' ? totCol : (st.kind === 'pos' ? posCol : negCol);
          body += `<rect x="${bx.toFixed(1)}" y="${topY.toFixed(1)}" width="${barW.toFixed(1)}" height="${bh.toFixed(1)}" rx="2" fill="${col}"/>`;
          if (ci < wfSteps.length - 1) {
            const nextBx = padL + (ci + 1) * step + (step - barW) / 2;
            body += `<line x1="${(bx + barW).toFixed(1)}" y1="${yB.toFixed(1)}" x2="${nextBx.toFixed(1)}" y2="${yB.toFixed(1)}" stroke="${mutedCol}" stroke-dasharray="3,2" stroke-opacity=".7" stroke-width="1"/>`;
          }
          if (n.showValues) {
            const lbl = (st.kind === 'pos' && st.val > 0 ? '+' : '') + st.val;
            const ly = st.end >= st.start ? topY - 4 : topY + bh + 10;
            body += `<text x="${(bx + barW / 2).toFixed(1)}" y="${ly.toFixed(1)}" fill="${textCol}" font-size="9" text-anchor="middle">${lbl}</text>`;
          }
        });
      } else if (type === 'combo') {
        const colIdxs = [];
        const lineIdxs = [];
        series.forEach((s, si) => {
          if (s && s.chartType === 'line') lineIdxs.push(si);
          else if (s && s.chartType === 'column') colIdxs.push(si);
          else if (series.length === 1 || si < series.length - 1) colIdxs.push(si);
          else lineIdxs.push(si);
        });
        if (series.length === 1) lineIdxs.push(0);
        const barW = Math.max(4, (step * 0.68) / Math.max(1, colIdxs.length));
        colIdxs.forEach((si, bi) => {
          const s = series[si];
          const col = serColor(s, si);
          cats.forEach((_, ci) => {
            const v = Number((s.values || [])[ci]) || 0;
            const bh = Math.max(1, ((v - minV) / span) * ph);
            const bx = padL + ci * step + step * 0.16 + bi * barW;
            const by = padT + ph - bh;
            body += `<rect x="${bx}" y="${by}" width="${Math.max(2, barW - 2)}" height="${bh}" rx="2" fill="${col}"/>`;
            if (n.showValues && !lineIdxs.includes(si)) body += `<text x="${bx + barW / 2}" y="${by - 3}" fill="${textCol}" font-size="9" text-anchor="middle">${v}</text>`;
          });
        });
        lineIdxs.forEach((si) => {
          const s = series[si];
          const col = series.length === 1 ? (T.color("token:accent3", theme) || palette[1 % palette.length]) : serColor(s, si);
          const pts = cats.map((_, ci) => {
            const v = Number((s.values || [])[ci]) || 0;
            const px = padL + ci * step + step / 2;
            const py = padT + ph - ((v - minV) / span) * ph;
            return [px, py, v];
          });
          if (!pts.length) return;
          const d = pts.map((p, idx) => (idx === 0 ? "M" : "L") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join(" ");
          body += `<path d="${d}" fill="none" stroke="${col}" stroke-width="2.4" stroke-linejoin="round"/>`;
          pts.forEach(p => {
            body += `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="3.4" fill="${col}" stroke="#fff" stroke-width="1"/>`;
            if (n.showValues) body += `<text x="${p[0].toFixed(1)}" y="${(p[1] - 7).toFixed(1)}" fill="${textCol}" font-size="9" text-anchor="middle">${p[2]}</text>`;
          });
        });
      } else {
        series.forEach((s, si) => {
          const col = serColor(s, si);
          const pts = cats.map((_, ci) => {
            const v = Number((s.values || [])[ci]) || 0;
            const px = padL + (count === 1 ? pw / 2 : (ci / Math.max(1, count - 1)) * pw);
            const py = padT + ph - ((v - minV) / span) * ph;
            return [px, py, v];
          });
          if (!pts.length) return;
          const d = pts.map((p, idx) => (idx === 0 ? 'M' : 'L') + p[0].toFixed(1) + ' ' + p[1].toFixed(1)).join(' ');
          if (type === 'area') {
            const base = padT + ph;
            body += `<path d="${d} L ${pts[pts.length - 1][0]} ${base} L ${pts[0][0]} ${base} Z" fill="${col}" fill-opacity=".18"/>`;
          }
          body += `<path d="${d}" fill="none" stroke="${col}" stroke-width="2.2" stroke-linejoin="round"/>`;
          pts.forEach(p => {
            body += `<circle cx="${p[0]}" cy="${p[1]}" r="3" fill="${col}"/>`;
            if (n.showValues) body += `<text x="${p[0]}" y="${p[1] - 6}" fill="${textCol}" font-size="9" text-anchor="middle">${p[2]}</text>`;
          });
        });
      }
    }

    if (n.showLegend && series.length && type !== 'pie' && type !== 'doughnut') {
      const ly = H - 5;
      let lx = padL;
      if (type === 'waterfall') {
        const wfLeg = [
          ['Total', serColor(series[0] || {}, 0)],
          ['Increase', T.color('token:success', theme) || '#10AC84'],
          ['Decrease', T.color('token:danger', theme) || '#EE5253']
        ];
        wfLeg.forEach(([lbl, col]) => {
          body += `<rect x="${lx}" y="${ly - 8}" width="8" height="8" rx="2" fill="${col}"/><text x="${lx + 11}" y="${ly}" fill="${mutedCol}" font-size="10">${lbl}</text>`;
          lx += lbl.length * 6.5 + 26;
        });
      } else {
        series.forEach((s, si) => {
          const col = serColor(s, si);
          body += `<rect x="${lx}" y="${ly - 8}" width="8" height="8" rx="2" fill="${col}"/><text x="${lx + 11}" y="${ly}" fill="${mutedCol}" font-size="10">${U.esc(s.name || 'Series ' + (si + 1))}</text>`;
          lx += Math.min(120, String(s.name || 'Series').length * 6.5 + 26);
        });
      }
    }

    return `<svg class="chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${body}</svg>`;
  };

  /** Render a single non-frame node into HTML. ox/oy allow group-local offset from frame coords. */
  R.nodeHtml = function (n, theme, ox, oy) {
    if (n.visible === false) return '';
    ox = ox || 0; oy = oy || 0;
    const x = n.x - ox, y = n.y - oy;
    const fill = T.color(n.fill, theme);
    const stroke = T.color(n.stroke, theme);
    const sw = n.strokeWidth == null ? 1 : n.strokeWidth;
    const rot = n.rotation ? `transform:rotate(${n.rotation}deg);` : '';
    const op = (n.opacity != null && n.opacity !== 1) ? `opacity:${n.opacity};` : '';
    const sh = n.shadow ? 'box-shadow:0 8px 24px rgba(0,0,0,.18);' : '';
    const bindDot = n.bind && n.bind.dataset
      ? `<button type="button" class="bind-dot" data-bind-dataset="${U.esc(n.bind.dataset)}" title="Open ${U.esc(n.bind.dataset)} in Data Flow" aria-label="Open ${U.esc(n.bind.dataset)} in Data Flow">${BP.icon('link', true)}</button>`
      : '';
    const aiTextBadge = n.aiText && n.aiText.enabled
      ? `<div class="ai-text-badge" title="AI text prompt attached">${BP.icon('sparkles', true)}</div>`
      : '';
    const intentState = BP.intent ? BP.intent.classify(n) : '';
    const intentBadge = intentState
      ? `<div class="ai-visual-badge ${intentState}" title="${U.esc(intentState === 'applied' ? 'Visual intent applied' : intentState === 'build' ? 'Build will replace this visual from its intent' : 'AI update needed for this visual')}">${BP.icon(intentState === 'applied' ? 'check-circle' : 'sparkles', true)}</div>`
      : '';

    if (n.type === 'group') {
      const kids = (n.children || []).map(c => R.nodeHtml(c, theme, n.x, n.y)).join('');
      return `<div class="node n-group" data-id="${U.esc(n.id)}" style="left:${x}px;top:${y}px;width:${n.w}px;height:${n.h}px;${op}${rot}">${kids}</div>`;
    }

    if (n.type === 'line') {
      const w = Math.max(1, n.w), h = Math.max(1, n.h);
      const pad = 12;
      const x1 = pad, y1 = n.flipY ? h + pad : pad;
      const x2 = w + pad, y2 = n.flipY ? pad : h + pad;
      const col = stroke === 'transparent' ? T.color('token:border', theme) : stroke;
      const mid = 'ar_' + n.id;
      const defs = (n.arrowStart || n.arrowEnd)
        ? `<defs><marker id="${mid}" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M 0 1 L 10 5 L 0 9 z" fill="${col}"/></marker></defs>` : '';
      return `<div class="node n-line" data-id="${U.esc(n.id)}" style="left:${x}px;top:${y}px;width:${Math.max(n.w, 8)}px;height:${Math.max(n.h, 8)}px;${op}${rot}">
        <svg style="position:absolute;left:-${pad}px;top:-${pad}px;width:${w + pad * 2}px;height:${h + pad * 2}px;overflow:visible;pointer-events:none">
          ${defs}
          <line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${col}" stroke-width="${sw || 2}" stroke-linecap="round"${n.arrowStart ? ` marker-start="url(#${mid})"` : ''}${n.arrowEnd ? ` marker-end="url(#${mid})"` : ''}/>
        </svg>
      </div>`;
    }

    const ts = T.text(n, theme);
    const fontCss = `font-family:${T.cssFont(ts.family)};font-size:${ts.size}px;font-weight:${ts.weight};${ts.italic ? 'font-style:italic;' : ''}${ts.underline ? 'text-decoration:underline;' : ''}color:${ts.color};text-align:${ts.align};line-height:${ts.lineHeight};`;
    const borderCss = stroke && stroke !== 'transparent' && sw > 0 ? `border:${sw}px solid ${stroke};` : '';
    const radCss = n.type === 'ellipse' ? 'border-radius:50%;' : (n.radius ? `border-radius:${n.radius}px;` : '');

    if (n.type === 'text') {
      const txt = U.esc(T.params(n.text || ''));
      return `<div class="node n-text" data-id="${U.esc(n.id)}" style="left:${x}px;top:${y}px;width:${n.w}px;height:${n.h}px;background:${fill};${borderCss}${radCss}${op}${rot}${sh}">
        <div class="tx" style="${fontCss}justify-content:${valignCss(ts.valign)};padding:2px 4px">${txt}</div>${bindDot}${aiTextBadge}
      </div>`;
    }

    if (n.type === 'rect' || n.type === 'ellipse' || n.type === 'note') {
      const txt = n.text ? `<div class="tx" style="${fontCss}justify-content:${valignCss(n.type === 'note' ? 'top' : ts.valign)};padding:${n.type === 'note' ? '12px 14px' : '14px 16px'}">${U.esc(T.params(n.text))}</div>` : '';
      return `<div class="node n-${n.type}" data-id="${U.esc(n.id)}" style="left:${x}px;top:${y}px;width:${n.w}px;height:${n.h}px;background:${fill};${borderCss}${radCss}${op}${rot}${sh}">${txt}${bindDot}${aiTextBadge}</div>`;
    }

    if (n.type === 'image') {
      const inner = n.src
        ? `<img class="img" src="${U.esc(n.src)}" style="object-fit:${n.fit || 'cover'};display:block;${radCss}" draggable="false" />`
        : `<div class="img-ph">${BP.icon('image')}</div>`;
      return `<div class="node n-image" data-id="${U.esc(n.id)}" style="left:${x}px;top:${y}px;width:${n.w}px;height:${n.h}px;background:${fill};${borderCss}${radCss}overflow:hidden;${op}${rot}${sh}">${inner}${bindDot}${intentBadge}</div>`;
    }

    if (n.type === 'icon') {
      const color = T.color(n.color || 'token:primary', theme);
      const body = BP.iconPath(n.icon || 'chart');
      const sw = n.iconStroke == null ? 2 : n.iconStroke;
      return `<div class="node n-icon" data-id="${U.esc(n.id)}" style="left:${x}px;top:${y}px;width:${n.w}px;height:${n.h}px;${op}${rot}">
        <svg viewBox="0 0 24 24" fill="none" stroke="${color}" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>${aiTextBadge}
      </div>`;
    }

    if (n.type === 'kpi') {
      const muted = T.color('token:textMuted', theme);
      const trendCol = n.trend === 'down' ? T.color('token:danger', theme) : n.trend === 'flat' ? muted : T.color('token:success', theme);
      const val = U.esc(T.params(n.text || ''));
      const sub = U.esc(T.params(n.sub || ''));
      const delta = U.esc(T.params(n.delta || ''));
      return `<div class="node node-kpi" data-id="${U.esc(n.id)}" style="left:${x}px;top:${y}px;width:${n.w}px;height:${n.h}px;background:${fill};${borderCss}${radCss}${op}${rot}${sh};padding:14px 16px;display:flex;flex-direction:column;justify-content:${valignCss(ts.valign || 'middle')}">
        ${sub ? `<div style="font-family:${T.cssFont(theme.fonts.body)};font-size:12px;color:${muted};font-weight:500;margin-bottom:4px">${sub}</div>` : ''}
        <div class="kv" style="${fontCss}">${val}</div>
        ${delta ? `<div class="kd" style="font-family:${T.cssFont(theme.fonts.body)};color:${trendCol}">${delta}</div>` : ''}
        ${bindDot}
      </div>`;
    }

    if (n.type === 'chart') {
      const title = n.text ? `<div style="${fontCss}margin-bottom:6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${U.esc(T.params(n.text))}</div>` : '';
      return `<div class="node n-chart" data-id="${U.esc(n.id)}" style="left:${x}px;top:${y}px;width:${n.w}px;height:${n.h}px;background:${fill};${borderCss}${radCss}${op}${rot}${sh};padding:12px;display:flex;flex-direction:column">
        ${title}
        <div style="flex:1;min-height:0">${R.chartSvg(n, theme)}</div>
        ${bindDot}${intentBadge}
      </div>`;
    }

    if (n.type === 'table') {
      const thCfg = theme.tables || {};
      const hFill = T.color(n.headerFill || thCfg.headerFill || 'token:primary', theme);
      const hCol = T.color(n.headerColor || thCfg.headerText || '#FFFFFF', theme);
      const zFill = T.color(thCfg.zebraFill || 'token:light2', theme);
      const bCol = T.color(thCfg.border || 'token:border', theme);
      const txtCol = T.color('token:text', theme);
      const fSize = n.fontSize || Math.round((thCfg.fontSize || 10) * 4 / 3);
      const cols = n.columns || [];
      const rows = n.rows || [];
      const title = n.text ? `<div style="${fontCss}margin-bottom:6px">${U.esc(T.params(n.text))}</div>` : '';
      const thead = `<thead><tr>${cols.map(c => `<th style="background:${hFill};color:${hCol};border:1px solid ${bCol};font-weight:600">${U.esc(c)}</th>`).join('')}</tr></thead>`;
      const tbody = `<tbody>${rows.map((r, ri) => `<tr style="background:${n.zebra && ri % 2 === 1 ? zFill : 'transparent'};color:${txtCol}">${cols.map((_, ci) => `<td style="border:1px solid ${bCol}">${U.esc(r[ci] != null ? r[ci] : '')}</td>`).join('')}</tr>`).join('')}</tbody>`;
      return `<div class="node n-table" data-id="${U.esc(n.id)}" style="left:${x}px;top:${y}px;width:${n.w}px;height:${n.h}px;background:${fill};${borderCss}${radCss}${op}${rot}${sh};padding:10px;display:flex;flex-direction:column;overflow:visible">
        ${title}
        <div style="flex:1;overflow:hidden"><table style="font-family:${T.cssFont(theme.fonts.body)};font-size:${fSize}px">${thead}${tbody}</table></div>
        ${bindDot}
      </div>`;
    }

    return '';
  };

  /** Render the entire active page world. */
  R.world = function () {
    const world = document.getElementById('world');
    if (!world) return;
    const S = BP.state;
    const theme = T.theme();
    const pg = BP.page();
    const z = S.ui.zoom;
    world.style.transform = `translate(${S.ui.panX}px, ${S.ui.panY}px) scale(${z})`;

    const gridStep = (theme.spacing && theme.spacing.unit) ? theme.spacing.unit * 2 : 16;
    const html = (pg.nodes || []).map(n => {
      if (n.visible === false) return '';
      if (n.type === 'frame') {
        const bg = T.color(n.fill, theme);
        const sel = S.ui.selection.includes(n.id);
        const grid = S.ui.showGrid ? `<div class="frame-grid" style="background-size:${gridStep}px ${gridStep}px"></div>` : '';
        const requestedMode = S.ui.referenceMode || 'blueprint';
        const ref = n.reference && n.reference.src ? n.reference : null;
        const mode = ref ? (requestedMode === 'diff' && !ref.diffSrc ? 'blueprint' : requestedMode) : 'blueprint';
        let refHtml = '';
        if (ref && mode !== 'blueprint') {
          const refSrc = mode === 'diff' && ref.diffSrc ? ref.diffSrc : ref.src;
          const refUrl = /^(https?:|data:)/.test(refSrc) ? refSrc : (S.engine.base || '') + refSrc;
          const refOpacity = mode === 'overlay' ? Math.max(0, Math.min(1, Number(S.ui.referenceOpacity ?? 0.5))) : 1;
          refHtml = `<img class="frame-reference" src="${U.esc(refUrl)}" style="opacity:${refOpacity}" alt="Source reference" />`;
        }
        const hideKids = !!ref && (mode === 'original' || mode === 'diff');
        const logo = !hideKids && theme.logo && theme.logo.src ? R.logoHtml(theme.logo, n) : '';
        const kids = hideKids ? '' : (n.children || []).map(c => R.nodeHtml(c, theme, 0, 0)).join('');
        const inv = 1 / Math.max(0.25, z);
        return `<div class="frame-wrap" data-frame="${U.esc(n.id)}" style="left:${n.x}px;top:${n.y}px;width:${n.w}px;height:${n.h}px">
          <div class="frame-label${sel ? ' sel' : ''}" data-frame-label="${U.esc(n.id)}" style="transform:scale(${inv});font-size:12px">
            <span>${U.esc(n.name)}</span><span class="role">${U.esc(n.role || '')}</span>
          </div>
          <div class="frame-body${n.clip !== false ? ' clip' : ''}" data-id="${U.esc(n.id)}" style="background:${bg}">${refHtml}${kids}${logo}${grid}</div>
        </div>`;
      }
      return R.nodeHtml(n, theme, 0, 0);
    }).join('');
    world.innerHTML = html;
    R.overlay();
    if (BP.textbar && BP.textbar.update) BP.textbar.update();
  };

  R.logoHtml = function (logo, frame) {
    const pos = logo.placement || 'top-right';
    const m = 18;
    const st = pos === 'top-left' ? `left:${m}px;top:${m}px`
      : pos === 'bottom-left' ? `left:${m}px;bottom:${m}px`
      : pos === 'bottom-right' ? `right:${m}px;bottom:${m}px`
      : `right:${m}px;top:${m}px`;
    return `<img src="${U.esc(logo.src)}" style="position:absolute;${st};max-height:36px;max-width:140px;object-fit:contain;pointer-events:none;opacity:.92" />`;
  };

  /** Convert world coords to viewport-local screen coords. */
  R.toScreen = (wx, wy) => ({
    x: wx * BP.state.ui.zoom + BP.state.ui.panX,
    y: wy * BP.state.ui.zoom + BP.state.ui.panY
  });

  /** Render selection handles, hover box, marquee and alignment guides in screen space. */
  R.overlay = function (extra) {
    const ov = document.getElementById('overlay');
    if (!ov) return;
    const S = BP.state;
    const z = S.ui.zoom;
    const px = S.ui.panX, py = S.ui.panY;
    const sx = (v) => v * z + px;
    const sy = (v) => v * z + py;
    let html = '';

    // hover highlight
    if (extra && extra.hoverId && !S.ui.selection.includes(extra.hoverId)) {
      const hn = BP.node(extra.hoverId);
      if (hn) {
        const b = BP.abs(hn);
        html += `<div class="sel-box hover" style="left:${sx(b.x)}px;top:${sy(b.y)}px;width:${Math.max(2, b.w * z)}px;height:${Math.max(2, b.h * z)}px"></div>`;
      }
    }

    // selection
    const selNodes = S.ui.selection.map(id => BP.node(id)).filter(Boolean);
    if (selNodes.length) {
      let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
      selNodes.forEach(n => {
        const b = BP.abs(n);
        x1 = Math.min(x1, b.x); y1 = Math.min(y1, b.y);
        x2 = Math.max(x2, b.x + b.w); y2 = Math.max(y2, b.y + b.h);
        if (selNodes.length > 1) {
          html += `<div class="sel-box multi-child" style="left:${sx(b.x)}px;top:${sy(b.y)}px;width:${Math.max(2, b.w * z)}px;height:${Math.max(2, b.h * z)}px"></div>`;
        }
      });
      const bx = sx(x1), by = sy(y1), bw = Math.max(2, (x2 - x1) * z), bh = Math.max(2, (y2 - y1) * z);
      const locked = selNodes.every(n => n.locked);
      html += `<div class="sel-box" style="left:${bx}px;top:${by}px;width:${bw}px;height:${bh}px"></div>`;
      if (!locked) {
        const hs = [
          ['nw', bx, by, 'nwse-resize'], ['n', bx + bw / 2, by, 'ns-resize'], ['ne', bx + bw, by, 'nesw-resize'],
          ['e', bx + bw, by + bh / 2, 'ew-resize'], ['se', bx + bw, by + bh, 'nwse-resize'], ['s', bx + bw / 2, by + bh, 'ns-resize'],
          ['sw', bx, by + bh, 'nesw-resize'], ['w', bx, by + bh / 2, 'ew-resize']
        ];
        hs.forEach(([k, hx, hy, cur]) => {
          html += `<div class="handle" data-handle="${k}" style="left:${hx}px;top:${hy}px;cursor:${cur}"></div>`;
        });
      }
      html += `<div class="size-tag" style="left:${bx + bw / 2}px;top:${by + bh + 8}px">${Math.round(x2 - x1)} × ${Math.round(y2 - y1)}</div>`;
    }

    // smart alignment guides
    if (extra && extra.guides) {
      extra.guides.forEach(g => {
        if (g.dir === 'v') {
          html += `<div class="guide v" style="left:${sx(g.pos)}px;top:${sy(g.from)}px;height:${Math.max(1, (g.to - g.from) * z)}px"></div>`;
        } else {
          html += `<div class="guide h" style="left:${sx(g.from)}px;top:${sy(g.pos)}px;width:${Math.max(1, (g.to - g.from) * z)}px"></div>`;
        }
      });
    }

    // marquee
    if (extra && extra.marquee) {
      const m = extra.marquee;
      html += `<div class="marquee" style="left:${m.x}px;top:${m.y}px;width:${m.w}px;height:${m.h}px"></div>`;
    }

    ov.innerHTML = html;
  };
})();
