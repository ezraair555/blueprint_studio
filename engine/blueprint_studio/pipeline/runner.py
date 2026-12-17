"""In-process execution and preview formatting for generated pipelines."""

from __future__ import annotations

import copy
import datetime as _dt
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import safety as _safety
from .codegen import _safe_ident, build_group_by_sql, generate_pipeline_code, topological_sort


@dataclass
class PipelineResult:
    """Result returned by ``run_pipeline``."""

    datasets: dict[str, Any] = field(default_factory=dict)
    code: str = ""
    log: list[str] = field(default_factory=list)


def _json_scalar(val: Any) -> Any:
    """Convert pandas/numpy/datetime scalars to clean JSON-compatible values."""
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, str)):
        return val
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return None
        return val
    if isinstance(val, (_dt.datetime, _dt.date)):
        return val.isoformat()
    # numpy/pandas scalar handling without hard dependency at import time
    item = getattr(val, "item", None)
    if callable(item):
        try:
            return _json_scalar(item())
        except Exception:
            pass
    # pandas NA / NaT
    try:
        import pandas as pd

        if pd.isna(val):
            return None
    except Exception:
        pass
    return str(val)


def preview_datasets(
    datasets: dict[str, Any],
    preview_rows: int = 50,
) -> dict[str, dict[str, Any]]:
    """Convert ``dict[str, DataFrame]`` into API preview payloads (SCHEMA §4)."""
    limit = max(0, int(preview_rows))
    out: dict[str, dict[str, Any]] = {}
    for name, df in (datasets or {}).items():
        cols = [str(c) for c in list(df.columns)]
        row_count = int(len(df))
        head_df = df.head(limit)
        rows = [[_json_scalar(v) for v in row] for row in head_df.itertuples(index=False, name=None)]
        out[str(name)] = {
            "columns": cols,
            "rows": rows,
            "rowCount": row_count,
        }
    return out


MAX_PROFILE_SAMPLE_ROWS = 5
MAX_PROFILE_SCAN_ROWS = 100_000
MAX_PROFILE_COLUMNS = 200


def profile_datasets(
    datasets: dict[str, Any],
    *,
    max_sample_rows: int = MAX_PROFILE_SAMPLE_ROWS,
    max_scan_rows: int = MAX_PROFILE_SCAN_ROWS,
    max_columns: int = MAX_PROFILE_COLUMNS,
) -> dict[str, dict[str, Any]]:
    """Profile published datasets with per-column stats and capped sample rows."""
    sample_limit = max(0, min(MAX_PROFILE_SAMPLE_ROWS, int(max_sample_rows)))
    scan_limit = max(1, min(MAX_PROFILE_SCAN_ROWS, int(max_scan_rows)))
    col_limit = max(1, min(MAX_PROFILE_COLUMNS, int(max_columns)))

    out: dict[str, dict[str, Any]] = {}
    for name, df in (datasets or {}).items():
        row_count = len(df)
        all_cols = list(df.columns)
        col_count = len(all_cols)
        cols_to_profile = all_cols[:col_limit]
        scan_df = df.head(scan_limit) if row_count > scan_limit else df
        truncated_rows = row_count > scan_limit
        truncated_cols = col_count > col_limit

        col_profiles: list[dict[str, Any]] = []
        for col in cols_to_profile:
            series = scan_df[col]
            null_count = int(series.isna().sum())
            try:
                distinct_count = int(series.nunique(dropna=True))
            except TypeError:
                distinct_count = int(series.dropna().astype(str).nunique())
            col_profiles.append(
                {
                    "name": str(col),
                    "dtype": str(series.dtype),
                    "nullCount": null_count,
                    "distinctCount": distinct_count,
                }
            )

        sample_df = df[cols_to_profile].head(sample_limit) if cols_to_profile else df.head(0)
        col_names = [str(c) for c in cols_to_profile]
        sample_rows = [
            {col_names[idx]: _json_scalar(val) for idx, val in enumerate(row)}
            for row in sample_df.itertuples(index=False, name=None)
        ]

        out[str(name)] = {
            "rowCount": row_count,
            "columnCount": col_count,
            "columns": col_profiles,
            "sampleRows": sample_rows,
            "truncated": truncated_rows or truncated_cols,
            "profiledRows": len(scan_df),
        }
    return out


def run_pipeline(
    blueprint: dict[str, Any],
    params: dict[str, Any] | None = None,
    base_dir: str | Path | None = None,
) -> PipelineResult:
    """Generate and execute ``pipeline.py`` in-process, returning datasets & logs."""
    code = generate_pipeline_code(blueprint)
    pipe_nodes = (blueprint.get("pipeline") or {}).get("nodes") or []
    log: list[str] = []
    root = Path(base_dir) if base_dir is not None else Path.cwd()
    ext_datasets: dict[str, Any] = {}
    if blueprint.get("external_sources") or blueprint.get("externalSources"):
        from ..external_sources import run_all_external_sources
        ext_res = run_all_external_sources(blueprint, base_dir=root, params=params or {}, log=log)
        ext_datasets.update(ext_res["datasets"])
    if not pipe_nodes:
        if not ext_datasets:
            log.append("Pipeline is empty; skipped execution.")
        return PipelineResult(datasets=ext_datasets, code=code, log=log)

    namespace: dict[str, Any] = {"__name__": "blueprint_pipeline"}
    exec(compile(code, "<pipeline.py>", "exec"), namespace)
    run_fn = namespace["run"]
    datasets = run_fn(params=params or {}, base_dir=base_dir, log=log)
    merged = {**ext_datasets, **datasets}
    return PipelineResult(datasets=merged, code=code, log=log)


def preview_node(
    blueprint: dict[str, Any],
    node_id: str,
    params: dict[str, Any] | None = None,
    base_dir: str | Path | None = None,
    preview_rows: int = 50,
) -> dict[str, Any]:
    """Execute only the target node and its upstream dependencies for a preview.

    A temporary ``publish.dataset`` node is appended so the generated pipeline
    returns the target relation, even when the target itself is an extract or
    transform node. Load/write nodes are rejected because previewing them would
    produce side effects.
    """
    pipe = (blueprint or {}).get("pipeline") or {}
    raw_nodes = list(pipe.get("nodes") or [])
    raw_edges = list(pipe.get("edges") or [])
    target = next((n for n in raw_nodes if str(n.get("id")) == str(node_id)), None)
    if target is None:
        raise ValueError(f"Unknown pipeline node: {node_id!r}")
    if str(target.get("kind") or "") == "load":
        raise ValueError("Load/write nodes cannot be previewed without producing side effects.")

    node_ids = {str(n.get("id")) for n in raw_nodes}
    target_id = str(target.get("id"))
    keep: set[str] = set()
    stack = [target_id]
    while stack:
        current = stack.pop()
        if current in keep or current not in node_ids:
            continue
        keep.add(current)
        stack.extend(
            str(edge.get("from"))
            for edge in raw_edges
            if str(edge.get("to")) == current and edge.get("from") is not None
        )

    nodes = [copy.deepcopy(n) for n in raw_nodes if str(n.get("id")) in keep]
    edges = [
        copy.deepcopy(e)
        for e in raw_edges
        if str(e.get("from")) in keep and str(e.get("to")) in keep
    ]
    if any(str(n.get("kind") or "") == "load" for n in nodes):
        raise ValueError("Preview would execute a load/write node; remove it from the selected path first.")
    names = {str(n.get("name") or "") for n in nodes}
    synthetic_name = "__preview_result__"
    suffix = 2
    while synthetic_name in names:
        synthetic_name = f"__preview_result_{suffix}__"
        suffix += 1
    synthetic_id = "__preview_node__"
    suffix = 2
    while synthetic_id in node_ids:
        synthetic_id = f"__preview_node_{suffix}__"
        suffix += 1
    nodes.append(
        {
            "id": synthetic_id,
            "kind": "publish",
            "op": "dataset",
            "name": synthetic_name,
            "x": 0,
            "y": 0,
            "config": {},
        }
    )
    edges.append({"id": "__preview_edge__", "from": target_id, "to": synthetic_id})

    preview_blueprint = copy.deepcopy(blueprint)
    preview_blueprint["pipeline"] = {
        **pipe,
        "nodes": nodes,
        "edges": edges,
    }
    result = run_pipeline(
        preview_blueprint,
        params=params,
        base_dir=base_dir,
    )
    if synthetic_name not in result.datasets:
        raise RuntimeError(f"Preview did not produce a relation for {target.get('name')!r}")
    preview = preview_datasets(
        {synthetic_name: result.datasets[synthetic_name]},
        preview_rows=preview_rows,
    )[synthetic_name]
    return {
        "node": {
            "id": target_id,
            "name": str(target.get("name") or target_id),
            "kind": str(target.get("kind") or ""),
            "op": str(target.get("op") or ""),
        },
        "preview": preview,
        "log": result.log,
    }


_DRYRUN_PARAM_RE = re.compile(r"\$\{([a-zA-Z0-9_.-]+)\}")


def _sub_param(value: Any, params: dict[str, Any]) -> str:
    if value is None:
        return ""
    s = str(value)

    def _repl(m: re.Match[str]) -> str:
        key = m.group(1)
        return str(params[key]) if key in params and params[key] is not None else m.group(0)

    return _DRYRUN_PARAM_RE.sub(_repl, s)


def _sql_str(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _sql_ident(value: str) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def _clean_col_name(name: Any) -> str:
    raw = str(name if name is not None else "").strip()
    raw = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", raw)
    raw = re.sub(r"[^a-zA-Z0-9]+", "_", raw).strip("_").lower()
    if not raw:
        return "col"
    if raw[0].isdigit():
        return "col_" + raw
    return raw


def _apply_clean_names(df: Any) -> Any:
    seen: dict[str, int] = {}
    cleaned: list[str] = []
    for col in df.columns:
        base = _clean_col_name(col)
        count = seen.get(base, 0) + 1
        seen[base] = count
        cleaned.append(base if count == 1 else f"{base}_{count}")
    out = df.copy()
    out.columns = cleaned
    return out


def _contain_path(raw: str, base_dir: Path) -> Path:
    raw_str = "" if raw is None else str(raw).strip()
    if not raw_str or "\x00" in raw_str:
        raise ValueError(f"Invalid path: {raw!r}")
    base_str = os.path.abspath(str(base_dir))
    cand_str = os.path.abspath(raw_str if os.path.isabs(raw_str) else os.path.join(base_str, raw_str))
    try:
        inside = os.path.commonpath([base_str, cand_str]) == base_str
    except ValueError:
        inside = False
    if not inside:
        raise ValueError(f"Path {raw!r} escapes base directory {base_str!r}")
    return Path(cand_str)


def _candidate_columns(in_names: list[str], columns_by_rel: dict[str, list[str]]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for rel in in_names:
        for col in columns_by_rel.get(rel, []):
            if col not in seen:
                seen.add(col)
                out.append(col)
    return out


def _build_node_sql(
    kind: str,
    op: str,
    rel_name: str,
    cfg: dict[str, Any],
    in_names: list[str],
    params: dict[str, Any],
    base_dir: Path,
) -> str | None:
    """Return a SQL query for SQL-backed nodes, or None for DataFrame-backed nodes."""
    if kind == "extract" and op == "csv":
        path = _contain_path(_sub_param(cfg.get("path", ""), params), base_dir)
        delim = _sub_param(cfg.get("delimiter", ","), params)
        header = bool(cfg.get("header", True))
        return (
            f"SELECT * FROM read_csv_auto({_sql_str(str(path))}, "
            f"delim={_sql_str(delim)}, header={'true' if header else 'false'})"
        )
    if kind == "extract" and op == "parquet":
        path = _contain_path(_sub_param(cfg.get("path", ""), params), base_dir)
        return f"SELECT * FROM read_parquet({_sql_str(str(path))})"
    if kind == "extract" and op == "json":
        path = _contain_path(_sub_param(cfg.get("path", ""), params), base_dir)
        return f"SELECT * FROM read_json_auto({_sql_str(str(path))})"
    if kind == "transform" and op == "sql":
        raw_sql = _sub_param(str(cfg.get("sql") or "SELECT 1"), params)
        if in_names:
            raw_sql = raw_sql.replace("{{input}}", in_names[0])
        return raw_sql
    if kind == "transform" and op == "filter":
        if not in_names:
            raise ValueError(f"Filter node {rel_name!r} requires an upstream input")
        where_clause = _sub_param(str(cfg.get("where") or "TRUE"), params)
        return f"SELECT * FROM {in_names[0]} WHERE {where_clause}"
    if kind == "transform" and op == "select":
        if not in_names:
            raise ValueError(f"Select node {rel_name!r} requires an upstream input")
        cols = _sub_param(str(cfg.get("columns") or "*"), params)
        return f"SELECT {cols} FROM {in_names[0]}"
    if kind == "transform" and op == "join":
        if len(in_names) < 2:
            raise ValueError(f"Join node {rel_name!r} requires at least two upstream inputs")
        how = str(cfg.get("how") or "inner").upper()
        if how not in ("INNER", "LEFT", "RIGHT", "FULL", "ANTI"):
            how = "INNER"
        on_clause = _sub_param(str(cfg.get("on") or "TRUE"), params)
        return f"SELECT * FROM {in_names[0]} AS l {how} JOIN {in_names[1]} AS r ON {on_clause}"
    if kind == "transform" and op == "aggregate":
        if not in_names:
            raise ValueError(f"Aggregate node {rel_name!r} requires an upstream input")
        group_by = _sub_param(str(cfg.get("groupBy") or ""), params).strip()
        measures = _sub_param(str(cfg.get("measures") or "COUNT(*) AS row_count"), params).strip()
        if group_by:
            return f"SELECT {group_by}, {measures} FROM {in_names[0]} GROUP BY {group_by} ORDER BY {group_by}"
        return f"SELECT {measures} FROM {in_names[0]}"
    if kind == "transform" and op == "group_by":
        if not in_names:
            raise ValueError(f"Group By node {rel_name!r} requires an upstream input")
        return build_group_by_sql(cfg, in_names[0], lambda s: _sub_param(s, params))
    if kind == "transform" and op == "dedupe":
        if not in_names:
            raise ValueError(f"Dedupe node {rel_name!r} requires an upstream input")
        keys = _sub_param(str(cfg.get("keys") or ""), params).strip()
        if keys:
            return f"SELECT DISTINCT ON ({keys}) * FROM {in_names[0]}"
        return f"SELECT DISTINCT * FROM {in_names[0]}"
    if (kind == "quality" and op == "validate") or (kind == "publish" and op == "dataset") or kind == "load":
        if not in_names:
            raise ValueError(f"{kind}.{op} node {rel_name!r} requires an upstream input")
        return f"SELECT * FROM {in_names[0]}"
    return None


def dryrun_pipeline(
    blueprint: dict[str, Any],
    params: dict[str, Any] | None = None,
    base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Validate pipeline SQL and schemas in dependency order without scanning data.

    Wraps each SQL node as ``SELECT * FROM (<sql>) LIMIT 0`` in an in-memory DuckDB
    connection, stopping at the first binder/SQL error and reporting candidate
    upstream columns.
    """
    import duckdb
    import pandas as pd

    pipe = (blueprint or {}).get("pipeline") or {}
    pipe_nodes = pipe.get("nodes") or []
    pipe_edges = pipe.get("edges") or []
    if not pipe_nodes:
        return {
            "ok": True,
            "action": "dryrun",
            "nodes": [],
            "datasets": {},
            "nodeCount": 0,
        }

    eff_params: dict[str, Any] = {}
    for p in blueprint.get("params") or []:
        if isinstance(p, dict) and p.get("name"):
            eff_params[str(p["name"])] = p.get("default", "")
    if params:
        eff_params.update(params)

    root = Path(base_dir).expanduser().resolve() if base_dir is not None else Path.cwd()
    ordered_nodes, inputs_by_id = topological_sort(pipe_nodes, pipe_edges)

    checked_nodes: list[dict[str, Any]] = []
    columns_by_rel: dict[str, list[str]] = {}
    published_datasets: dict[str, list[str]] = {}

    con = duckdb.connect(database=":memory:")
    _safety.harden_duckdb_connection(con, root, allow_symlinks=(base_dir is not None))
    try:
        for idx, node in enumerate(ordered_nodes):
            nid = str(node.get("id") or f"n{idx}")
            kind = str(node.get("kind") or "transform")
            op = str(node.get("op") or "sql")
            rel_name = _safe_ident(str(node.get("name") or nid), "rel")
            cfg = node.get("config") if isinstance(node.get("config"), dict) else {}
            upstream = inputs_by_id.get(nid, [])
            in_names = [_safe_ident(str(u.get("name") or u.get("id")), "rel") for u in upstream]
            candidates = _candidate_columns(in_names, columns_by_rel)

            try:
                sql = _build_node_sql(kind, op, rel_name, cfg, in_names, eff_params, root)
                ident = _sql_ident(rel_name)
                if sql is not None:
                    clean_sql = sql.strip().rstrip(";").strip()
                    if kind == "extract" and bool(cfg.get("clean_names")):
                        df = con.execute(f"SELECT * FROM ({clean_sql}) LIMIT 0").df()
                        df = _apply_clean_names(df)
                        con.register("__dryrun_tmp", df)
                        con.execute(f"CREATE OR REPLACE TEMP TABLE {ident} AS SELECT * FROM __dryrun_tmp LIMIT 0")
                        con.unregister("__dryrun_tmp")
                    else:
                        con.execute(f"CREATE OR REPLACE TEMP TABLE {ident} AS SELECT * FROM ({clean_sql}) LIMIT 0")
                elif kind == "extract" and op == "inline":
                    cols = [str(c) for c in (cfg.get("columns") or [])]
                    rows = cfg.get("rows") or []
                    if rows:
                        sample = [[_sub_param(c, eff_params) if isinstance(c, str) else c for c in rows[0]]]
                        df = pd.DataFrame(sample, columns=cols).iloc[0:0]
                    else:
                        df = pd.DataFrame({c: pd.Series(dtype="object") for c in cols})
                    if bool(cfg.get("clean_names")):
                        df = _apply_clean_names(df)
                    con.register("__dryrun_tmp", df)
                    con.execute(f"CREATE OR REPLACE TEMP TABLE {ident} AS SELECT * FROM __dryrun_tmp LIMIT 0")
                    con.unregister("__dryrun_tmp")
                elif kind == "extract" and op == "excel":
                    path = _contain_path(_sub_param(cfg.get("path", ""), eff_params), root)
                    sheet = cfg.get("sheet", 0)
                    sheet_arg = _sub_param(sheet, eff_params) if isinstance(sheet, str) and sheet else (
                        sheet if sheet not in (None, "") else 0
                    )
                    df = pd.read_excel(path, sheet_name=sheet_arg, nrows=0)
                    if bool(cfg.get("clean_names")):
                        df = _apply_clean_names(df)
                    con.register("__dryrun_tmp", df)
                    con.execute(f"CREATE OR REPLACE TEMP TABLE {ident} AS SELECT * FROM __dryrun_tmp LIMIT 0")
                    con.unregister("__dryrun_tmp")
                elif kind == "extract" and op == "duckdb":
                    db_path = _contain_path(_sub_param(cfg.get("database", "data/warehouse.duckdb"), eff_params), root)
                    if not db_path.is_file():
                        raise FileNotFoundError(f"DuckDB database not found: {db_path}")
                    query = str(cfg.get("query") or "").strip()
                    table = str(cfg.get("table") or "").strip()
                    if query:
                        q = _sub_param(query, eff_params).strip().rstrip(";").strip()
                    elif table:
                        q = "SELECT * FROM " + _sql_ident(_sub_param(table, eff_params))
                    else:
                        raise ValueError(f"DuckDB extract node {rel_name!r} requires 'query' or 'table'")
                    source_con = duckdb.connect(
                        str(db_path), read_only=True, config=_safety.harden_file_connection_kwargs()
                    )
                    try:
                        df = source_con.execute(f"SELECT * FROM ({q}) LIMIT 0").df()
                    finally:
                        source_con.close()
                    if bool(cfg.get("clean_names")):
                        df = _apply_clean_names(df)
                    con.register("__dryrun_tmp", df)
                    con.execute(f"CREATE OR REPLACE TEMP TABLE {ident} AS SELECT * FROM __dryrun_tmp LIMIT 0")
                    con.unregister("__dryrun_tmp")
                elif kind == "transform" and op == "python":
                    if not in_names:
                        raise ValueError(f"Python transform node {rel_name!r} requires an upstream input")
                    df = con.execute(f"SELECT * FROM {in_names[0]} LIMIT 0").df()
                    user_code = str(cfg.get("code") or "def transform(df, params):\n    return df\n")
                    if not _safety.allow_user_code():
                        tree = _safety.validate_user_code(user_code, rel_name)
                        _safety.preimport_allowed_modules(tree)
                        code_obj = compile(user_code, f"<dryrun:{rel_name}>", "exec")
                        ns = {
                            "pd": pd,
                            "re": re,
                            "math": math,
                            "__builtins__": _safety.build_restricted_builtins(),
                        }
                        def _run_dryrun_transform():
                            exec(code_obj, ns)
                            if "transform" not in ns or not callable(ns["transform"]):
                                raise ValueError(
                                    f"Python transform node {rel_name!r} must define def transform(df, params): ..."
                                )
                            return ns["transform"](df.copy(), eff_params)
                        out_df = _safety.run_with_timeout(_run_dryrun_transform, (), {}, sandbox=True)
                    else:
                        ns = {"pd": pd, "re": re, "math": math}
                        exec(compile(user_code, "<python-transform>", "exec"), ns)
                        if "transform" not in ns or not callable(ns["transform"]):
                            raise ValueError(
                                f"Python transform node {rel_name!r} must define def transform(df, params): ..."
                            )
                        out_df = ns["transform"](df.copy(), eff_params)
                    if not isinstance(out_df, pd.DataFrame):
                        raise TypeError(f"Python transform node {rel_name!r} must return a pandas.DataFrame")
                    con.register("__dryrun_tmp", out_df.iloc[0:0])
                    con.execute(f"CREATE OR REPLACE TEMP TABLE {ident} AS SELECT * FROM __dryrun_tmp LIMIT 0")
                    con.unregister("__dryrun_tmp")
                else:
                    raise ValueError(f"Unsupported pipeline operation for dryrun: kind={kind!r}, op={op!r} on node {rel_name!r}")

                desc = con.execute(f"DESCRIBE {ident}").fetchall()
                cols = [str(row[0]) for row in desc]
                columns_by_rel[rel_name] = cols
                checked_nodes.append(
                    {
                        "id": nid,
                        "name": rel_name,
                        "kind": kind,
                        "op": op,
                        "columns": cols,
                    }
                )
                if kind == "publish" and op == "dataset":
                    published_datasets[rel_name] = cols
            except Exception as exc:
                return {
                    "ok": False,
                    "action": "dryrun",
                    "nodeId": nid,
                    "nodeName": rel_name,
                    "error": str(exc),
                    "errorType": exc.__class__.__name__,
                    "candidateColumns": candidates,
                    "nodes": checked_nodes,
                }
    finally:
        con.close()

    return {
        "ok": True,
        "action": "dryrun",
        "nodes": checked_nodes,
        "datasets": published_datasets,
        "nodeCount": len(checked_nodes),
    }
