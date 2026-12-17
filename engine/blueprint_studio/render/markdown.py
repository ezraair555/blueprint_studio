"""Markdown specification renderer -> ``BLUEPRINT.md``."""

from __future__ import annotations

import json
from typing import Any

from ..intents import visual_intent_status
from ..model import ALL_FORMATS, flatten_nodes, resolve_color, resolve_font


def _md_escape(val: Any) -> str:
    return str(val if val is not None else "").replace("|", "\\|").replace("\n", " ")


def _summarize_style(node: dict[str, Any], theme: dict[str, Any]) -> str:
    parts: list[str] = []
    if node.get("textStyle"):
        parts.append(f"style={node['textStyle']}")
    if node.get("fontSize"):
        parts.append(f"{node['fontSize']}px")
    if node.get("fontWeight"):
        parts.append(f"w{node['fontWeight']}")
    if node.get("italic"):
        parts.append("italic")
    if node.get("underline"):
        parts.append("underline")
    fill = node.get("fill")
    if fill and fill != "transparent":
        parts.append(f"fill={fill}")
    col = node.get("color")
    if col:
        parts.append(f"color={col}")
    if node.get("type") == "chart":
        parts.append(f"chart={node.get('chartType', 'column')}")
    if node.get("type") == "icon":
        parts.append(f"icon={node.get('icon', '')}")
    return ", ".join(parts) or "default"


def _summarize_bind(bind: Any) -> str:
    if not isinstance(bind, dict) or not bind.get("dataset"):
        return "—"
    ds = bind["dataset"]
    if bind.get("column"):
        return f"`{ds}.{bind['column']}` ({bind.get('agg', 'first')}, fmt `{bind.get('format', '')}`)"
    if bind.get("columns"):
        return f"`{ds}` cols={bind['columns']} (limit {bind.get('limit', 25)})"
    if bind.get("categoryColumn") or bind.get("valueColumns"):
        return f"`{ds}` x=`{bind.get('categoryColumn')}` y={bind.get('valueColumns')}"
    return f"`{ds}`"


def render_markdown(
    blueprint: dict[str, Any],
    constitution: dict[str, Any] | None = None,
    data_rules_markdown: str | None = None,
) -> str:
    """Render a complete human- and AI-readable ``BLUEPRINT.md`` specification."""
    meta = blueprint.get("meta") or {}
    brief = blueprint.get("brief") or {}
    params = blueprint.get("params") or []
    theme = blueprint.get("theme") or {}
    pages = blueprint.get("pages") or []
    pipe = blueprint.get("pipeline") or {}
    outputs = blueprint.get("outputs") or {}
    slug = meta.get("slug") or "blueprint"

    lines: list[str] = [
        f"# {meta.get('name', 'Blueprint Specification')}",
        "",
        f"> **Schema**: `{blueprint.get('schema', 'blueprint-studio/2')}` · "
        f"**Slug**: `{slug}` · **Version**: `{meta.get('version', '1.0.0')}` · "
        f"**Author**: {meta.get('author') or '—'} · **Updated**: `{meta.get('updated', '')}`",
        "",
    ]
    if constitution:
        digest = str(constitution.get("sha256", ""))[:12]
        version = constitution.get("version", "1.0.0")
        source = constitution.get("source", "unknown")
        lines.extend(
            [
                f"> **Workspace Constitution v{version}** — [constitution.md](./constitution.md) "
                f"(`sha256:{digest}`, source: `{source}`). This bundle is governed by "
                "the workspace constitution; project-specific rules may add constraints "
                "but must not weaken it.",
                "",
            ]
        )

    if meta.get("description"):
        lines.extend([meta["description"], ""])

    # 1. Brief
    lines.extend(["## 1. Design Brief", ""])
    brief_rows = [
        ("Idea / Goal", brief.get("idea") or "—"),
        ("Audience", brief.get("audience") or "—"),
        ("Tone", brief.get("tone") or "—"),
        ("AI Rules", brief.get("aiRules") or "—"),
        ("Notes", brief.get("notes") or "—"),
    ]
    lines.append("| Field | Details |")
    lines.append("| :--- | :--- |")
    for k, v in brief_rows:
        lines.append(f"| **{k}** | {_md_escape(v)} |")
    lines.append("")

    # 2. Parameters
    lines.extend(["## 2. Parameters", ""])
    if params:
        lines.append("| Name | Type | Default | Description |")
        lines.append("| :--- | :--- | :--- | :--- |")
        for p in params:
            lines.append(
                f"| `{p.get('name')}` | `{p.get('type', 'string')}` | `{_md_escape(p.get('default', ''))}` | {_md_escape(p.get('description', ''))} |"
            )
    else:
        lines.append("_No parameters defined._")
    lines.append("")

    # 3. Theme Summary
    slide_cfg = theme.get("slide") or {}
    page_cfg = theme.get("page") or {}
    lines.extend(
        [
            "## 3. Theme Summary",
            "",
            f"- **Theme**: {theme.get('name', 'Blueprint Default')} (`{theme.get('id', 'blueprint_default')}` v{theme.get('version', '1.0')}) — see [THEME.md](./THEME.md) for full brand rules & tokens.",
            f"- **Brand Colors**: Primary `{resolve_color('token:primary', theme)}` · Secondary `{resolve_color('token:secondary', theme)}` · Text `{resolve_color('token:text', theme)}` · Background `{resolve_color('token:background', theme)}`",
            f"- **Chart Palette**: {', '.join(f'`{c}`' for c in (theme.get('chartPalette') or []))}",
            f"- **Fonts**: Heading `{resolve_font('token:heading', theme)}` · Body `{resolve_font('token:body', theme)}` · Mono `{resolve_font('token:mono', theme)}`",
            f"- **Dimensions**: Slide `{slide_cfg.get('w', 1280)}×{slide_cfg.get('h', 720)}px` · Page `{page_cfg.get('size', 'letter')}` (`{page_cfg.get('w', 816)}×{page_cfg.get('h', 1056)}px`)",
            f"- **Voice**: {theme.get('voice') or '—'}",
            "",
        ]
    )

    # 4. Pages & Frames
    lines.extend(["## 4. Pages, Frames & Layers", ""])
    all_notes: list[tuple[str, str, str]] = []  # (location, author/name, text)
    ai_text_prompts: list[tuple[str, str, str, str, str, str, str]] = []
    ai_text_boxes: list[tuple[str, str, str, str, str, str]] = []
    visual_intents: list[tuple[str, str, str, str, str, str]] = []

    for page in pages:
        lines.append(f"### Page: {page.get('name', 'Page')} (`{page.get('id', '')}`)")
        lines.append("")
        frames = [n for n in (page.get("nodes") or []) if n.get("type") == "frame"]
        if not frames:
            lines.append("_No artboard frames on this page._")
            lines.append("")
            continue
        for frame in frames:
            exp = frame.get("export") or {}
            enabled_fmts = [k for k, v in exp.items() if v]
            lines.append(
                f"#### Frame: {frame.get('name', 'Frame')} (`{frame.get('id', '')}`)"
            )
            lines.append(
                f"- **Role**: `{frame.get('role', 'slide')}` · **Preset**: `{frame.get('preset', 'custom')}` · "
                f"**Size**: `{int(frame.get('w', 0))}×{int(frame.get('h', 0))}px` · "
                f"**Fill**: `{frame.get('fill', 'token:background')}` · "
                f"**Export**: {', '.join(f'`{f}`' for f in enabled_fmts) or 'none'}"
            )
            if frame.get("notes"):
                lines.append(f"- **Frame Notes**: {frame['notes']}")
                all_notes.append((f"{page.get('name')} / {frame.get('name')}", "Frame Notes", str(frame["notes"])))
            lines.append("")

            children = flatten_nodes(frame.get("children") or [], include_hidden=True, include_notes=True)
            render_nodes = []
            for ch in children:
                if ch.get("type") == "note":
                    all_notes.append(
                        (
                            f"{page.get('name')} / {frame.get('name')}",
                            str(ch.get("name") or "Sticky Note"),
                            str(ch.get("text") or ""),
                        )
                    )
                else:
                    render_nodes.append(ch)

            if render_nodes:
                lines.append("| ID | Type | Name | Geometry (x,y,w×h) | Content / Style | Binding | Intent | AI text | AI directions |")
                lines.append("| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |")
                for nd in render_nodes:
                    geom = f"{int(nd.get('x', 0))},{int(nd.get('y', 0))},{int(nd.get('w', 0))}×{int(nd.get('h', 0))}"
                    txt = str(nd.get("text") or nd.get("sub") or "")
                    if len(txt) > 48:
                        txt = txt[:45] + "..."
                    style_info = _summarize_style(nd, theme)
                    content_col = f"{_md_escape(txt)} ({style_info})" if txt else style_info
                    ai = nd.get("aiText") if isinstance(nd.get("aiText"), dict) else {}
                    ai_enabled = bool(ai.get("enabled"))
                    intent_state = visual_intent_status(nd)
                    ai_cell = "no"
                    if intent_state == "build":
                        ai_cell = "BUILD"
                        ai_direction = "Build will replace this visual automatically from its intent."
                    elif intent_state == "ai":
                        ai_cell = "YES · pending"
                        ai_direction = (
                            "AI must generate a replacement visual. This intent is included in "
                            "ai_prompts.json; answer with image_path or a chart object."
                        )
                    elif intent_state == "applied":
                        ai_cell = "APPLIED"
                        ai_direction = "Visual intent applied; this is the generated replacement."
                    elif ai_enabled:
                        direction_parts = [
                            f"Prompt: {ai.get('prompt') or '—'}",
                            f"Context: {ai.get('context') or '—'}",
                            f"Target: {ai.get('target') or '—'}",
                            f"Criteria: {ai.get('criteria') or '—'}",
                        ]
                        ai_cell = "YES"
                        ai_direction = " · ".join(direction_parts)
                    elif str(nd.get("intent") or "").strip():
                        ai_cell = "INTENT"
                        ai_direction = "Build/agent instruction attached; not a static element."
                    else:
                        ai_direction = (
                            "Static text; no AI generation"
                            if nd.get("type") in {"text", "rect", "ellipse", "note"}
                            else "Static element; no AI generation"
                        )
                    if intent_state in {"build", "ai", "applied"}:
                        visual_intents.append(
                            (
                                f"{page.get('name')} / {frame.get('name')}",
                                str(nd.get("id") or ""),
                                str(nd.get("name") or nd.get("type") or ""),
                                str(nd.get("type") or ""),
                                str(nd.get("intent") or ""),
                                intent_state,
                            )
                        )
                    lines.append(
                        f"| `{nd.get('id')}` | `{nd.get('type')}` | {_md_escape(nd.get('name', ''))} | `{geom}` | "
                        f"{content_col} | {_summarize_bind(nd.get('bind'))} | {_md_escape(nd.get('intent', '')) or '—'} | "
                        f"{ai_cell} | {_md_escape(ai_direction)} |"
                    )
                    if nd.get("type") in {"text", "rect", "ellipse", "note"}:
                        ai_text_boxes.append(
                            (
                                f"{page.get('name')} / {frame.get('name')}",
                                str(nd.get("name") or nd.get("type") or ""),
                                str(nd.get("id") or ""),
                                "YES" if ai_enabled else "no",
                                ai_direction,
                                str(nd.get("text") or ""),
                            )
                        )
                    if ai_enabled and any(
                        str(ai.get(k) or "").strip() for k in ("prompt", "context", "target", "criteria")
                    ):
                        ai_text_prompts.append(
                            (
                                f"{page.get('name')} / {frame.get('name')}",
                                str(nd.get("id") or ""),
                                str(nd.get("name") or nd.get("type") or ""),
                                str(ai.get("prompt") or ""),
                                str(ai.get("context") or ""),
                                str(ai.get("target") or ""),
                                str(ai.get("criteria") or ""),
                            )
                        )
                lines.append("")

    if ai_text_prompts:
        lines.extend(
            [
                "### AI Text Generation Prompts",
                "",
                "These text layers are marked for AI generation. Use the prompt, context, target answer, and criteria "
                "together; the current layer text is only a static fallback. Do not invent numbers outside the cited "
                "datasets and parameters.",
                "",
                "| Location | Layer ID | Layer | Generation prompt | Context to review | Target answer | Criteria / constraints |",
                "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for location, layer_id, name, prompt, context, target, criteria in ai_text_prompts:
            lines.append(
                f"| {_md_escape(location)} | `{_md_escape(layer_id)}` | {_md_escape(name)} | "
                f"{_md_escape(prompt) or '—'} | {_md_escape(context) or '—'} | "
                f"{_md_escape(target) or '—'} | {_md_escape(criteria) or '—'} |"
            )
        lines.append("")

    if ai_text_boxes:
        lines.extend(
            [
                "### AI Text Box Instructions",
                "",
                "Every text-capable box is listed below. `YES` means an AI writer must replace the "
                "fallback text using the directions in that row; `no` means the text is static.",
                "",
                "| Location | Text box | Node ID | AI generate? | Directions for the AI writer | Fallback text |",
                "| :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for location, name, node_id, generate, directions, fallback in ai_text_boxes:
            lines.append(
                f"| {_md_escape(location)} | {_md_escape(name)} | `{_md_escape(node_id)}` | "
                f"{generate} | {_md_escape(directions)} | {_md_escape(fallback) or '—'} |"
            )
        lines.append("")

    visual_queue = [item for item in visual_intents if item[5] == "ai"]
    if visual_queue:
        lines.extend(
            [
                "### AI Visual Generation Queue",
                "",
                "These visual layers need an AI-generated replacement. Export "
                "`ai_prompts.json`, generate each image under `assets/`, and return "
                "its relative `image_path` (or a `chart` object) in `ai_answers.json`.",
                "",
                "| Location | Node ID | Visual | Type | Intent | Status |",
                "| :--- | :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for location, node_id, name, node_type, intent, state in visual_queue:
            lines.append(
                f"| {_md_escape(location)} | `{_md_escape(node_id)}` | {_md_escape(name)} | "
                f"`{_md_escape(node_type)}` | {_md_escape(intent)} | {_md_escape(state)} |"
            )
        lines.append("")

    # 5. Designer Notes
    lines.extend(["## 5. Designer & Speaker Notes", ""])
    if all_notes:
        lines.append("| Location | Source | Note |")
        lines.append("| :--- | :--- | :--- |")
        for loc, src, body in all_notes:
            lines.append(f"| {_md_escape(loc)} | {_md_escape(src)} | {_md_escape(body)} |")
    else:
        lines.append("_No designer or speaker notes._")
    lines.append("")

    # 6. Data Pipeline
    lines.extend(["## 6. Data Pipeline (ELT)", ""])
    p_nodes = pipe.get("nodes") or []
    p_edges = pipe.get("edges") or []
    if p_nodes:
        lines.append(f"Engine: `{pipe.get('engine', 'duckdb')}` — generated script: [`pipeline.py`](./pipeline.py)")
        lines.append("")
        lines.append("```mermaid")
        lines.append("flowchart LR")
        for pn in p_nodes:
            nid = pn.get("id", "n")
            lbl = f"{pn.get('name', nid)} ({pn.get('kind', '')}.{pn.get('op', '')})"
            lines.append(f'    {nid}["{lbl}"]')
        for pe in p_edges:
            lines.append(f"    {pe.get('from')} --> {pe.get('to')}")
        lines.append("```")
        lines.append("")
        lines.append("| ID | Kind | Op | Relation Name | Config | Note |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
        for pn in p_nodes:
            cfg = pn.get("config") or {}
            # Compact inline rows summary so the table stays clean
            cfg_disp = dict(cfg)
            if "rows" in cfg_disp and isinstance(cfg_disp["rows"], list):
                cfg_disp["rows"] = f"<{len(cfg_disp['rows'])} inline rows>"
            cfg_str = json.dumps(cfg_disp, ensure_ascii=False)
            if len(cfg_str) > 90:
                cfg_str = cfg_str[:87] + "..."
            lines.append(
                f"| `{pn.get('id')}` | `{pn.get('kind')}` | `{pn.get('op')}` | `{pn.get('name')}` | "
                f"`{_md_escape(cfg_str)}` | {_md_escape(pn.get('note', '')) or '—'} |"
            )
    else:
        lines.append("_No data pipeline configured._")
    lines.append("")

    # 7. Outputs & Build Commands
    lines.extend(["## 7. Outputs & Build Commands", ""])
    lines.append("| Format | Enabled | Artifact |")
    lines.append("| :--- | :--- | :--- |")
    ext_map = {
        "pdf": f"{slug}.pdf",
        "pptx": f"{slug}.pptx",
        "docx": f"{slug}.docx",
        "xlsx": f"{slug}.xlsx",
        "html": f"{slug}.html",
        "markdown": "BLUEPRINT.md",
    }
    for fmt in ALL_FORMATS:
        en = bool((outputs.get(fmt) or {}).get("enabled", True))
        lines.append(f"| `{fmt}` | {'Yes' if en else 'No'} | `{ext_map[fmt]}` |")

    lines.extend(
        [
            "",
            "### Build Commands",
            "",
            "```bash",
            "# Run the ELT pipeline standalone",
            "python pipeline.py",
            "",
            "# Build all enabled outputs from the bundle",
            "python build_all.py",
            "",
            "# Or run via the Blueprint Studio CLI",
            f"python -m blueprint_studio build blueprint.json --out ./output --formats {','.join(f for f in ALL_FORMATS if (outputs.get(f) or {}).get('enabled', True))}",
            "```",
            "",
        ]
    )

    if data_rules_markdown and str(data_rules_markdown).strip():
        rules_body = str(data_rules_markdown).strip()
        # The global file starts with its own H1; nest its sections below ours.
        if rules_body.startswith("# "):
            rules_body = rules_body.split("\n", 1)[1].lstrip() if "\n" in rules_body else ""
        lines.extend(
            [
                "## 8. Global Data Rules",
                "",
                "These rules apply to every project. Project-specific AI Rules may add",
                "constraints but must not weaken them.",
                "",
                rules_body,
                "",
            ]
        )
    return "\n".join(lines)
