"""Standalone DuckDB + pandas ELT code generator for Blueprint Studio pipelines.

Implements every operation defined in ``docs/SCHEMA.md`` §3 and emits a clean,
readable, standalone ``pipeline.py`` script with CLI ``argparse`` parameter
support, one function per node in topological order, and
``run(params) -> dict[str, pandas.DataFrame]``.
"""

from __future__ import annotations

import json
import re
from collections import deque
from typing import Any

from . import safety as _safety


class PipelineCycleError(ValueError):
    """Raised when the pipeline graph contains a cycle."""


def _safe_ident(name: str, fallback: str = "node") -> str:
    s = re.sub(r"[^a-zA-Z0-9_]+", "_", (name or "").strip())
    if not s or s[0].isdigit():
        s = f"{fallback}_{s}" if s else fallback
    return s.lower()


_GROUP_BY_ALLOWED_FNS = frozenset(
    {"count", "count_distinct", "sum", "avg", "mean", "min", "max", "median", "first", "last"}
)


def build_group_by_sql(cfg: dict[str, Any], in_name: str, sub_fn: Any) -> str:
    group_by = sub_fn(str(cfg.get("groupBy") or "")).strip()
    raw_summaries = cfg.get("summaries") or []
    agg_exprs: list[str] = []
    for idx, item in enumerate(raw_summaries):
        if not isinstance(item, dict):
            continue
        fn = str(item.get("fn") or "count").strip().lower()
        if fn not in _GROUP_BY_ALLOWED_FNS:
            raise ValueError(f"Unsupported group_by summary function {fn!r}")
        col = sub_fn(str(item.get("column") or "")).strip()
        alias = sub_fn(str(item.get("alias") or "")).strip()
        if not alias:
            base = "n" if (fn == "count" and not col) else f"{fn}_{col or idx + 1}"
            alias = re.sub(r"[^A-Za-z0-9_]+", "_", base).strip("_") or f"col_{idx + 1}"
        if fn == "count":
            expr = "COUNT(*)" if (not col or col in ("*", "(all rows)")) else f"COUNT({col})"
        elif fn == "count_distinct":
            if not col or col == "(all rows)":
                raise ValueError("count_distinct summary requires a column name")
            expr = f"COUNT(DISTINCT {col})"
        else:
            if not col or col in ("*", "(all rows)"):
                raise ValueError(f"{fn} summary requires a column name")
            sql_fn = "AVG" if fn == "mean" else fn.upper()
            expr = f"{sql_fn}({col})"
        ident = '"' + alias.replace('"', '""') + '"'
        agg_exprs.append(f"{expr} AS {ident}")
    if not agg_exprs:
        agg_exprs = ["COUNT(*) AS n"]
    select_cols = ([group_by] if group_by else []) + agg_exprs
    sql = f"SELECT {', '.join(select_cols)} FROM {in_name}"
    if group_by:
        sql += f" GROUP BY {group_by}"
    sort_desc = sub_fn(str(cfg.get("sortDescBy") or "")).strip()
    if sort_desc:
        sql += f" ORDER BY {sort_desc} DESC"
    elif group_by:
        sql += f" ORDER BY {group_by}"
    return sql


def topological_sort(
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Topologically sort pipeline nodes and return ``(ordered_nodes, inputs_by_id)``.

    Preserves edge order for each node's upstream inputs (first edge = primary).
    Raises ``PipelineCycleError`` if a cycle exists and ``ValueError`` if edges
    reference unknown node IDs.
    """
    by_id: dict[str, dict[str, Any]] = {}
    order_index: dict[str, int] = {}
    for idx, n in enumerate(nodes or []):
        nid = str(n.get("id") or f"n{idx}")
        if nid in by_id:
            raise ValueError(f"Duplicate pipeline node id: {nid!r}")
        by_id[nid] = n
        order_index[nid] = idx

    in_degree: dict[str, int] = {nid: 0 for nid in by_id}
    adj: dict[str, list[str]] = {nid: [] for nid in by_id}
    inputs_by_id: dict[str, list[dict[str, Any]]] = {nid: [] for nid in by_id}

    for edge in edges or []:
        src = str(edge.get("from", ""))
        dst = str(edge.get("to", ""))
        if src not in by_id:
            raise ValueError(f"Pipeline edge references unknown source node: {src!r}")
        if dst not in by_id:
            raise ValueError(f"Pipeline edge references unknown target node: {dst!r}")
        if src == dst:
            raise PipelineCycleError(f"Pipeline self-cycle detected on node {src!r}")
        adj[src].append(dst)
        inputs_by_id[dst].append(by_id[src])
        in_degree[dst] += 1

    ready = deque(sorted([nid for nid, deg in in_degree.items() if deg == 0], key=lambda x: order_index[x]))
    ordered_ids: list[str] = []

    while ready:
        cur = ready.popleft()
        ordered_ids.append(cur)
        newly_ready: list[str] = []
        for nxt in adj[cur]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                newly_ready.append(nxt)
        if newly_ready:
            for nid in sorted(newly_ready, key=lambda x: order_index[x]):
                ready.append(nid)

    if len(ordered_ids) != len(by_id):
        remaining = [nid for nid, deg in in_degree.items() if deg > 0]
        names = [f"{nid} ({by_id[nid].get('name', '?')})" for nid in remaining]
        raise PipelineCycleError(
            "Pipeline contains a cycle involving nodes: " + ", ".join(names)
        )

    return [by_id[nid] for nid in ordered_ids], inputs_by_id


def _py_repr(val: Any) -> str:
    return repr(val)


def _emit_node_function(
    node: dict[str, Any],
    upstream: list[dict[str, Any]],
    fn_name: str,
) -> list[str]:
    """Generate a single standalone Python function for a pipeline node."""
    nid = str(node.get("id", ""))
    kind = str(node.get("kind", "transform"))
    op = str(node.get("op", "sql"))
    name = _safe_ident(str(node.get("name") or nid), "rel")
    cfg = node.get("config") if isinstance(node.get("config"), dict) else {}
    note = str(node.get("note") or "")
    in_names = [_safe_ident(str(u.get("name") or u.get("id")), "rel") for u in upstream]

    lines: list[str] = []
    lines.append(f"def {fn_name}(con: duckdb.DuckDBPyConnection, params: dict[str, Any], base_dir: Path, log: list[str]) -> pd.DataFrame:")
    doc = f"Node {nid} ({kind}.{op}) -> relation '{name}'."
    if note:
        doc += f" {note}"
    lines.append(f"    {_py_repr(doc)}")

    if kind == "extract" and op == "csv":
        path = cfg.get("path", "")
        delim = cfg.get("delimiter", ",")
        header = bool(cfg.get("header", True))
        lines.append(f"    path = _resolve_input_path(_sub({_py_repr(path)}, params), base_dir)")
        lines.append(f"    delim = _sub({_py_repr(delim)}, params)")
        lines.append(f"    header = {header!r}")
        lines.append("    sql = f\"SELECT * FROM read_csv_auto({_sql_str(str(path))}, delim={_sql_str(delim)}, header={'true' if header else 'false'})\"")
        lines.append("    df = con.execute(sql).df()")
        if bool(cfg.get("clean_names")):
            lines.append("    df = _apply_clean_names(df)")
        lines.append(f"    log.append(f'[{name}] read CSV {{path}} ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "extract" and op == "parquet":
        path = cfg.get("path", "")
        lines.append(f"    path = _resolve_input_path(_sub({_py_repr(path)}, params), base_dir, allow_glob=True)")
        lines.append("    df = con.execute(f\"SELECT * FROM read_parquet({_sql_str(str(path))})\").df()")
        if bool(cfg.get("clean_names")):
            lines.append("    df = _apply_clean_names(df)")
        lines.append(f"    log.append(f'[{name}] read Parquet {{path}} ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "extract" and op == "excel":
        path = cfg.get("path", "")
        sheet = cfg.get("sheet", 0)
        lines.append(f"    path = _resolve_input_path(_sub({_py_repr(path)}, params), base_dir)")
        if isinstance(sheet, str) and sheet:
            lines.append(f"    sheet = _sub({_py_repr(sheet)}, params)")
        else:
            lines.append(f"    sheet = {sheet if sheet not in (None, '') else 0!r}")
        lines.append("    df = pd.read_excel(path, sheet_name=sheet)")
        if bool(cfg.get("clean_names")):
            lines.append("    df = _apply_clean_names(df)")
        lines.append(f"    log.append(f'[{name}] read Excel {{path}} sheet={{sheet}} ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "extract" and op == "json":
        path = cfg.get("path", "")
        lines.append(f"    path = _resolve_input_path(_sub({_py_repr(path)}, params), base_dir)")
        lines.append("    df = con.execute(f\"SELECT * FROM read_json_auto({_sql_str(str(path))})\").df()")
        if bool(cfg.get("clean_names")):
            lines.append("    df = _apply_clean_names(df)")
        lines.append(f"    log.append(f'[{name}] read JSON {{path}} ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "extract" and op == "duckdb":
        database = cfg.get("database", "data/warehouse.duckdb")
        query = cfg.get("query", "")
        table = cfg.get("table", "")
        lines.append(f"    db_path = _resolve_input_path(_sub({_py_repr(database)}, params), base_dir)")
        lines.append("    if not db_path.is_file():")
        lines.append(f"        raise FileNotFoundError(f'DuckDB database not found: {{db_path}}')")
        if str(query).strip():
            lines.append(f"    query = _sub({_py_repr(query)}, params)")
        elif str(table).strip():
            lines.append(f"    query = 'SELECT * FROM ' + _sql_ident(_sub({_py_repr(table)}, params))")
        else:
            raise ValueError(f"DuckDB extract node {name!r} requires 'query' or 'table'")
        lines.append(
            "    source_con = duckdb.connect(str(db_path), read_only=True, config=_HARDENED_CON_CONFIG)"
        )
        lines.append("    try:")
        lines.append("        df = source_con.execute(query).df()")
        lines.append("    finally:")
        lines.append("        source_con.close()")
        if bool(cfg.get("clean_names")):
            lines.append("    df = _apply_clean_names(df)")
        lines.append(f"    log.append(f'[{name}] read DuckDB {{db_path}} ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "extract" and op == "sql_db":
        conn = cfg.get("connection", "")
        query = cfg.get("query", "SELECT 1")
        lines.append(f"    conn_str = _resolve_connection(_sub({_py_repr(conn)}, params))")
        lines.append(f"    query = _sub({_py_repr(query)}, params)")
        lines.append("    if sqlalchemy is None:")
        lines.append("        raise RuntimeError('sql_db requires SQLAlchemy, which is not installed.')")
        lines.append("    engine = sqlalchemy.create_engine(conn_str)")
        lines.append("    with engine.connect() as db_conn:")
        lines.append("        df = pd.read_sql(sqlalchemy.text(query), db_conn)")
        if bool(cfg.get("clean_names")):
            lines.append("    df = _apply_clean_names(df)")
        lines.append(f"    log.append(f'[{name}] sql_db query ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "extract" and op == "http_json":
        url = cfg.get("url", "")
        record_path = cfg.get("recordPath", "")
        lines.append(f"    url = _sub({_py_repr(url)}, params)")
        lines.append(f"    record_path = _sub({_py_repr(record_path)}, params)")
        lines.append("    payload = _http_get_json(url)")
        lines.append("    records = _extract_dot_path(payload, record_path) if record_path else payload")
        lines.append("    if isinstance(records, dict):")
        lines.append("        records = [records]")
        lines.append("    df = pd.DataFrame(records or [])")
        if bool(cfg.get("clean_names")):
            lines.append("    df = _apply_clean_names(df)")
        lines.append(f"    log.append(f'[{name}] http_json {{url}} ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "extract" and op == "inline":
        cols = cfg.get("columns") or []
        rows = cfg.get("rows") or []
        lines.append(f"    columns = {_py_repr(cols)}")
        lines.append(f"    raw_rows = {_py_repr(rows)}")
        lines.append("    rows = [[_sub(cell, params) if isinstance(cell, str) else cell for cell in r] for r in raw_rows]")
        lines.append("    df = pd.DataFrame(rows, columns=columns)")
        if bool(cfg.get("clean_names")):
            lines.append("    df = _apply_clean_names(df)")
        lines.append(f"    log.append(f'[{name}] inline data ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "transform" and op == "sql":
        raw_sql = str(cfg.get("sql") or "SELECT 1")
        primary_in = in_names[0] if in_names else ""
        lines.append(f"    sql = _sub({_py_repr(raw_sql)}, params)")
        if primary_in:
            lines.append(f"    sql = sql.replace('{{{{input}}}}', {_py_repr(primary_in)})")
        lines.append("    df = con.execute(sql).df()")
        lines.append(f"    log.append(f'[{name}] sql transform ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "transform" and op == "filter":
        if not in_names:
            raise ValueError(f"Filter node {name!r} requires an upstream input")
        where = str(cfg.get("where") or "TRUE")
        lines.append(f"    where_clause = _sub({_py_repr(where)}, params)")
        lines.append(f"    df = con.execute(f'SELECT * FROM {in_names[0]} WHERE {{where_clause}}').df()")
        lines.append(f"    log.append(f'[{name}] filter ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "transform" and op == "select":
        if not in_names:
            raise ValueError(f"Select node {name!r} requires an upstream input")
        cols = str(cfg.get("columns") or "*")
        lines.append(f"    cols = _sub({_py_repr(cols)}, params)")
        lines.append(f"    df = con.execute(f'SELECT {{cols}} FROM {in_names[0]}').df()")
        lines.append(f"    log.append(f'[{name}] select ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "transform" and op == "join":
        if len(in_names) < 2:
            raise ValueError(f"Join node {name!r} requires at least two upstream inputs")
        how = str(cfg.get("how") or "inner").upper()
        if how not in ("INNER", "LEFT", "RIGHT", "FULL", "ANTI"):
            how = "INNER"
        on = str(cfg.get("on") or "TRUE")
        lines.append(f"    on_clause = _sub({_py_repr(on)}, params)")
        lines.append(f"    l_cols = [c[0] for c in con.execute('SELECT * FROM {in_names[0]} LIMIT 0').description]")
        lines.append(f"    r_cols = [c[0] for c in con.execute('SELECT * FROM {in_names[1]} LIMIT 0').description]")
        lines.append("    l_set = set(l_cols)")
        lines.append("    r_extra = [f'r.\"{c}\"' for c in r_cols if c not in l_set]")
        lines.append("    sel = ', '.join(['l.*'] + r_extra)")
        lines.append(f"    sql = f'SELECT {{sel}} FROM {in_names[0]} AS l {how} JOIN {in_names[1]} AS r ON {{on_clause}}'")
        lines.append("    df = con.execute(sql).df()")
        lines.append(f"    log.append(f'[{name}] {how.lower()} join ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "transform" and op == "aggregate":
        if not in_names:
            raise ValueError(f"Aggregate node {name!r} requires an upstream input")
        group_by = str(cfg.get("groupBy") or "").strip()
        measures = str(cfg.get("measures") or "COUNT(*) AS row_count").strip()
        lines.append(f"    group_by = _sub({_py_repr(group_by)}, params).strip()")
        lines.append(f"    measures = _sub({_py_repr(measures)}, params).strip()")
        lines.append("    if group_by:")
        lines.append(
            f"        sql = f'SELECT {{group_by}}, {{measures}} FROM {in_names[0]} GROUP BY {{group_by}} ORDER BY {{group_by}}'"
        )
        lines.append("    else:")
        lines.append(f"        sql = f'SELECT {{measures}} FROM {in_names[0]}'")
        lines.append("    df = con.execute(sql).df()")
        lines.append(f"    log.append(f'[{name}] aggregate ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "transform" and op == "group_by":
        if not in_names:
            raise ValueError(f"Group By node {name!r} requires an upstream input")
        lines.append(f"    cfg_gb = {_py_repr(cfg)}")
        lines.append(f"    sql = _build_group_by_sql(cfg_gb, {in_names[0]!r}, params)")
        lines.append("    df = con.execute(sql).df()")
        lines.append(f"    log.append(f'[{name}] group_by ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "transform" and op == "dedupe":
        if not in_names:
            raise ValueError(f"Dedupe node {name!r} requires an upstream input")
        keys = str(cfg.get("keys") or "").strip()
        lines.append(f"    keys = _sub({_py_repr(keys)}, params).strip()")
        lines.append("    if keys:")
        order_by = str(cfg.get("orderBy") or cfg.get("order_by") or "").strip()
        if order_by:
            lines.append(f"        order_expr = _sub({_py_repr(order_by)}, params).strip()")
            lines.append(f"        sql = f'SELECT DISTINCT ON ({{keys}}) * FROM {in_names[0]} ORDER BY {{keys}}, {{order_expr}}'")
        else:
            lines.append(f"        sql = f'SELECT DISTINCT ON ({{keys}}) * FROM {in_names[0]} ORDER BY {{keys}}'")
        lines.append("    else:")
        lines.append(f"        sql = 'SELECT DISTINCT * FROM {in_names[0]}'")
        lines.append("    df = con.execute(sql).df()")
        lines.append(f"    log.append(f'[{name}] dedupe ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "transform" and op == "pivot":
        if not in_names:
            raise ValueError(f"Pivot node {name!r} requires an upstream input")
        index_cols = cfg.get("index") or cfg.get("rows") or []
        col_col = str(cfg.get("columns") or cfg.get("column") or "").strip()
        val_col = str(cfg.get("values") or cfg.get("value") or "value").strip()
        agg_fn = str(cfg.get("aggfunc") or cfg.get("agg") or "sum").strip().lower()
        lines.append(f"    df = con.execute('SELECT * FROM {in_names[0]}').df()")
        lines.append(f"    idx_cols = {_py_repr(index_cols)}")
        lines.append("    if isinstance(idx_cols, str):")
        lines.append("        idx_cols = [c.strip() for c in idx_cols.split(',') if c.strip()]")
        lines.append(f"    piv = df.pivot_table(index=idx_cols or None, columns={_py_repr(col_col)}, values={_py_repr(val_col)}, aggfunc={_py_repr(agg_fn)}, sort=False).reset_index()")
        lines.append("    piv.columns = [str(c) for c in piv.columns]")
        lines.append(f"    log.append(f'[{name}] pivot ({{len(piv)}} rows)')")
        lines.append("    return piv")

    elif kind == "transform" and op == "unpivot":
        if not in_names:
            raise ValueError(f"Unpivot node {name!r} requires an upstream input")
        id_vars = cfg.get("idVars") or cfg.get("id_vars") or []
        value_vars = cfg.get("valueVars") or cfg.get("value_vars") or None
        var_name = str(cfg.get("varName") or cfg.get("var_name") or "metric").strip()
        value_name = str(cfg.get("valueName") or cfg.get("value_name") or "value").strip()
        lines.append(f"    df = con.execute('SELECT * FROM {in_names[0]}').df()")
        lines.append(f"    id_vars = {_py_repr(id_vars)}")
        lines.append("    if isinstance(id_vars, str):")
        lines.append("        id_vars = [c.strip() for c in id_vars.split(',') if c.strip()]")
        lines.append(f"    val_vars = {_py_repr(value_vars)}")
        lines.append("    if isinstance(val_vars, str):")
        lines.append("        val_vars = [c.strip() for c in val_vars.split(',') if c.strip()] or None")
        lines.append(f"    out = df.melt(id_vars=id_vars or None, value_vars=val_vars, var_name={_py_repr(var_name)}, value_name={_py_repr(value_name)})")
        lines.append(f"    log.append(f'[{name}] unpivot ({{len(out)}} rows)')")
        lines.append("    return out")

    elif kind == "transform" and op == "python":
        if not in_names:
            raise ValueError(f"Python transform node {name!r} requires an upstream input")
        user_code = str(cfg.get("code") or "def transform(df, params):\n    return df\n")
        lines.append(f"    df = con.execute('SELECT * FROM {in_names[0]}').df()")
        lines.append(f"    out = _run_python_transform({_py_repr(user_code)}, df, params, {_py_repr(name)})")
        lines.append(f"    log.append(f'[{name}] python transform ({{len(out)}} rows)')")
        lines.append("    return out")

    elif kind == "quality" and op == "validate":
        if not in_names:
            raise ValueError(f"Validate node {name!r} requires an upstream input")
        rules = cfg.get("rules") or []
        on_fail = str(cfg.get("onFail") or "warn")
        lines.append(f"    df = con.execute('SELECT * FROM {in_names[0]}').df()")
        lines.append(f"    rules = {_py_repr(rules)}")
        lines.append(f"    _validate_df(df, rules, on_fail={_py_repr(on_fail)}, node_name={_py_repr(name)}, params=params, log=log)")
        lines.append("    return df")

    elif kind == "load" and op == "write_csv":
        if not in_names:
            raise ValueError(f"write_csv node {name!r} requires an upstream input")
        path = cfg.get("path", f"output/{name}.csv")
        lines.append(f"    out_path = _resolve_output_path(_sub({_py_repr(path)}, params), base_dir)")
        lines.append("    out_path.parent.mkdir(parents=True, exist_ok=True)")
        lines.append(
            f"    con.execute(f\"COPY {in_names[0]} TO {{_sql_str(str(out_path))}} (HEADER, DELIMITER ',')\")"
        )
        lines.append(f"    df = con.execute('SELECT * FROM {in_names[0]}').df()")
        lines.append(f"    log.append(f'[{name}] wrote CSV {{out_path}} ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "load" and op == "write_parquet":
        if not in_names:
            raise ValueError(f"write_parquet node {name!r} requires an upstream input")
        path = cfg.get("path", f"output/{name}.parquet")
        lines.append(f"    out_path = _resolve_output_path(_sub({_py_repr(path)}, params), base_dir)")
        lines.append("    out_path.parent.mkdir(parents=True, exist_ok=True)")
        lines.append(
            f"    con.execute(f\"COPY {in_names[0]} TO {{_sql_str(str(out_path))}} (FORMAT PARQUET)\")"
        )
        lines.append(f"    df = con.execute('SELECT * FROM {in_names[0]}').df()")
        lines.append(f"    log.append(f'[{name}] wrote Parquet {{out_path}} ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "load" and op == "write_excel":
        if not in_names:
            raise ValueError(f"write_excel node {name!r} requires an upstream input")
        path = cfg.get("path", f"output/{name}.xlsx")
        lines.append(f"    out_path = _resolve_output_path(_sub({_py_repr(path)}, params), base_dir)")
        lines.append("    out_path.parent.mkdir(parents=True, exist_ok=True)")
        lines.append(f"    df = con.execute('SELECT * FROM {in_names[0]}').df()")
        lines.append("    df.to_excel(out_path, index=False)")
        lines.append(f"    log.append(f'[{name}] wrote Excel {{out_path}} ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "load" and op == "write_duckdb":
        if not in_names:
            raise ValueError(f"write_duckdb node {name!r} requires an upstream input")
        db_path = cfg.get("database", "output/warehouse.duckdb")
        table = cfg.get("table", name)
        mode = str(cfg.get("mode") or "replace").lower()
        lines.append(f"    db_path = _resolve_output_path(_sub({_py_repr(db_path)}, params), base_dir)")
        lines.append("    db_path.parent.mkdir(parents=True, exist_ok=True)")
        lines.append(f"    table = _sub({_py_repr(table)}, params)")
        lines.append(f"    df = con.execute('SELECT * FROM {in_names[0]}').df()")
        lines.append(
            "    target_con = duckdb.connect(str(db_path), config=_HARDENED_CON_CONFIG)"
        )
        lines.append("    try:")
        lines.append("        target_con.register('_incoming_df', df)")
        if mode == "append":
            lines.append("        target_con.execute(f'CREATE TABLE IF NOT EXISTS {_sql_ident(table)} AS SELECT * FROM _incoming_df WHERE 1=0')")
            lines.append("        target_con.execute(f'INSERT INTO {_sql_ident(table)} SELECT * FROM _incoming_df')")
        else:
            lines.append("        target_con.execute(f'CREATE OR REPLACE TABLE {_sql_ident(table)} AS SELECT * FROM _incoming_df')")
        lines.append("    finally:")
        lines.append("        target_con.close()")
        lines.append(f"    log.append(f'[{name}] wrote DuckDB {{db_path}}::{{table}} ({{len(df)}} rows, mode={mode})')")
        lines.append("    return df")

    elif kind == "load" and op == "write_db":
        if not in_names:
            raise ValueError(f"write_db node {name!r} requires an upstream input")
        conn = cfg.get("connection", "")
        table = cfg.get("table", name)
        mode = str(cfg.get("mode") or "replace").lower()
        lines.append(f"    conn_str = _resolve_connection(_sub({_py_repr(conn)}, params))")
        lines.append(f"    table = _sub({_py_repr(table)}, params)")
        lines.append(f"    df = con.execute('SELECT * FROM {in_names[0]}').df()")
        lines.append("    if sqlalchemy is None:")
        lines.append("        raise RuntimeError('write_db requires SQLAlchemy, which is not installed.')")
        lines.append("    engine = sqlalchemy.create_engine(conn_str)")
        lines.append(f"    df.to_sql(table, engine, if_exists={_py_repr(mode)}, index=False)")
        lines.append(f"    log.append(f'[{name}] wrote DB table {{table}} ({{len(df)}} rows)')")
        lines.append("    return df")

    elif kind == "publish" and op == "dataset":
        if not in_names:
            raise ValueError(f"Publish dataset node {name!r} requires an upstream input")
        lines.append(f"    df = con.execute('SELECT * FROM {in_names[0]}').df()")
        lines.append(f"    log.append(f'[{name}] published dataset ({{len(df)}} rows, {{len(df.columns)}} cols)')")
        lines.append("    return df")

    else:
        raise ValueError(f"Unsupported pipeline operation: kind={kind!r}, op={op!r} on node {name!r}")

    return lines


def generate_pipeline_code(blueprint: dict[str, Any]) -> str:
    """Generate a standalone, readable ``pipeline.py`` from a blueprint."""
    meta = blueprint.get("meta") or {}
    bp_name = meta.get("name", "Blueprint")
    bp_desc = meta.get("description", "")
    pipe = blueprint.get("pipeline") or {}
    nodes = pipe.get("nodes") or []
    edges = pipe.get("edges") or []
    params_def = blueprint.get("params") or []

    ordered_nodes, inputs_by_id = topological_sort(nodes, edges)

    default_params: dict[str, Any] = {}
    for p in params_def:
        if isinstance(p, dict) and p.get("name"):
            default_params[str(p["name"])] = p.get("default", "")

    header_doc = f"Generated ELT pipeline for {bp_name}."
    if bp_desc:
        header_doc += f"\n\n{bp_desc}"

    parts: list[str] = [
        _py_repr(header_doc),
        "",
        "from __future__ import annotations",
        "",
        "import argparse",
        "import ast",
        "import json",
        "import math",
        "import os",
        "import re",
        "import urllib.request",
        "from pathlib import Path",
        "from typing import Any",
        "",
        "import duckdb",
        "import pandas as pd",
        "",
        "try:",
        "    import requests",
        "except ImportError:  # pragma: no cover",
        "    requests = None",
        "",
        "try:",
        "    import sqlalchemy",
        "except ImportError:  # pragma: no cover",
        "    sqlalchemy = None",
        "",
        f"DEFAULT_PARAMS: dict[str, Any] = {json.dumps(default_params, indent=4)}",
        "",
        "_PARAM_RE = re.compile(r'\\$\\{([a-zA-Z0-9_.-]+)\\}')",
        "",
        "",
        "def _sub(value: Any, params: dict[str, Any]) -> str:",
        "    \"\"\"Substitute ${param_name} placeholders in a string config value.\"\"\"",
        "    if value is None:",
        "        return ''",
        "    s = str(value)",
        "    def _repl_key(key: str, raw: str) -> str:",
        "        return str(params[key]) if key in params and params[key] is not None else raw",
        "    return re.sub(r'\\$\\{\\s*([a-zA-Z0-9_.-]+)\\s*\\}|\\{\\{\\s*([a-zA-Z0-9_.-]+)\\s*\\}\\}', lambda m: _repl_key(m.group(1) or m.group(2), m.group(0)), s)",
        "",
        "",
        "def _sql_str(value: str) -> str:",
        "    \"\"\"Quote a string literal safely for DuckDB SQL.\"\"\"",
        "    return \"'\" + str(value).replace(\"'\", \"''\") + \"'\"",
        "",
        "",
        "def _build_group_by_sql(cfg: dict[str, Any], in_name: str, params: dict[str, Any]) -> str:",
        "    group_by = _sub(cfg.get('groupBy') or '', params).strip()",
        "    raw_summaries = cfg.get('summaries') or []",
        "    agg_exprs: list[str] = []",
        "    for idx, item in enumerate(raw_summaries):",
        "        if not isinstance(item, dict):",
        "            continue",
        "        fn = str(item.get('fn') or 'count').strip().lower()",
        "        col = _sub(item.get('column') or '', params).strip()",
        "        alias = _sub(item.get('alias') or '', params).strip()",
        "        if not alias:",
        "            base = 'n' if (fn == 'count' and not col) else f'{fn}_{col or idx + 1}'",
        "            alias = re.sub(r'[^A-Za-z0-9_]+', '_', base).strip('_') or f'col_{idx + 1}'",
        "        if fn == 'count':",
        "            expr = 'COUNT(*)' if (not col or col in ('*', '(all rows)')) else f'COUNT({col})'",
        "        elif fn == 'count_distinct':",
        "            if not col or col == '(all rows)':",
        "                raise ValueError('count_distinct summary requires a column name')",
        "            expr = f'COUNT(DISTINCT {col})'",
        "        elif fn in ('sum', 'avg', 'mean', 'min', 'max', 'median', 'first', 'last'):",
        "            if not col or col in ('*', '(all rows)'):",
        "                raise ValueError(f'{fn} summary requires a column name')",
        "            sql_fn = 'AVG' if fn == 'mean' else fn.upper()",
        "            expr = f'{sql_fn}({col})'",
        "        else:",
        "            raise ValueError(f'Unsupported group_by summary function {fn!r}')",
        "        ident = '\"' + alias.replace('\"', '\"\"') + '\"'",
        "        agg_exprs.append(f'{expr} AS {ident}')",
        "    if not agg_exprs:",
        "        agg_exprs = ['COUNT(*) AS n']",
        "    select_cols = ([group_by] if group_by else []) + agg_exprs",
        "    sep = ', '",
        "    sql = f'SELECT {sep.join(select_cols)} FROM {in_name}'",
        "    if group_by:",
        "        sql += f' GROUP BY {group_by}'",
        "    sort_desc = _sub(cfg.get('sortDescBy') or '', params).strip()",
        "    if sort_desc:",
        "        sql += f' ORDER BY {sort_desc} DESC'",
        "    elif group_by:",
        "        sql += f' ORDER BY {group_by}'",
        "    return sql",
        "",
        "",
        "def _contain_path(raw: str, base_dir: Path) -> Path:",
        "    raw_str = '' if raw is None else str(raw).strip()",
        "    if not raw_str or '\\x00' in raw_str:",
        "        raise ValueError(f'Invalid path: {raw!r}')",
        "    base_str = os.path.abspath(str(base_dir))",
        "    cand_str = os.path.abspath(raw_str if os.path.isabs(raw_str) else os.path.join(base_str, raw_str))",
        "    try:",
        "        inside = os.path.commonpath([base_str, cand_str]) == base_str",
        "    except ValueError:",
        "        inside = False",
        "    if not inside:",
        "        raise ValueError(f'Path {raw!r} escapes base directory {base_str!r}')",
        "    return Path(cand_str)",
        "",
        "",
        "def _sql_ident(value: str) -> str:",
        "    \"\"\"Quote a DuckDB identifier safely.\"\"\"",
        "    return '\"' + str(value).replace('\"', '\"\"') + '\"'",
        "",
        "",
        "def _resolve_input_path(raw: str, base_dir: Path, allow_glob: bool = False) -> Path:",
        "    _ = allow_glob",
        "    return _contain_path(raw, base_dir)",
        "",
        "",
        "# Secondary DuckDB connections (extract.duckdb, load.write_duckdb) do not",
        "# inherit the main connection's lockdown, so they carry their own config.",
        "_PY_ALLOWED_IMPORTS = " + repr(sorted(_safety.ALLOWED_IMPORT_MODULES)) + "",
        "_PY_FORBIDDEN_MODULES = " + repr(sorted(_safety._FORBIDDEN_MODULES)) + "",
        "_PY_FORBIDDEN_CALLS = " + repr(sorted(_safety._FORBIDDEN_CALLS)) + "",
        "_PY_FORBIDDEN_METHODS = " + repr(sorted(_safety._FORBIDDEN_METHOD_CALLS)) + "",
        "_PY_FORBIDDEN_ATTRS = " + repr(sorted(_safety._FORBIDDEN_ATTRS)) + "",
        "_PY_SAFE_BUILTINS = " + repr(sorted(_safety._SAFE_BUILTIN_NAMES)) + "",
        "_PY_TRANSFORM_TIMEOUT_S = 60.0",
        "_ALLOW_USER_CODE = os.environ.get('BLUEPRINT_STUDIO_ALLOW_USER_CODE', '').strip().lower() in {'1', 'true', 'yes', 'on'}",
        "",

        "_HARDENED_CON_CONFIG = {",
        "    'enable_external_access': 'false',",
        "    'lock_configuration': 'true',",
        "}",
        "",
        "",
        'def _symlink_targets(root: Path) -> list:',
        '    """Resolved targets of symlinks already present inside the workspace."""',
        '    out: list[str] = []',
        '    seen: set[str] = set()',
        '    skip = {"__pycache__", "node_modules", "venv", "env"}',
        '    stack = [(root, 0)]',
        '    while stack and len(out) < 200:',
        '        current, depth = stack.pop()',
        '        if depth >= 3:',
        '            continue',
        '        try:',
        '            entries = list(os.scandir(current))',
        '        except OSError:',
        '            continue',
        '        for entry in entries:',
        '            if entry.name.startswith(".") or entry.name in skip:',
        '                continue',
        '            if not entry.is_symlink():',
        '                if entry.is_dir(follow_symlinks=False):',
        '                    stack.append((Path(entry.path), depth + 1))',
        '                continue',
        '            try:',
        '                resolved = Path(entry.path).resolve(strict=True)',
        '            except OSError:',
        '                continue',
        '            key = str(resolved)',
        '            if key == str(root) or key in seen:',
        '                continue',
        '            seen.add(key)',
        '            out.append(key)',
        '            if resolved.is_dir():',
        '                stack.append((resolved, depth + 1))',
        '    return out',
        '',
        '',
        'def _harden_connection(con: Any, base_dir: Path, allow_symlinks: bool = True) -> None:',
        '    """Disable DuckDB filesystem/module access; pin base_dir as the only root."""',
        '    root = Path(base_dir).expanduser().resolve()',
        '    try:',
        '        root.mkdir(parents=True, exist_ok=True)',
        '    except OSError:',
        '        pass',
        '    allowed = [str(root), *(_symlink_targets(root) if allow_symlinks else [])]',
        '    con.execute("SET allowed_directories = ?", [allowed])',
        '    con.execute("SET enable_external_access = false")',
        '    con.execute("SET lock_configuration = true")',
        '',
        '',
        'def _restricted_import(name, globals=None, locals=None, fromlist=(), level=0):',
        '    if level:',
        '        raise ValueError("relative imports are not permitted in a python transform")',
        '    root = str(name).split(".")[0]',
        '    if root in _PY_FORBIDDEN_MODULES or root not in _PY_ALLOWED_IMPORTS:',
        '        raise ValueError(f"importing {name!r} is not permitted in a python transform")',
        '    return __import__(name, globals, locals, fromlist, level)',
        '',
        '',
        'def _safe_builtins():',
        '    import builtins as _b',
        '    out = {}',
        '    for _n in _PY_SAFE_BUILTINS:',
        '        if hasattr(_b, _n):',
        '            out[_n] = getattr(_b, _n)',
        '    out["__import__"] = _restricted_import',
        '    return out',
        '',
        '',
        'def _validate_transform_code(source, node_name):',
        '    import ast as _ast',
        '    import string as _string',
        '    try:',
        '        tree = _ast.parse(source, filename=f"<{node_name}>", mode="exec")',
        '    except SyntaxError as exc:',
        '        raise ValueError(f"Python transform {node_name!r} has a syntax error: {exc}") from exc',
        '    safe_format_attr_ids = set()',
        '    for node in _ast.walk(tree):',
        '        if isinstance(node, _ast.Call):',
        '            func = node.func',
        '            if isinstance(func, _ast.Name) and func.id in _PY_FORBIDDEN_CALLS:',
        '                raise ValueError(f"line {node.lineno}: calling {func.id}() is not permitted in a python transform")',
        '            if isinstance(func, _ast.Attribute) and func.attr == "format":',
        '                if not (isinstance(func.value, _ast.Constant) and isinstance(func.value.value, str)):',
        '                    raise ValueError(f"line {node.lineno}: .format() is only permitted on string literals in a python transform")',
        '                try:',
        '                    for _, field_name, _, _ in _string.Formatter().parse(func.value.value):',
        '                        if field_name and any(ch in field_name for ch in (".", "[", "]", "__")):',
        '                            raise ValueError(f"line {node.lineno}: format field {field_name!r} is not permitted in a python transform")',
        '                except ValueError as exc:',
        '                    raise ValueError(f"line {node.lineno}: invalid format string: {exc}") from exc',
        '                safe_format_attr_ids.add(id(func))',
        '            elif isinstance(func, _ast.Attribute) and func.attr in _PY_FORBIDDEN_METHODS:',
        '                raise ValueError(f"line {node.lineno}: method .{func.attr}() is not permitted in a python transform")',
        '    for node in _ast.walk(tree):',
        '        if isinstance(node, _ast.Import):',
        '            for alias in node.names:',
        '                root = alias.name.split(".")[0]',
        '                if root in _PY_FORBIDDEN_MODULES or root not in _PY_ALLOWED_IMPORTS:',
        '                    raise ValueError(f"line {node.lineno}: importing {alias.name!r} is not permitted in a python transform")',
        '        elif isinstance(node, _ast.ImportFrom):',
        '            if node.level:',
        '                raise ValueError(f"line {node.lineno}: relative imports are not permitted in a python transform")',
        '            root = (node.module or "").split(".")[0]',
        '            if root in _PY_FORBIDDEN_MODULES or root not in _PY_ALLOWED_IMPORTS:',
        '                raise ValueError(f"line {node.lineno}: importing {(node.module or "")!r} is not permitted in a python transform")',
        '            for alias in node.names:',
        '                if alias.name == "*":',
        '                    raise ValueError(f"line {node.lineno}: wildcard imports are not permitted in a python transform")',
        '                if (',
        '                    alias.name in _PY_FORBIDDEN_CALLS',
        '                    or alias.name in _PY_FORBIDDEN_ATTRS',
        '                    or alias.name in _PY_FORBIDDEN_METHODS',
        '                    or (alias.name.startswith("__") and alias.name.endswith("__"))',
        '                ):',
        '                    raise ValueError(f"line {node.lineno}: importing {alias.name!r} is not permitted in a python transform")',
        '        elif isinstance(node, _ast.Attribute):',
        '            attr = node.attr',
        '            if id(node) in safe_format_attr_ids:',
        '                continue',
        '            if (attr.startswith("__") and attr.endswith("__")) or attr in _PY_FORBIDDEN_ATTRS or attr in _PY_FORBIDDEN_METHODS or attr == "format":',
        '                raise ValueError(f"line {node.lineno}: attribute {attr!r} is not permitted in a python transform")',
        '        elif isinstance(node, _ast.Name):',
        '            if node.id in _PY_FORBIDDEN_CALLS or (node.id.startswith("__") and node.id.endswith("__")):',
        '                raise ValueError(f"line {node.lineno}: {node.id!r} is not permitted in a python transform")',
        '    if not any(isinstance(n, _ast.FunctionDef) and n.name == "transform" for n in tree.body):',
        '        raise ValueError(f"Python transform {node_name!r} must define \'def transform(df, params): ...\'")',
        '    return tree',
        '',
        '',
        '_SANDBOXED_THREADS: set[int] = set()',
        '_AUDIT_INSTALLED = False',
        '_BLOCKED_AUDIT_EXACT = frozenset({"open", "compile", "code.__new__", "sys.addaudithook"})',
        '_BLOCKED_AUDIT_PREFIXES = (',
        '    "os.", "posix.", "nt.", "subprocess.", "socket.", "urllib.", "http.",',
        '    "ctypes.", "shutil.", "pickle.", "marshal.", "webbrowser.", "fcntl.",',
        '    "pty.", "sqlite3.", "tempfile.", "gc.", "winreg.", "ftplib.", "smtplib.",',
        '    "imaplib.", "poplib.", "telnetlib.", "ssl.",',
        ')',
        '',
        '',
        'def _sandbox_audit_hook(event, args):',
        '    import threading as _t',
        '    if _t.get_ident() not in _SANDBOXED_THREADS:',
        '        return',
        '    if event in _BLOCKED_AUDIT_EXACT or event.startswith(_BLOCKED_AUDIT_PREFIXES):',
        '        raise ValueError(f"Runtime operation {event!r} is not permitted inside a python transform")',
        '',
        '',
        'def _ensure_audit_hook():',
        '    global _AUDIT_INSTALLED',
        '    if not _AUDIT_INSTALLED:',
        '        import sys as _sys',
        '        _sys.addaudithook(_sandbox_audit_hook)',
        '        _AUDIT_INSTALLED = True',
        '',
        '',
        'def _preimport_allowed(tree):',
        '    import ast as _ast',
        '    import importlib as _il',
        '    for node in _ast.walk(tree):',
        '        if isinstance(node, _ast.Import):',
        '            for alias in node.names:',
        '                root = alias.name.split(".")[0]',
        '                if root in _PY_ALLOWED_IMPORTS:',
        '                    _il.import_module(alias.name)',
        '        elif isinstance(node, _ast.ImportFrom) and node.module:',
        '            root = node.module.split(".")[0]',
        '            if root in _PY_ALLOWED_IMPORTS:',
        '                _il.import_module(node.module)',
        '',
        '',
        'def _call_with_timeout(fn, args, timeout_s, sandbox=True):',
        '    import threading as _t',
        '    if sandbox:',
        '        _ensure_audit_hook()',
        '    box = {}',
        '    def _target():',
        '        tid = _t.get_ident()',
        '        if sandbox:',
        '            _SANDBOXED_THREADS.add(tid)',
        '        try:',
        '            box["value"] = fn(*args)',
        '        except BaseException as exc:',
        '            box["error"] = exc',
        '        finally:',
        '            if sandbox:',
        '                _SANDBOXED_THREADS.discard(tid)',
        '    worker = _t.Thread(target=_target, name="bp-user-transform", daemon=True)',
        '    worker.start()',
        '    worker.join(timeout_s)',
        '    if worker.is_alive():',
        '        raise TimeoutError(f"Python transform exceeded the {timeout_s:g}s time limit and was abandoned.")',
        '    if "error" in box:',
        '        raise box["error"]',
        '    return box.get("value")',
        '',
        '',
        'def _run_python_transform(user_code, df, params, node_name):',
        '    if _ALLOW_USER_CODE:',
        '        ns = {"pd": pd, "re": re, "math": math}',
        '        exec(compile(user_code, "<python-transform>", "exec"), ns)',
        '        fn = ns.get("transform")',
        '        if not callable(fn):',
        '            raise ValueError(f"Python transform {node_name!r} must define \'def transform(df, params): ...\'")',
        '        out = fn(df.copy(), params)',
        '    else:',
        '        tree = _validate_transform_code(user_code, node_name)',
        '        _preimport_allowed(tree)',
        '        code_obj = compile(user_code, "<python-transform>", "exec")',
        '        ns = {"pd": pd, "re": re, "math": math, "__builtins__": _safe_builtins()}',
        '        def _run_sandboxed():',
        '            exec(code_obj, ns)',
        '            fn = ns.get("transform")',
        '            if not callable(fn):',
        '                raise ValueError(f"Python transform {node_name!r} must define \'def transform(df, params): ...\'")',
        '            return fn(df.copy(), params)',
        '        out = _call_with_timeout(_run_sandboxed, (), _PY_TRANSFORM_TIMEOUT_S, sandbox=True)',
        '    if not isinstance(out, pd.DataFrame):',
        '        raise TypeError(f"Python transform {node_name!r} must return a pandas.DataFrame")',
        '    return out',
        '',
        '',
        "def _resolve_output_path(raw: str, base_dir: Path) -> Path:",
        "    return _contain_path(raw, base_dir)",
        "",
        "",
        "def _resolve_connection(conn: str) -> str:",
        "    if conn.startswith('env:'):",
        "        var = conn[4:].strip()",
        "        val = os.environ.get(var)",
        "        if not val:",
        "            raise RuntimeError(f'Environment variable {var!r} is not set for database connection.')",
        "        return val",
        "    return conn",
        "",
        "",
        "def _http_get_json(url: str) -> Any:",
        "    if requests is not None:",
        "        resp = requests.get(url, timeout=30)",
        "        resp.raise_for_status()",
        "        return resp.json()",
        "    with urllib.request.urlopen(url, timeout=30) as resp:",
        "        return json.loads(resp.read().decode('utf-8'))",
        "",
        "",
        "def _extract_dot_path(obj: Any, path: str) -> Any:",
        "    cur = obj",
        "    for part in path.split('.'):",
        "        if not part:",
        "            continue",
        "        if isinstance(cur, dict):",
        "            cur = cur.get(part)",
        "        elif isinstance(cur, list) and part.isdigit():",
        "            cur = cur[int(part)]",
        "        else:",
        "            return None",
        "    return cur",
        "",
        "",
        "def _clean_col_name(name: Any) -> str:",
        "    raw = str(name if name is not None else '').strip()",
        "    raw = re.sub(r'([a-z0-9])([A-Z])', r'\\1_\\2', raw)",
        "    raw = re.sub(r'[^a-zA-Z0-9]+', '_', raw).strip('_').lower()",
        "    if not raw:",
        "        return 'col'",
        "    if raw[0].isdigit():",
        "        return 'col_' + raw",
        "    return raw",
        "",
        "",
        "def _apply_clean_names(df: pd.DataFrame) -> pd.DataFrame:",
        "    seen: dict[str, int] = {}",
        "    cleaned: list[str] = []",
        "    for col in df.columns:",
        "        base = _clean_col_name(col)",
        "        count = seen.get(base, 0) + 1",
        "        seen[base] = count",
        "        cleaned.append(base if count == 1 else f'{base}_{count}')",
        "    out = df.copy()",
        "    out.columns = cleaned",
        "    return out",
        "",
        "",
        "def _validate_df(",
        "    df: pd.DataFrame,",
        "    rules: list[dict[str, Any]],",
        "    on_fail: str,",
        "    node_name: str,",
        "    params: dict[str, Any],",
        "    log: list[str],",
        ") -> None:",
        "    failures: list[str] = []",
        "    for rule in rules or []:",
        "        raw_col = rule.get('columns') if rule.get('columns') is not None else rule.get('column', '')",
        "        check = str(rule.get('check', '')).strip().lower()",
        "        arg = rule.get('arg')",
        "        if check == 'unique' and (isinstance(raw_col, list) or (isinstance(raw_col, str) and ',' in raw_col)):",
        "            cols = [str(_sub(c, params)).strip() for c in (raw_col if isinstance(raw_col, list) else raw_col.split(',')) if str(c).strip()]",
        "            missing_cols = [c for c in cols if c not in df.columns]",
        "            if missing_cols:",
        "                failures.append(f'grain column(s) {missing_cols!r} not found')",
        "            else:",
        "                dups = int(df.duplicated(subset=cols).sum())",
        "                if dups > 0:",
        "                    failures.append(f'grain {cols!r} has {dups} duplicate row(s)')",
        "            continue",
        "        col = _sub(raw_col, params)",
        "        if col not in df.columns:",
        "            failures.append(f'column {col!r} not found')",
        "            continue",
        "        series = df[col]",
        "        if check == 'not_null':",
        "            bad = int(series.isna().sum())",
        "            if bad > 0:",
        "                failures.append(f'{col} has {bad} null value(s)')",
        "        elif check == 'unique':",
        "            dups = int(series.duplicated().sum())",
        "            if dups > 0:",
        "                failures.append(f'{col} has {dups} duplicate value(s)')",
        "        elif check == 'range':",
        "            lo, hi = None, None",
        "            if isinstance(arg, (list, tuple)) and len(arg) == 2:",
        "                lo, hi = arg[0], arg[1]",
        "            elif isinstance(arg, dict):",
        "                lo, hi = arg.get('min'), arg.get('max')",
        "            elif isinstance(arg, str):",
        "                s_arg = _sub(arg, params).strip()",
        "                parts = re.split(r'\\s*(?:\\.\\.|,)\\s*', s_arg)",
        "                if len(parts) != 2:",
        "                    m_dash = re.match(r'^(-?\\d+(?:\\.\\d+)?)\\s*-\\s*(-?\\d+(?:\\.\\d+)?)$', s_arg)",
        "                    if m_dash:",
        "                        parts = [m_dash.group(1), m_dash.group(2)]",
        "                if len(parts) == 2:",
        "                    lo = float(parts[0]) if parts[0] != '' else None",
        "                    hi = float(parts[1]) if parts[1] != '' else None",
        "            num = pd.to_numeric(series, errors='coerce')",
        "            if lo is not None and (num.dropna() < float(lo)).any():",
        "                failures.append(f'{col} has values below {lo}')",
        "            if hi is not None and (num.dropna() > float(hi)).any():",
        "                failures.append(f'{col} has values above {hi}')",
        "        elif check == 'regex':",
        "            pat = re.compile(_sub(arg or '', params))",
        "            bad = [v for v in series.dropna().astype(str) if not pat.search(v)]",
        "            if bad:",
        "                failures.append(f'{col} has {len(bad)} value(s) failing regex {pat.pattern!r}')",
        "        elif check == 'accepted':",
        "            if isinstance(arg, str):",
        "                allowed = {x.strip() for x in _sub(arg, params).split(',') if x.strip()}",
        "            else:",
        "                allowed = set(arg or [])",
        "            bad = [v for v in series.dropna() if v not in allowed and str(v) not in allowed]",
        "            if bad:",
        "                failures.append(f'{col} has {len(bad)} unexpected value(s): {bad[:3]}')",
        "        else:",
        "            failures.append(f'unknown validation check {check!r} on {col!r}')",
        "    if failures:",
        "        msg = f'[{node_name}] validation failed: ' + '; '.join(failures)",
        "        log.append(msg)",
        "        if on_fail == 'fail':",
        "            raise ValueError(msg)",
        "    else:",
        "        log.append(f'[{node_name}] validation passed ({len(rules or [])} rule(s), {len(df)} rows)')",
        "",
    ]

    # Emit one function per node in topological order
    fn_plan: list[tuple[str, str, str, str]] = []  # (fn_name, rel_name, kind, op)
    used_fns: set[str] = set()
    used_rels: dict[str, tuple[str, str]] = {}
    for idx, node in enumerate(ordered_nodes):
        nid = str(node.get("id") or f"n{idx}")
        raw_name = str(node.get("name") or nid)
        nkind = str(node.get("kind") or "")
        rel_name = _safe_ident(raw_name, "rel")
        if rel_name in used_rels:
            prev_raw, prev_kind = used_rels[rel_name]
            # A publish/load sink may share its upstream relation name (pass-through),
            # but two producers or differently-named nodes normalizing to the same ident collide.
            if prev_raw != raw_name or (nkind not in ("publish", "load") and prev_kind not in ("publish", "load")):
                raise ValueError(
                    f"Pipeline relation name collision: nodes {prev_raw!r} and {raw_name!r} both normalize to {rel_name!r}"
                )
        used_rels[rel_name] = (raw_name, nkind)
        fn_name = f"step_{rel_name}"
        if fn_name in used_fns:
            fn_name = f"step_{rel_name}_{idx}"
        used_fns.add(fn_name)
        fn_lines = _emit_node_function(node, inputs_by_id[nid], fn_name)
        parts.append("")
        parts.extend(fn_lines)
        fn_plan.append((fn_name, rel_name, str(node.get("kind", "")), str(node.get("op", ""))))

    # Emit run() orchestrator
    parts.extend(
        [
            "",
            "",
            "def run(",
            "    params: dict[str, Any] | None = None,",
            "    base_dir: str | Path | None = None,",
            "    log: list[str] | None = None,",
            ") -> dict[str, pd.DataFrame]:",
            "    \"\"\"Execute the ELT pipeline and return published datasets.\"\"\"",
            "    eff_params = dict(DEFAULT_PARAMS)",
            "    if params:",
            "        eff_params.update(params)",
            "    root = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent if '__file__' in globals() else Path.cwd()",
            "    run_log = log if log is not None else []",
            "    datasets: dict[str, pd.DataFrame] = {}",
            "    con = duckdb.connect(database=':memory:')",
            "    _harden_connection(con, root, allow_symlinks=(base_dir is not None))",
            "    try:",
        ]
    )

    if not fn_plan:
        parts.append("        run_log.append('Pipeline has no nodes.')")
    else:
        for fn_name, rel_name, kind, op in fn_plan:
            parts.append(f"        df_{rel_name} = {fn_name}(con, eff_params, root, run_log)")
            parts.append(f"        con.register({_py_repr(rel_name)}, df_{rel_name})")
            if kind == "publish" and op == "dataset":
                parts.append(f"        datasets[{_py_repr(rel_name)}] = df_{rel_name}")

    parts.extend(
        [
            "        return datasets",
            "    finally:",
            "        con.close()",
            "",
            "",
            "def _build_arg_parser() -> argparse.ArgumentParser:",
            f"    parser = argparse.ArgumentParser(description={_py_repr(f'Run ELT pipeline for {bp_name}')})",
            "    parser.add_argument('--base-dir', default=None, help='Base directory for relative file paths')",
            "    parser.add_argument('--params', default='', help='JSON object of parameter overrides')",
            "    parser.add_argument('--param', action='append', default=[], help='Parameter override (key=value, repeatable)')",
        ]
    )
    for p in params_def:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        pname = str(p["name"])
        pdesc = str(p.get("description") or f"Parameter {pname}")
        pdef = p.get("default", "")
        parts.append(
            f"    parser.add_argument('--{pname.replace('_', '-')}', dest={_py_repr(pname)}, default={_py_repr(pdef)}, help={_py_repr(pdesc)})"
        )
    parts.extend(
        [
            "    return parser",
            "",
            "",
            "if __name__ == '__main__':",
            "    args = _build_arg_parser().parse_args()",
            "    cli_params = {k: v for k, v in vars(args).items() if k not in ('base_dir', 'params', 'param') and v is not None}",
            "    if getattr(args, 'params', ''):",
            "        raw_p = json.loads(args.params)",
            "        if isinstance(raw_p, dict):",
            "            cli_params.update(raw_p)",
            "    for item in getattr(args, 'param', []) or []:",
            "        if '=' not in item:",
            "            raise ValueError(f'Invalid --param {item!r}: expected key=value')",
            "        pk, pv = item.split('=', 1)",
            "        cli_params[pk.strip()] = pv.strip()",
            "    logs: list[str] = []",
            "    result = run(params=cli_params, base_dir=args.base_dir, log=logs)",
            "    for line in logs:",
            "        print(line)",
            "    print(f'Published {len(result)} dataset(s): {list(result.keys())}')",
            "",
        ]
    )

    return "\n".join(parts)
