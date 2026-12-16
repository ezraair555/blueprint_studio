"""Canonical Airflow DAG graph model + two-way Mermaid parser/exporter.

Keeps three representations in lockstep with zero external dependencies:
  1. Canonical graph JSON (blueprint.airflow.graph: direction, nodes, edges)
  2. Mermaid flowchart syntax (flowchart LR / TD) -- two-way parse & export
  3. Visual card layout metadata (topological layers + cycle detection)
"""

from __future__ import annotations

import copy
import re
from collections import deque
from typing import Any

TASK_KINDS: list[dict[str, str]] = [
    {"kind": "params", "label": "Resolve Params", "badge": "PARAMS", "color": "#38bdf8", "shape": "stadium"},
    {"kind": "pipeline", "label": "Data Pipeline", "badge": "PIPELINE", "color": "#a78bfa", "shape": "cylinder"},
    {"kind": "ai_text", "label": "AI Text Briefs", "badge": "AI TEXT", "color": "#f472b6", "shape": "rect"},
    {"kind": "build", "label": "Build Documents", "badge": "BUILD", "color": "#34d399", "shape": "rect"},
    {"kind": "publish", "label": "Verify & Publish", "badge": "PUBLISH", "color": "#fbbf24", "shape": "stadium"},
    {"kind": "sensor", "label": "Data / File Sensor", "badge": "SENSOR", "color": "#60a5fa", "shape": "subroutine"},
    {"kind": "branch", "label": "QA / Decision Gate", "badge": "GATE", "color": "#fb923c", "shape": "diamond"},
    {"kind": "python", "label": "Python Task", "badge": "PYTHON", "color": "#2dd4bf", "shape": "rect"},
    {"kind": "bash", "label": "Shell / CLI Task", "badge": "BASH", "color": "#94a3b8", "shape": "rect"},
    {"kind": "notify", "label": "Notify / Webhook", "badge": "NOTIFY", "color": "#c084fc", "shape": "stadium"},
]

VALID_TASK_KINDS = {t["kind"] for t in TASK_KINDS}

FLOW_TEMPLATES: dict[str, dict[str, Any]] = {
    "standard_linear": {
        "id": "standard_linear",
        "label": "Standard 5-Step Pipeline",
        "description": "Resolve Params -> Data Pipeline -> AI Text -> Build Documents -> Verify & Publish",
        "graph": {
            "direction": "LR",
            "nodes": [
                {"id": "resolve_params", "label": "Resolve Params", "kind": "params", "config": {}},
                {"id": "run_data_pipeline", "label": "Run Data Pipeline", "kind": "pipeline", "config": {}},
                {"id": "prepare_ai_text", "label": "Prepare AI Text", "kind": "ai_text", "config": {}},
                {"id": "build_documents", "label": "Build Documents", "kind": "build", "config": {"formats": []}},
                {"id": "verify_and_publish", "label": "Verify & Publish", "kind": "publish", "config": {}},
            ],
            "edges": [
                {"from": "resolve_params", "to": "run_data_pipeline", "label": ""},
                {"from": "run_data_pipeline", "to": "prepare_ai_text", "label": ""},
                {"from": "prepare_ai_text", "to": "build_documents", "label": ""},
                {"from": "build_documents", "to": "verify_and_publish", "label": ""},
            ],
        },
    },
    "parallel_formats": {
        "id": "parallel_formats",
        "label": "Parallel Multi-Format Fan-Out",
        "description": "Fan out PDF, PPTX, and XLSX builds in parallel, then fan in to Verify & Notify",
        "graph": {
            "direction": "LR",
            "nodes": [
                {"id": "resolve_params", "label": "Resolve Params", "kind": "params", "config": {}},
                {"id": "run_data_pipeline", "label": "Run Data Pipeline", "kind": "pipeline", "config": {}},
                {"id": "prepare_ai_text", "label": "Prepare AI Text", "kind": "ai_text", "config": {}},
                {"id": "build_pdf", "label": "Build PDF", "kind": "build", "config": {"formats": ["pdf"]}},
                {"id": "build_pptx", "label": "Build PPTX", "kind": "build", "config": {"formats": ["pptx"]}},
                {"id": "build_xlsx", "label": "Build XLSX", "kind": "build", "config": {"formats": ["xlsx"]}},
                {"id": "verify_and_publish", "label": "Verify & Publish", "kind": "publish", "config": {}},
                {"id": "notify_stakeholders", "label": "Notify Stakeholders", "kind": "notify", "config": {"message": "Report bundle published"}},
            ],
            "edges": [
                {"from": "resolve_params", "to": "run_data_pipeline", "label": ""},
                {"from": "run_data_pipeline", "to": "prepare_ai_text", "label": ""},
                {"from": "prepare_ai_text", "to": "build_pdf", "label": ""},
                {"from": "prepare_ai_text", "to": "build_pptx", "label": ""},
                {"from": "prepare_ai_text", "to": "build_xlsx", "label": ""},
                {"from": "build_pdf", "to": "verify_and_publish", "label": ""},
                {"from": "build_pptx", "to": "verify_and_publish", "label": ""},
                {"from": "build_xlsx", "to": "verify_and_publish", "label": ""},
                {"from": "verify_and_publish", "to": "notify_stakeholders", "label": ""},
            ],
        },
    },
    "sensor_qa_notify": {
        "id": "sensor_qa_notify",
        "label": "Sensor + QA Gate + Notify",
        "description": "Wait for source data, run pipeline, check QA gate, build deliverables, publish & alert",
        "graph": {
            "direction": "LR",
            "nodes": [
                {"id": "wait_for_source_data", "label": "Wait for Source Data", "kind": "sensor", "config": {"path": "data"}},
                {"id": "resolve_params", "label": "Resolve Params", "kind": "params", "config": {}},
                {"id": "run_data_pipeline", "label": "Run Data Pipeline", "kind": "pipeline", "config": {}},
                {"id": "qa_gate", "label": "Data Quality Gate", "kind": "branch", "config": {"condition": "rows > 0"}},
                {"id": "build_documents", "label": "Build Documents", "kind": "build", "config": {"formats": []}},
                {"id": "verify_and_publish", "label": "Verify & Publish", "kind": "publish", "config": {}},
                {"id": "notify_stakeholders", "label": "Notify Stakeholders", "kind": "notify", "config": {"message": "QA passed & report built"}},
            ],
            "edges": [
                {"from": "wait_for_source_data", "to": "resolve_params", "label": "ready"},
                {"from": "resolve_params", "to": "run_data_pipeline", "label": ""},
                {"from": "run_data_pipeline", "to": "qa_gate", "label": ""},
                {"from": "qa_gate", "to": "build_documents", "label": "pass"},
                {"from": "build_documents", "to": "verify_and_publish", "label": ""},
                {"from": "verify_and_publish", "to": "notify_stakeholders", "label": ""},
            ],
        },
    },
}


def sanitize_task_id(raw: str, fallback: str = "task") -> str:
    s = re.sub(r"[^A-Za-z0-9_]+", "_", str(raw or "").strip().lower()).strip("_")
    if not s:
        s = fallback
    if not s[0].isalpha():
        s = f"t_{s}"
    return s[:64]


def default_airflow_graph() -> dict[str, Any]:
    return copy.deepcopy(FLOW_TEMPLATES["standard_linear"]["graph"])


def _infer_kind_and_config(tid: str, label: str, shape: str = "rect") -> tuple[str, dict[str, Any]]:
    low = f"{tid} {label}".lower()
    if shape == "diamond" or any(w in low for w in ("gate", "branch", "check", "qa_", "validate", "decision")):
        return "branch", {"condition": "ok"}
    if shape == "cylinder" or any(w in low for w in ("pipeline", "etl", "elt", "duckdb", "transform", "extract")):
        return "pipeline", {}
    if shape == "subroutine" or any(w in low for w in ("sensor", "wait_for", "watch", "poll")):
        return "sensor", {"path": "data"}
    if any(w in low for w in ("param", "config", "resolve_param")):
        return "params", {}
    if any(w in low for w in ("ai_text", "ai_brief", "ai_prompt", "ai_answer", "narrative")):
        return "ai_text", {}
    if any(w in low for w in ("notify", "alert", "email", "slack", "webhook", "teams")):
        return "notify", {"message": label or tid}
    if any(w in low for w in ("publish", "verify", "upload", "deliver", "archive")):
        return "publish", {}
    if any(w in low for w in ("bash", "shell", "cli", "script_sh")):
        return "bash", {"command": f"echo 'Running {tid}'"}
    if any(w in low for w in ("build", "render", "export", "pdf", "pptx", "docx", "xlsx", "html")):
        fmts = []
        for f in ("pdf", "pptx", "docx", "xlsx", "html", "md"):
            if re.search(rf"(^|[^a-z]){f}($|[^a-z])", low):
                fmts.append(f)
        return "build", {"formats": fmts}
    return "python", {"code": f"print('Executed {tid}')"}


def topological_order(graph: dict[str, Any]) -> list[str]:
    nodes = [n["id"] for n in (graph.get("nodes") or [])]
    node_set = set(nodes)
    indeg: dict[str, int] = {nid: 0 for nid in nodes}
    adj: dict[str, list[str]] = {nid: [] for nid in nodes}
    for e in (graph.get("edges") or []):
        u, v = e.get("from"), e.get("to")
        if u in node_set and v in node_set and u != v:
            adj[u].append(v)
            indeg[v] += 1

    q = deque([nid for nid in nodes if indeg[nid] == 0])
    order: list[str] = []
    while q:
        u = q.popleft()
        order.append(u)
        for v in adj[u]:
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)

    if len(order) != len(nodes):
        remaining = [nid for nid in nodes if nid not in set(order)]
        raise ValueError(f"Airflow DAG contains a cycle involving: {', '.join(remaining)}")
    return order


def compute_layers(graph: dict[str, Any]) -> dict[str, int]:
    order = topological_order(graph)
    preds: dict[str, list[str]] = {nid: [] for nid in order}
    for e in (graph.get("edges") or []):
        u, v = e.get("from"), e.get("to")
        if u in preds and v in preds and u != v:
            preds[v].append(u)
    layers: dict[str, int] = {}
    for nid in order:
        layers[nid] = 0 if not preds[nid] else (1 + max(layers[p] for p in preds[nid]))
    return layers


def normalize_airflow_graph(raw: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(raw, dict) or not (raw.get("nodes") or []):
        base = default_airflow_graph()
    else:
        base = raw

    direction = str(base.get("direction") or "LR").strip().upper()
    if direction not in {"LR", "TD", "TB", "RL"}:
        direction = "LR"
    if direction == "TB":
        direction = "TD"

    seen: set[str] = set()
    nodes: list[dict[str, Any]] = []
    id_remap: dict[str, str] = {}
    for idx, item in enumerate(base.get("nodes") or []):
        if not isinstance(item, dict):
            continue
        orig_id = str(item.get("id") or f"task_{idx + 1}")
        tid = sanitize_task_id(orig_id, fallback=f"task_{idx + 1}")
        base_tid = tid
        n_dup = 2
        while tid in seen:
            tid = f"{base_tid}_{n_dup}"
            n_dup += 1
        seen.add(tid)
        id_remap[orig_id] = tid
        id_remap[tid] = tid

        label = str(item.get("label") or tid.replace("_", " ").title()).strip() or tid
        kind = str(item.get("kind") or "").strip().lower()
        cfg = dict(item.get("config") or {}) if isinstance(item.get("config"), dict) else {}
        if kind not in VALID_TASK_KINDS:
            inferred_kind, inferred_cfg = _infer_kind_and_config(tid, label)
            kind = inferred_kind
            for k, v in inferred_cfg.items():
                cfg.setdefault(k, v)
        nodes.append({"id": tid, "label": label, "kind": kind, "config": cfg})

    if not nodes:
        return normalize_airflow_graph(default_airflow_graph())

    edges: list[dict[str, str]] = []
    seen_edges: set[tuple[str, str]] = set()
    for e in (base.get("edges") or []):
        if not isinstance(e, dict):
            continue
        u_raw = str(e.get("from") or e.get("source") or "").strip()
        v_raw = str(e.get("to") or e.get("target") or "").strip()
        u = id_remap.get(u_raw) or id_remap.get(sanitize_task_id(u_raw))
        v = id_remap.get(v_raw) or id_remap.get(sanitize_task_id(v_raw))
        if not u or not v or u == v:
            continue
        if (u, v) in seen_edges:
            continue
        seen_edges.add((u, v))
        edges.append({"from": u, "to": v, "label": str(e.get("label") or "").strip()})

    out = {"direction": direction, "nodes": nodes, "edges": edges}
    layers = compute_layers(out)
    for n in out["nodes"]:
        n["layer"] = layers.get(n["id"], 0)
    return out


# ---------------------------------------------------------------------------
# Mermaid Export (Canonical Graph -> Mermaid flowchart)
# ---------------------------------------------------------------------------

def _mermaid_node_decl(node: dict[str, Any]) -> str:
    tid = node["id"]
    lbl = str(node.get("label") or tid).replace('"', "'").replace("\n", " ").strip()
    kind = node.get("kind") or "python"
    if kind == "branch":
        return f'{tid}{{"{lbl}"}}'
    if kind == "pipeline":
        return f'{tid}[("{lbl}")]'
    if kind in {"params", "publish", "notify"}:
        return f'{tid}(["{lbl}"])'
    if kind == "sensor":
        return f'{tid}[["{lbl}"]]'
    return f'{tid}["{lbl}"]'


def graph_to_mermaid(graph: dict[str, Any]) -> str:
    g = normalize_airflow_graph(graph)
    lines: list[str] = [f"flowchart {g['direction']}"]
    for n in g["nodes"]:
        lines.append(f"    {_mermaid_node_decl(n)}")

    if g["edges"]:
        lines.append("")
        grouped: dict[tuple[str, str], list[str]] = {}
        order_keys: list[tuple[str, str]] = []
        for e in g["edges"]:
            key = (e["from"], e.get("label") or "")
            if key not in grouped:
                grouped[key] = []
                order_keys.append(key)
            grouped[key].append(e["to"])

        for u, lbl in order_keys:
            targets = grouped[(u, lbl)]
            rhs = " & ".join(targets)
            if lbl:
                safe_lbl = lbl.replace("|", "/")
                lines.append(f"    {u} -->|{safe_lbl}| {rhs}")
            else:
                lines.append(f"    {u} --> {rhs}")

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Mermaid Parser (Mermaid flowchart -> Canonical Graph)
# ---------------------------------------------------------------------------

_NODE_TOKEN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("stadium", re.compile(r'^([A-Za-z_][A-Za-z0-9_.-]*)\s*\(\[\s*(?:"([^"]*)"|\'([^\']*)\'|([^\]]*))\s*\]\)$')),
    ("cylinder", re.compile(r'^([A-Za-z_][A-Za-z0-9_.-]*)\s*\[\(\s*(?:"([^"]*)"|\'([^\']*)\'|([^)]*))\s*\)\]$')),
    ("subroutine", re.compile(r'^([A-Za-z_][A-Za-z0-9_.-]*)\s*\[\[\s*(?:"([^"]*)"|\'([^\']*)\'|([^\]]*))\s*\]\]$')),
    ("circle", re.compile(r'^([A-Za-z_][A-Za-z0-9_.-]*)\s*\(\(\s*(?:"([^"]*)"|\'([^\']*)\'|([^)]*))\s*\)\)$')),
    ("diamond", re.compile(r'^([A-Za-z_][A-Za-z0-9_.-]*)\s*\{\s*(?:"([^"]*)"|\'([^\']*)\'|([^}]*))\s*\}$')),
    ("rect", re.compile(r'^([A-Za-z_][A-Za-z0-9_.-]*)\s*\[\s*(?:"([^"]*)"|\'([^\']*)\'|([^\]]*))\s*\]$')),
    ("round", re.compile(r'^([A-Za-z_][A-Za-z0-9_.-]*)\s*\(\s*(?:"([^"]*)"|\'([^\']*)\'|([^)]*))\s*\)$')),
    ("bare", re.compile(r"^([A-Za-z_][A-Za-z0-9_.-]*)$")),
]

_ARROW_RE = re.compile(
    r'(?:--+\s*(?:"([^"]+)"|([^->\n]+?))\s*--+>|(?:-->|==>|-.->|--o|--x)(?:\s*\|\s*([^|]+?)\s*\|)?)'
)


def _parse_single_node_token(tok: str) -> tuple[str, str | None, str] | None:
    s = tok.strip().rstrip(";")
    if not s:
        return None
    s = re.sub(r":::[A-Za-z0-9_-]+$", "", s).strip()
    for shape, pat in _NODE_TOKEN_PATTERNS:
        m = pat.match(s)
        if m:
            raw_id = m.group(1)
            if shape == "bare":
                return sanitize_task_id(raw_id), None, "rect"
            lbl = next((g for g in m.groups()[1:] if g is not None), raw_id).strip()
            return sanitize_task_id(raw_id), lbl, shape
    return None


def _split_node_group(group_str: str) -> list[str]:
    """Split 'a & b' or '[a, b]' while respecting brackets and quotes."""
    s = group_str.strip()
    if s.startswith("[") and s.endswith("]") and not re.match(r"^[A-Za-z_][A-Za-z0-9_.-]*\[", s):
        s = s[1:-1].strip()
        sep_chars = {",", "&"}
    else:
        sep_chars = {"&"}

    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    in_quote: str | None = None
    for ch in s:
        if in_quote:
            buf.append(ch)
            if ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
            buf.append(ch)
        elif ch in "([{":
            depth += 1
            buf.append(ch)
        elif ch in ")]}":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif depth == 0 and ch in sep_chars:
            part = "".join(buf).strip()
            if part:
                parts.append(part)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def parse_mermaid_to_graph(mermaid_text: str, existing_graph: dict[str, Any] | None = None) -> dict[str, Any]:
    """Parse Mermaid flowchart/graph text into a validated canonical Airflow DAG graph."""
    text = str(mermaid_text or "").strip()
    if not text:
        raise ValueError("Mermaid diagram text is empty.")

    lines_raw = text.splitlines()
    if lines_raw and lines_raw[0].strip().startswith("\x60\x60\x60"):
        lines_raw = lines_raw[1:]
    if lines_raw and lines_raw[-1].strip().startswith("\x60\x60\x60"):
        lines_raw = lines_raw[:-1]

    existing_by_id: dict[str, dict[str, Any]] = {}
    if isinstance(existing_graph, dict):
        for n in (existing_graph.get("nodes") or []):
            if isinstance(n, dict) and n.get("id"):
                existing_by_id[sanitize_task_id(str(n["id"]))] = n

    direction = "LR"
    nodes_map: dict[str, dict[str, Any]] = {}
    node_order: list[str] = []
    edges: list[dict[str, str]] = []
    warnings: list[str] = []

    def ensure_node(tid: str, label: str | None, shape: str) -> None:
        if tid not in nodes_map:
            prev = existing_by_id.get(tid)
            if prev:
                node_obj = {
                    "id": tid,
                    "label": label if label is not None else str(prev.get("label") or tid),
                    "kind": str(prev.get("kind") or "python"),
                    "config": copy.deepcopy(prev.get("config") or {}),
                }
            else:
                eff_label = label if label is not None else tid.replace("_", " ").title()
                kind, cfg = _infer_kind_and_config(tid, eff_label, shape=shape)
                node_obj = {"id": tid, "label": eff_label, "kind": kind, "config": cfg}
            nodes_map[tid] = node_obj
            node_order.append(tid)
        elif label is not None:
            nodes_map[tid]["label"] = label

    for raw_line in lines_raw:
        line = raw_line.strip()
        if not line or line.startswith("%%"):
            continue
        if "%%" in line:
            line = line.split("%%", 1)[0].strip()
        if not line:
            continue

        m_hdr = re.match(r"^(?:flowchart|graph)\s+(LR|TD|TB|RL)\b", line, flags=re.I)
        if m_hdr:
            direction = m_hdr.group(1).upper()
            if direction == "TB":
                direction = "TD"
            continue

        if re.match(r"^(?:classDef|class|style|linkStyle|subgraph|end|click|direction)\b", line, flags=re.I):
            continue

        matches = list(_ARROW_RE.finditer(line))
        if matches:
            segments: list[str] = []
            labels: list[str] = []
            pos = 0
            for m in matches:
                segments.append(line[pos:m.start()].strip())
                lbl = next((g for g in m.groups() if g is not None), "").strip()
                labels.append(lbl)
                pos = m.end()
            segments.append(line[pos:].strip())

            parsed_groups: list[list[str]] = []
            for seg in segments:
                ids: list[str] = []
                for tok in _split_node_group(seg):
                    parsed = _parse_single_node_token(tok)
                    if parsed:
                        tid, lbl, shape = parsed
                        ensure_node(tid, lbl, shape)
                        ids.append(tid)
                parsed_groups.append(ids)

            for i in range(len(labels)):
                srcs = parsed_groups[i]
                dsts = parsed_groups[i + 1]
                elbl = labels[i]
                for u in srcs:
                    for v in dsts:
                        if u != v:
                            edges.append({"from": u, "to": v, "label": elbl})
            continue

        parsed = _parse_single_node_token(line)
        if parsed:
            tid, lbl, shape = parsed
            ensure_node(tid, lbl, shape)
        else:
            warnings.append(f"Ignored unrecognized Mermaid line: {line[:80]}")

    if not node_order:
        raise ValueError("No valid Mermaid task nodes found. Example: flowchart LR; a[Extract] --> b[Build]")

    raw_graph = {
        "direction": direction,
        "nodes": [nodes_map[nid] for nid in node_order],
        "edges": edges,
    }
    graph = normalize_airflow_graph(raw_graph)
    return {
        "ok": True,
        "graph": graph,
        "mermaid": graph_to_mermaid(graph),
        "warnings": warnings,
        "stats": {
            "nodes": len(graph["nodes"]),
            "edges": len(graph["edges"]),
            "layers": (max(n["layer"] for n in graph["nodes"]) + 1) if graph["nodes"] else 0,
        },
    }
