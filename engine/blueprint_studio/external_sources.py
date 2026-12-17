"""First-class external Python / SQL data source registration & execution (Stage 1 Foundation)."""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from .model import substitute_text

_SAFE_ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP", "VIRTUAL_ENV", "PYTHONPATH")


def sanitized_subprocess_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Return a minimal subprocess environment stripped of unrelated host secrets."""
    env = {k: v for k, v in os.environ.items() if k in _SAFE_ENV_KEYS}
    if extra:
        for k, v in extra.items():
            env[str(k)] = str(v)
    return env


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_external_sources(blueprint: dict[str, Any]) -> list[dict[str, Any]]:
    raw = blueprint.get("external_sources") or blueprint.get("externalSources") or []
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        sid = str(item.get("id") or f"ext_{idx + 1}").strip()
        path = str(item.get("path") or "").strip()
        if not path:
            continue
        stype = str(item.get("type") or ("sql" if path.lower().endswith(".sql") else "python")).strip().lower()
        outputs = [o for o in (item.get("outputs") or []) if isinstance(o, dict) and o.get("name")]
        out.append({
            "id": sid,
            "type": stype,
            "path": path,
            "outputs": outputs,
            "parameters": list(item.get("parameters") or []),
            "cadence": str(item.get("cadence") or ""),
            "owner": str(item.get("owner") or ""),
            "timeout_seconds": int(item.get("timeout_seconds") or 300),
        })
    return out


def _load_table(path: Path, fmt: str | None = None) -> Any:
    import pandas as pd
    ext = (fmt or path.suffix.lstrip(".")).strip().lower()
    if ext == "parquet":
        return pd.read_parquet(path)
    if ext == "csv":
        return pd.read_csv(path)
    if ext in ("xlsx", "xls"):
        return pd.read_excel(path)
    if ext == "json":
        return pd.read_json(path)
    raise ValueError(f"Unsupported external output format {ext!r} for {path}")


def _validate_output_contract(name: str, df: Any, spec: dict[str, Any]) -> None:
    req_cols = [str(c) for c in (spec.get("required_columns") or spec.get("schema") or []) if str(c).strip()]
    missing = [c for c in req_cols if c not in df.columns]
    if missing:
        raise ValueError(f"External dataset {name!r} missing required column(s): {missing!r}")
    grain = [str(c) for c in (spec.get("grain") or []) if str(c).strip()]
    if grain:
        missing_g = [c for c in grain if c not in df.columns]
        if missing_g:
            raise ValueError(f"External dataset {name!r} missing grain column(s): {missing_g!r}")
        dups = int(df.duplicated(subset=grain).sum())
        if dups > 0:
            raise ValueError(f"External dataset {name!r} failed grain uniqueness on {grain!r}: {dups} duplicate row(s)")


def run_external_source(
    source: dict[str, Any],
    *,
    base_dir: str | Path,
    params: dict[str, Any] | None = None,
    log: list[str] | None = None,
) -> dict[str, Any]:
    """Execute one registered external Python or SQL script and return datasets + provenance."""
    root = Path(base_dir).resolve()
    pmap = dict(params or {})
    run_log = log if log is not None else []
    rel_path = substitute_text(str(source.get("path") or ""), pmap)
    script_path = Path(rel_path) if Path(rel_path).is_absolute() else (root / rel_path)
    if not script_path.exists():
        raise FileNotFoundError(f"External source {source.get('id')!r} script not found: {script_path}")

    stype = str(source.get("type") or "python").lower()
    timeout = int(source.get("timeout_seconds") or 300)
    script_hash = _sha256_file(script_path)
    ran_at = _dt.datetime.now(_dt.timezone.utc).isoformat()
    datasets: dict[str, Any] = {}
    provenance: dict[str, dict[str, Any]] = {}

    if stype == "python":
        cmd = [sys.executable, str(script_path), "--params", json.dumps(pmap)]
        for pk, pv in pmap.items():
            if pv is not None:
                cmd.extend(["--param", f"{pk}={pv}"])
        extra_env = {"BPS_PARAMS_JSON": json.dumps(pmap), "BPS_BASE_DIR": str(root)}
        for pk, pv in pmap.items():
            if pv is not None:
                extra_env[f"BPS_PARAM_{str(pk).upper()}"] = str(pv)
        proc = subprocess.run(
            cmd,
            cwd=str(root),
            env=sanitized_subprocess_env(extra_env),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"External script {script_path.name} failed (exit {proc.returncode}): {(proc.stderr or proc.stdout)[:400]}")
        for out_spec in source.get("outputs") or []:
            ds_name = str(out_spec["name"])
            out_rel = substitute_text(str(out_spec.get("path") or ""), pmap)
            if not out_rel:
                raise ValueError(f"External source {source.get('id')!r} output {ds_name!r} missing path")
            out_path = Path(out_rel) if Path(out_rel).is_absolute() else (root / out_rel)
            if not out_path.exists():
                raise FileNotFoundError(f"External source {source.get('id')!r} did not produce {out_path}")
            df = _load_table(out_path, out_spec.get("format"))
            _validate_output_contract(ds_name, df, out_spec)
            datasets[ds_name] = df
            provenance[ds_name] = {
                "source_id": source.get("id"),
                "type": "python",
                "script_path": str(source.get("path")),
                "script_sha256": script_hash,
                "output_path": str(out_rel),
                "ran_at": ran_at,
                "params": pmap,
                "row_count": int(len(df)),
                "columns": [str(c) for c in df.columns],
                "grain": list(out_spec.get("grain") or []),
            }
            run_log.append(f"[external:{source.get('id')}] published {ds_name!r} ({len(df)} rows)")
    elif stype == "sql":
        import duckdb
        from .pipeline import safety as _safety

        sql_raw = script_path.read_text(encoding="utf-8")
        sql = substitute_text(sql_raw, pmap)
        con = duckdb.connect(":memory:")
        _safety.harden_duckdb_connection(con, root)
        try:
            df = con.execute(sql).df()
        finally:
            con.close()
        outs = source.get("outputs") or [{"name": str(source.get("id") or script_path.stem)}]
        for out_spec in outs:
            ds_name = str(out_spec["name"])
            _validate_output_contract(ds_name, df, out_spec)
            out_rel = substitute_text(str(out_spec.get("path") or ""), pmap)
            if out_rel:
                out_path = Path(out_rel) if Path(out_rel).is_absolute() else (root / out_rel)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                if out_path.suffix.lower() == ".parquet":
                    df.to_parquet(out_path, index=False)
                else:
                    df.to_csv(out_path, index=False)
            datasets[ds_name] = df
            provenance[ds_name] = {
                "source_id": source.get("id"),
                "type": "sql",
                "script_path": str(source.get("path")),
                "script_sha256": script_hash,
                "output_path": out_rel,
                "ran_at": ran_at,
                "params": pmap,
                "row_count": int(len(df)),
                "columns": [str(c) for c in df.columns],
                "grain": list(out_spec.get("grain") or []),
            }
            run_log.append(f"[external:{source.get('id')}] sql published {ds_name!r} ({len(df)} rows)")
    else:
        raise ValueError(f"Unsupported external source type {stype!r}")

    return {"ok": True, "datasets": datasets, "provenance": provenance}


def run_all_external_sources(
    blueprint: dict[str, Any],
    *,
    base_dir: str | Path,
    params: dict[str, Any] | None = None,
    log: list[str] | None = None,
) -> dict[str, Any]:
    sources = normalize_external_sources(blueprint)
    all_ds: dict[str, Any] = {}
    all_prov: dict[str, dict[str, Any]] = {}
    for src in sources:
        res = run_external_source(src, base_dir=base_dir, params=params, log=log)
        all_ds.update(res["datasets"])
        all_prov.update(res["provenance"])
    return {"ok": True, "datasets": all_ds, "provenance": all_prov, "count": len(sources)}
