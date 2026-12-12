"""Infer Data Flow pipelines and dataset bindings from slide charts, tables, KPIs, and numbers."""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

from .model import normalize_blueprint, slugify

_NUM_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])([+-]?\$?\d{1,3}(?:,\d{3})*(?:\.\d+)?%?|[+-]?\$?\d+(?:\.\d+)?%?)(?![A-Za-z0-9_])"
)
_WORD_RE = re.compile(r"[a-z0-9]+")
_STOP_WORDS = frozenset(
    {"the", "and", "for", "with", "from", "that", "this", "are", "was", "were", "have", "has", "in", "on", "of", "to", "a", "an", "by", "as", "at", "or", "is"}
)


def _clean_ident(raw: Any, fallback: str = "col") -> str:
    text = str(raw if raw is not None else "").strip()
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
    text = re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()
    if not text:
        return fallback
    if text[0].isdigit():
        return f"col_{text}"
    return text


def _unique_ident(base: str, used: set[str], fallback: str = "item") -> str:
    ident = _clean_ident(base, fallback)
    if ident not in used:
        used.add(ident)
        return ident
    suffix = 2
    while f"{ident}_{suffix}" in used:
        suffix += 1
    cand = f"{ident}_{suffix}"
    used.add(cand)
    return cand


def _parse_number(raw: Any) -> tuple[float | None, str | None]:
    """Parse formatted numeric text into ``(numeric_value, python_format_spec)``."""
    if isinstance(raw, bool) or raw is None:
        return None, None
    if isinstance(raw, (int, float)):
        val = float(raw)
        fmt = "{:,.0f}" if val.is_integer() else "{:,.2f}"
        return val, fmt
    text = str(raw).strip()
    if not text:
        return None, None
    m = re.fullmatch(r"([+-]?)(\$?)(\d{1,3}(?:,\d{3})*|\d+)(?:\.(\d+))?(%?)", text)
    if not m:
        return None, None
    sign, dollar, int_part, frac_part, pct = m.groups()
    num = float(int_part.replace(",", "") + (f".{frac_part}" if frac_part else ""))
    if sign == "-":
        num = -num
    decimals = len(frac_part or "")
    if pct:
        return num / 100.0, f"{{:.{decimals}%}}"
    if dollar:
        return num, f"${{:, .{decimals}f}}".replace(" ", "")
    return num, f"{{:,.{decimals}f}}"


def _coerce_cell(raw: Any) -> Any:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return raw
    val, _ = _parse_number(raw)
    if val is not None and not str(raw).strip().endswith("%"):
        return int(val) if float(val).is_integer() else val
    return raw


def _words(text: Any) -> set[str]:
    return {w for w in _WORD_RE.findall(str(text or "").lower()) if w not in _STOP_WORDS and len(w) > 1}


def _approx_equal(a: float, b: float) -> bool:
    tol = max(1e-6, abs(b) * 1e-4)
    return abs(a - b) <= tol


def _scan_data_sources(base_dir: Path | None) -> list[dict[str, Any]]:
    """Load lightweight column/row profiles for local ``data/`` files when available."""
    if base_dir is None:
        return []
    data_dir = Path(base_dir) / "data"
    if not data_dir.is_dir():
        return []
    sources: list[dict[str, Any]] = []
    try:
        import duckdb
        import pandas as pd
    except Exception:
        return []
    for path in sorted(data_dir.rglob("*")):
        if not path.is_file():
            continue
        ext = path.suffix.lower()
        rel = path.relative_to(Path(base_dir)).as_posix()
        try:
            if ext == ".csv":
                df = duckdb.execute(f"SELECT * FROM read_csv_auto('{path.as_posix()}') LIMIT 200").df()
                op = "csv"
            elif ext == ".parquet":
                df = duckdb.execute(f"SELECT * FROM read_parquet('{path.as_posix()}') LIMIT 200").df()
                op = "parquet"
            elif ext == ".json":
                df = duckdb.execute(f"SELECT * FROM read_json_auto('{path.as_posix()}') LIMIT 200").df()
                op = "json"
            elif ext in {".xlsx", ".xls"}:
                df = pd.read_excel(path, nrows=200)
                op = "excel"
            else:
                continue
            sources.append({
                "op": op,
                "path": rel,
                "columns": [str(c) for c in df.columns],
                "norm_columns": [_clean_ident(c) for c in df.columns],
                "rows": df.values.tolist(),
            })
        except Exception:
            continue
    return sources


def _match_data_source(columns: list[str], rows: list[list[Any]], data_sources: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return a matching ``data/`` file if its normalized columns and row count/sample match."""
    if not columns or not data_sources:
        return None
    want_cols = [_clean_ident(c) for c in columns]
    for src in data_sources:
        if src["norm_columns"] == want_cols and len(src["rows"]) >= len(rows):
            return src
    return None


def infer_dataflow(
    blueprint: dict[str, Any],
    *,
    base_dir: str | Path | None = None,
    overwrite: bool = False,
    link_metrics: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Infer Data Flow nodes/edges and bind slide charts, tables, KPIs, and numbers."""
    bp = normalize_blueprint(copy.deepcopy(blueprint))
    pipeline = bp.setdefault("pipeline", {"engine": "duckdb", "nodes": [], "edges": []})
    p_nodes: list[dict[str, Any]] = pipeline.setdefault("nodes", [])
    p_edges: list[dict[str, Any]] = pipeline.setdefault("edges", [])

    used_ids = {str(n.get("id") or "") for n in p_nodes if n.get("id")}
    used_names = {str(n.get("name") or "") for n in p_nodes if n.get("name")}
    used_edge_ids = {str(e.get("id") or "") for e in p_edges if e.get("id")}
    used_metric_ids = {str(m.get("id") or "") for m in (bp.get("metrics") or []) if isinstance(m, dict) and m.get("id")}

    max_y = max([int(n.get("y") or 0) for n in p_nodes], default=-80)
    next_y = max(60, max_y + 120) if p_nodes else 60

    def _alloc_id(prefix: str) -> str:
        idx = 1
        while f"{prefix}_{idx}" in used_ids:
            idx += 1
        nid = f"{prefix}_{idx}"
        used_ids.add(nid)
        return nid

    def _alloc_edge_id() -> str:
        idx = 1
        while f"e_inf_{idx}" in used_edge_ids:
            idx += 1
        eid = f"e_inf_{idx}"
        used_edge_ids.add(eid)
        return eid

    base_path = Path(base_dir).expanduser().resolve() if base_dir is not None else None
    data_sources = _scan_data_sources(base_path)

    # Index facts extracted from slide datasets for KPI & slide-number linking
    fact_entries: list[dict[str, Any]] = []
    inferred_nodes: list[str] = []
    inferred_edges: list[str] = []
    published_datasets: list[str] = []
    bound_charts: list[dict[str, Any]] = []
    bound_tables: list[dict[str, Any]] = []
    bound_kpis: list[dict[str, Any]] = []
    linked_text_numbers: list[dict[str, Any]] = []
    unmatched_numbers: list[dict[str, Any]] = []

    def _index_dataset_facts(
        ds_name: str,
        columns: list[str],
        rows: list[list[Any]],
        *,
        page_id: str,
        frame_id: str,
        context_text: str,
    ) -> None:
        if not columns or not rows:
            return
        ctx_words = _words(context_text) | _words(ds_name)
        for ci, col in enumerate(columns):
            col_words = _words(col)
            num_vals: list[float] = []
            for ri, row in enumerate(rows):
                cell = row[ci] if ci < len(row) else None
                val, _ = _parse_number(cell)
                if val is not None:
                    num_vals.append(val)
                    row_label = " ".join(str(r) for j, r in enumerate(row) if j != ci and isinstance(r, str))
                    fact_entries.append({
                        "dataset": ds_name,
                        "column": col,
                        "agg": "first" if len(rows) == 1 else "row",
                        "row_index": ri,
                        "value": val,
                        "page_id": page_id,
                        "frame_id": frame_id,
                        "words": ctx_words | col_words | _words(row_label),
                    })
            if num_vals:
                fact_entries.append({
                    "dataset": ds_name,
                    "column": col,
                    "agg": "sum",
                    "value": sum(num_vals),
                    "page_id": page_id,
                    "frame_id": frame_id,
                    "words": ctx_words | col_words | {"total", "sum"},
                })
                if len(num_vals) > 1:
                    fact_entries.append({
                        "dataset": ds_name,
                        "column": col,
                        "agg": "avg",
                        "value": sum(num_vals) / len(num_vals),
                        "page_id": page_id,
                        "frame_id": frame_id,
                        "words": ctx_words | col_words | {"avg", "average", "mean"},
                    })

    def _add_extract_and_publish(
        base_name: str,
        columns: list[str],
        rows: list[list[Any]],
        note: str,
    ) -> str:
        nonlocal next_y
        ext_id = _alloc_id("fn_ext")
        pub_id = _alloc_id("fn_pub")
        ds_name = _unique_ident(base_name, used_names, "dataset")
        ext_name = _unique_ident(f"{ds_name}_raw", used_names, "extract")
        matched = _match_data_source(columns, rows, data_sources)
        if matched is not None:
            cfg: dict[str, Any] = {"path": matched["path"]}
            if matched["op"] == "csv":
                cfg.update({"delimiter": ",", "header": True})
            elif matched["op"] == "excel":
                cfg.update({"sheet": ""})
            ext_node = {
                "id": ext_id,
                "kind": "extract",
                "op": matched["op"],
                "name": ext_name,
                "x": 60,
                "y": next_y,
                "note": note,
                "config": cfg,
            }
        else:
            ext_node = {
                "id": ext_id,
                "kind": "extract",
                "op": "inline",
                "name": ext_name,
                "x": 60,
                "y": next_y,
                "note": note,
                "config": {"columns": columns, "rows": rows},
            }
        pub_node = {
            "id": pub_id,
            "kind": "publish",
            "op": "dataset",
            "name": ds_name,
            "x": 380,
            "y": next_y,
            "note": f"Published from {note}",
            "config": {},
        }
        edge_id = _alloc_edge_id()
        p_nodes.extend([ext_node, pub_node])
        p_edges.append({"id": edge_id, "from": ext_id, "to": pub_id})
        next_y += 120
        inferred_nodes.extend([ext_id, pub_id])
        inferred_edges.append(edge_id)
        published_datasets.append(ds_name)
        return ds_name

    def _walk_frame_nodes(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for nd in nodes or []:
            if not isinstance(nd, dict):
                continue
            if nd.get("type") == "group":
                out.extend(_walk_frame_nodes(nd.get("children") or []))
            else:
                out.append(nd)
        return out

    def _find_best_fact(
        val: float,
        context_text: str,
        *,
        page_id: str,
        frame_id: str,
    ) -> dict[str, Any] | None:
        q_words = _words(context_text)
        candidates: list[tuple[float, dict[str, Any]]] = []
        for fact in fact_entries:
            if not _approx_equal(val, float(fact["value"])):
                continue
            # Prefer exact same frame, then same page, then label/column word overlap
            score = 0.0
            if fact["frame_id"] == frame_id:
                score += 4.0
            elif fact["page_id"] == page_id:
                score += 2.0
            if fact["agg"] in {"first", "sum", "avg"}:
                score += 1.5
            elif fact["agg"] == "row":
                # Only link single-cell row matches via metric/KPI if dataset has 1 row or explicit label overlap
                score += 0.5
            overlap = len(q_words & fact["words"])
            score += overlap * 2.0
            candidates.append((score, fact))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0], reverse=True)
        best = candidates[0][1]
        if best["agg"] == "row" and best.get("row_index", 0) > 0:
            return None
        return {
            "dataset": best["dataset"],
            "column": best["column"],
            "agg": "first" if best["agg"] == "row" else best["agg"],
        }

    # Pass 1: infer datasets from charts & tables per frame
    for page in bp.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_id = str(page.get("id") or "")
        for frame in page.get("nodes") or []:
            if not isinstance(frame, dict) or frame.get("type") != "frame":
                continue
            frame_id = str(frame.get("id") or "")
            frame_slug = slugify(frame.get("name") or frame_id or "slide")
            children = _walk_frame_nodes(frame.get("children") or [])

            # Charts
            for node in children:
                if node.get("type") != "chart":
                    continue
                if node.get("bind") and not overwrite:
                    continue
                data = node.get("data") if isinstance(node.get("data"), dict) else {}
                categories = [str(c) for c in (data.get("categories") or [])]
                series_list = [s for s in (data.get("series") or []) if isinstance(s, dict)]
                if not categories or not series_list:
                    continue
                col_used: set[str] = set()
                cat_col = _unique_ident("category", col_used, "category")
                val_cols: list[str] = []
                for idx, ser in enumerate(series_list):
                    val_cols.append(_unique_ident(str(ser.get("name") or f"series_{idx + 1}"), col_used, "value"))
                columns = [cat_col] + val_cols
                rows: list[list[Any]] = []
                for ri, cat in enumerate(categories):
                    row: list[Any] = [cat]
                    for ser in series_list:
                        vals = ser.get("values") or []
                        v = vals[ri] if ri < len(vals) else 0
                        row.append(_coerce_cell(v))
                    rows.append(row)
                base_name = f"{frame_slug}_{node.get('name') or node.get('text') or 'chart'}"
                ds_name = _add_extract_and_publish(base_name, columns, rows, f"Chart {node.get('name') or node.get('id')!r}")
                node["bind"] = {
                    "dataset": ds_name,
                    "categoryColumn": cat_col,
                    "valueColumns": val_cols,
                }
                bound_charts.append({"node_id": node.get("id"), "name": node.get("name"), "dataset": ds_name})
                _index_dataset_facts(
                    ds_name,
                    columns,
                    rows,
                    page_id=page_id,
                    frame_id=frame_id,
                    context_text=f"{frame.get('name', '')} {node.get('name', '')} {node.get('text', '')}",
                )

            # Tables
            for node in children:
                if node.get("type") != "table":
                    continue
                if node.get("bind") and not overwrite:
                    continue
                raw_cols = [str(c) for c in (node.get("columns") or [])]
                raw_rows = node.get("rows") or []
                if not raw_cols:
                    continue
                col_used: set[str] = set()
                cols = [_unique_ident(c, col_used, "col") for c in raw_cols]
                rows = []
                for raw_r in raw_rows:
                    if not isinstance(raw_r, list):
                        continue
                    rows.append([_coerce_cell(raw_r[i]) if i < len(raw_r) else "" for i in range(len(cols))])
                base_name = f"{frame_slug}_{node.get('name') or node.get('text') or 'table'}"
                ds_name = _add_extract_and_publish(base_name, cols, rows, f"Table {node.get('name') or node.get('id')!r}")
                node["bind"] = {
                    "dataset": ds_name,
                    "columns": cols,
                    "limit": max(25, len(rows)),
                }
                bound_tables.append({"node_id": node.get("id"), "name": node.get("name"), "dataset": ds_name})
                _index_dataset_facts(
                    ds_name,
                    cols,
                    rows,
                    page_id=page_id,
                    frame_id=frame_id,
                    context_text=f"{frame.get('name', '')} {node.get('name', '')} {node.get('text', '')}",
                )

    # Pass 2: link KPIs (preferring matching slide chart/table datasets; else group standalone frame KPIs)
    for page in bp.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_id = str(page.get("id") or "")
        for frame in page.get("nodes") or []:
            if not isinstance(frame, dict) or frame.get("type") != "frame":
                continue
            frame_id = str(frame.get("id") or "")
            frame_slug = slugify(frame.get("name") or frame_id or "slide")
            children = _walk_frame_nodes(frame.get("children") or [])
            standalone_kpis: list[tuple[dict[str, Any], float, str]] = []
            for node in children:
                if node.get("type") != "kpi":
                    continue
                if node.get("bind") and not overwrite:
                    continue
                val, fmt = _parse_number(node.get("text"))
                if val is None:
                    continue
                ctx = f"{node.get('sub', '')} {node.get('name', '')} {frame.get('name', '')}"
                match = _find_best_fact(val, ctx, page_id=page_id, frame_id=frame_id)
                if match is not None:
                    node["bind"] = {
                        "dataset": match["dataset"],
                        "column": match["column"],
                        "agg": match["agg"],
                        "format": fmt or "{:,.0f}",
                    }
                    bound_kpis.append({
                        "node_id": node.get("id"),
                        "name": node.get("name"),
                        "dataset": match["dataset"],
                        "column": match["column"],
                        "agg": match["agg"],
                    })
                else:
                    standalone_kpis.append((node, val, fmt or "{:,.0f}"))
            if standalone_kpis:
                col_used: set[str] = set()
                kpi_cols: list[str] = []
                kpi_vals: list[Any] = []
                for node, val, _fmt in standalone_kpis:
                    col = _unique_ident(node.get("sub") or node.get("name") or node.get("id"), col_used, "kpi")
                    kpi_cols.append(col)
                    kpi_vals.append(int(val) if float(val).is_integer() and not str(node.get("text") or "").strip().endswith("%") else val)
                ds_name = _add_extract_and_publish(f"{frame_slug}_kpis", kpi_cols, [kpi_vals], f"KPIs on {frame.get('name') or frame_id!r}")
                for (node, _val, fmt), col in zip(standalone_kpis, kpi_cols):
                    node["bind"] = {
                        "dataset": ds_name,
                        "column": col,
                        "agg": "first",
                        "format": fmt,
                    }
                    bound_kpis.append({
                        "node_id": node.get("id"),
                        "name": node.get("name"),
                        "dataset": ds_name,
                        "column": col,
                        "agg": "first",
                    })
                _index_dataset_facts(
                    ds_name,
                    kpi_cols,
                    [kpi_vals],
                    page_id=page_id,
                    frame_id=frame_id,
                    context_text=f"{frame.get('name', '')} kpis",
                )

    # Pass 3: link formatted numbers found inside slide text/cards to certified metrics
    metrics: list[dict[str, Any]] = bp.setdefault("metrics", [])
    for page in bp.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_id = str(page.get("id") or "")
        for frame in page.get("nodes") or []:
            if not isinstance(frame, dict) or frame.get("type") != "frame":
                continue
            frame_id = str(frame.get("id") or "")
            for node in _walk_frame_nodes(frame.get("children") or []):
                if node.get("type") not in {"text", "rect", "ellipse"}:
                    continue
                txt = str(node.get("text") or "")
                if not txt.strip():
                    continue
                for tok in _NUM_TOKEN_RE.findall(txt):
                    # Skip plain 4-digit years (1900-2099) or tiny bullet numbers without currency/%/decimals
                    if re.fullmatch(r"\d{4}", tok) and 1900 <= int(tok) <= 2099:
                        continue
                    if re.fullmatch(r"\d{1,2}", tok):
                        continue
                    val, fmt = _parse_number(tok)
                    if val is None:
                        continue
                    ctx = f"{node.get('name', '')} {txt} {frame.get('name', '')}"
                    match = _find_best_fact(val, ctx, page_id=page_id, frame_id=frame_id)
                    if match is not None:
                        metric_id = _unique_ident(
                            f"{match['dataset']}_{match['column']}_{match['agg']}",
                            used_metric_ids,
                            "metric",
                        )
                        if link_metrics:
                            metrics.append({
                                "id": metric_id,
                                "label": f"{node.get('name') or 'Slide number'} ({tok})",
                                "dataset": match["dataset"],
                                "column": match["column"],
                                "agg": match["agg"],
                                "format": fmt or "{:,.0f}",
                                "source": f"{frame.get('name') or frame_id} / {node.get('id')}",
                            })
                        linked_text_numbers.append({
                            "node_id": node.get("id"),
                            "frame": frame.get("name"),
                            "token": tok,
                            "metric_id": metric_id,
                            "dataset": match["dataset"],
                            "column": match["column"],
                            "agg": match["agg"],
                        })
                    else:
                        unmatched_numbers.append({
                            "node_id": node.get("id"),
                            "frame": frame.get("name"),
                            "token": tok,
                        })

    bp = normalize_blueprint(bp)
    report = {
        "ok": True,
        "inferredNodes": inferred_nodes,
        "inferredEdges": inferred_edges,
        "publishedDatasets": published_datasets,
        "boundCharts": bound_charts,
        "boundTables": bound_tables,
        "boundKpis": bound_kpis,
        "linkedTextNumbers": linked_text_numbers,
        "unmatchedNumbers": unmatched_numbers,
    }
    return bp, report
