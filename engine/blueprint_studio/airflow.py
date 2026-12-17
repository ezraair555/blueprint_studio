"""Portable Apache Airflow integration for Blueprint Studio.

Schema: blueprint-studio/airflow/1

Design goals:
- Swappable Airflow server profiles stored in workspace/airflow_profiles.json.
  Switch between Local Docker/Astro, Self-Hosted Linux, AWS MWAA, Google Cloud
  Composer, Astronomer, or corporate Airflow 2.x/3.x servers without editing DAGs.
- Zero hardcoded machine paths or secrets in generated DAGs. Every generated DAG
  resolves its bundle root at runtime via:
      1. BLUEPRINT_STUDIO_BUNDLES_DIR environment variable
      2. Airflow Variable "blueprint_studio_bundles_dir"
      3. Co-located sibling directory <dag_dir>/<bundles_subdir>/<slug>
- Secret-free portable profile export/import (strips raw passwords/tokens and
  preserves env-var references like ${AIRFLOW_TOKEN}).
- Supports three execution backends per blueprint or server profile:
      * python_bundle  — Pure Python (pipeline.py -> build_all.py -> verify)
      * docker         — Containerized execution (Docker / Kubernetes workers)
      * http_studio    — Calls Blueprint Studio Engine REST API
- Supports both Airflow 2.x (/api/v1) and Airflow 3.x (/api/v2) REST APIs.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import os
import re
import shutil
import time
import urllib.parse
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests

from .airflow_graph import (
    FLOW_TEMPLATES,
    TASK_KINDS,
    default_airflow_graph,
    graph_to_mermaid,
    normalize_airflow_graph,
    parse_mermaid_to_graph,
    topological_order,
)
from .model import normalize_blueprint, slugify
from .workflow import prepare_workflow, rebuild_workflow_manifest, redact_secrets

SCHEMA_VERSION = "blueprint-studio/airflow/1"
PROFILES_FILENAME = "airflow_profiles.json"
BUNDLES_DIRNAME = "airflow_bundles"

PROVIDER_PRESETS: list[dict[str, Any]] = [
    {
        "provider": "local",
        "label": "Local Airflow (Docker / Standalone)",
        "base_url": "http://127.0.0.1:8080",
        "api_version": "auto",
        "auth_type": "basic",
        "username": "airflow",
        "password_env": "AIRFLOW_LOCAL_PASSWORD",
        "deploy_mode": "local_dags_dir",
        "dags_dir": "./airflow/dags",
        "bundles_subdir": "blueprint_bundles",
        "execution_mode": "python_bundle",
        "python_bin": "python3",
        "verify_tls": True,
        "notes": "Local Airflow server or Astronomer CLI (astro dev start).",
    },
    {
        "provider": "self_hosted",
        "label": "Self-Hosted Linux / Corporate Airflow",
        "base_url": "https://airflow.corp.internal",
        "api_version": "auto",
        "auth_type": "bearer",
        "token_env": "AIRFLOW_API_TOKEN",
        "deploy_mode": "git_sync",
        "dags_dir": "",
        "bundles_subdir": "blueprint_bundles",
        "execution_mode": "python_bundle",
        "python_bin": "python3",
        "verify_tls": True,
        "notes": "Enterprise Airflow with Git-Sync or shared NFS DAGs folder.",
    },
    {
        "provider": "mwaa",
        "label": "AWS MWAA (Managed Workflows)",
        "base_url": "https://<env-id>.c01.us-east-1.airflow.amazonaws.com",
        "api_version": "v1",
        "auth_type": "bearer",
        "token_env": "MWAA_WEB_TOKEN",
        "deploy_mode": "bundle_zip",
        "dags_dir": "",
        "bundles_subdir": "blueprint_bundles",
        "execution_mode": "python_bundle",
        "python_bin": "python3",
        "verify_tls": True,
        "notes": "Upload portable ZIP contents (dags/ + requirements-airflow.txt) to the MWAA S3 bucket.",
    },
    {
        "provider": "composer",
        "label": "Google Cloud Composer",
        "base_url": "https://<composer-env>.composer.googleusercontent.com",
        "api_version": "auto",
        "auth_type": "bearer",
        "token_env": "COMPOSER_AUTH_TOKEN",
        "deploy_mode": "bundle_zip",
        "dags_dir": "",
        "bundles_subdir": "blueprint_bundles",
        "execution_mode": "python_bundle",
        "python_bin": "python3",
        "verify_tls": True,
        "notes": "Sync dags/ from portable ZIP to gs://<composer-bucket>/dags/.",
    },
    {
        "provider": "astronomer",
        "label": "Astronomer Astro",
        "base_url": "https://<org>.astronomer.run/<deployment-id>",
        "api_version": "auto",
        "auth_type": "bearer",
        "token_env": "ASTRO_DEPLOYMENT_TOKEN",
        "deploy_mode": "git_sync",
        "dags_dir": "",
        "bundles_subdir": "blueprint_bundles",
        "execution_mode": "python_bundle",
        "python_bin": "python3",
        "verify_tls": True,
        "notes": "Drop dags/ into your Astro project repo and run astro deploy.",
    },
]

SCHEDULE_PRESETS: list[dict[str, str]] = [
    {"label": "Monthly — 1st at 06:00", "value": "0 6 1 * *"},
    {"label": "Weekly — Monday at 07:00", "value": "0 7 * * 1"},
    {"label": "Weekdays — Mon-Fri at 07:30", "value": "30 7 * * 1-5"},
    {"label": "Daily — 06:00", "value": "0 6 * * *"},
    {"label": "Quarterly — 1st of Jan/Apr/Jul/Oct", "value": "0 6 1 1,4,7,10 *"},
    {"label": "Manual Only (On-Demand)", "value": "none"},
]

_ENV_REF_RE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sanitize_dag_id(raw: str, fallback: str = "blueprint_report") -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(raw or "").strip().lower()).strip("._-")
    if not s:
        s = fallback
    if not s[0].isalpha():
        s = f"bp_{s}"
    return s[:120]


#: Only these prefixes may supply an Airflow credential from the environment.
#: Without a restriction, a profile naming ``AWS_SECRET_ACCESS_KEY`` or
#: ``FIGMA_TOKEN`` would make the server read that secret and send it as Basic
#: auth to whatever ``base_url`` the same profile supplies.
SECRET_ENV_PREFIXES = ("AIRFLOW_", "MWAA_", "COMPOSER_", "ASTRO_", "BPS_", "BLUEPRINT_STUDIO_")


def _secret_env_allowed(name: str) -> bool:
    key = str(name or "").strip()
    return bool(key) and key.startswith(SECRET_ENV_PREFIXES)


def _resolve_secret(direct_value: str, env_name: str) -> str:
    """Resolve a profile credential.

    A *literal* value is returned as-is. An environment reference is honoured
    only for :data:`SECRET_ENV_PREFIXES`; any other variable name is ignored
    rather than resolved, so a profile cannot exfiltrate unrelated host secrets.
    """
    env_key = str(env_name or "").strip()
    if env_key:
        m = _ENV_REF_RE.match(env_key)
        if m:
            env_key = m.group(1)
        if _secret_env_allowed(env_key):
            val = os.environ.get(env_key, "")
            if val:
                return val
    raw = str(direct_value or "").strip()
    if raw:
        m = _ENV_REF_RE.match(raw)
        if m:
            if not _secret_env_allowed(m.group(1)):
                return ""
            return os.environ.get(m.group(1), "")
        if raw.startswith("env:"):
            ref = raw[4:].strip()
            if not _secret_env_allowed(ref):
                return ""
            return os.environ.get(ref, "")
        return raw
    return ""


def _profiles_path(workspace_dir: Path) -> Path:
    return Path(workspace_dir) / PROFILES_FILENAME


def _bundles_dir(workspace_dir: Path) -> Path:
    d = Path(workspace_dir) / BUNDLES_DIRNAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def normalize_profile(raw: dict[str, Any], *, keep_secrets: bool = True) -> dict[str, Any]:
    pid = slugify(str(raw.get("id") or raw.get("name") or "airflow_server")).replace("-", "_")
    if not pid:
        pid = f"airflow_{int(time.time())}"
    provider = str(raw.get("provider") or "local").strip().lower()
    if provider not in {"local", "self_hosted", "mwaa", "composer", "astronomer", "custom"}:
        provider = "custom"
    api_version = str(raw.get("api_version") or "auto").strip().lower()
    if api_version not in {"auto", "v1", "v2"}:
        api_version = "auto"
    auth_type = str(raw.get("auth_type") or "none").strip().lower()
    if auth_type not in {"none", "basic", "bearer", "airflow3_token"}:
        auth_type = "none"
    deploy_mode = str(raw.get("deploy_mode") or "bundle_zip").strip().lower()
    if deploy_mode not in {"bundle_zip", "local_dags_dir", "git_sync"}:
        deploy_mode = "bundle_zip"
    exec_mode = str(raw.get("execution_mode") or "python_bundle").strip().lower()
    if exec_mode not in {"python_bundle", "docker", "http_studio"}:
        exec_mode = "python_bundle"

    prof: dict[str, Any] = {
        "id": pid,
        "name": str(raw.get("name") or pid).strip() or pid,
        "provider": provider,
        "base_url": str(raw.get("base_url") or "http://127.0.0.1:8080").strip().rstrip("/"),
        "api_version": api_version,
        "auth_type": auth_type,
        "username": str(raw.get("username") or "").strip(),
        "password_env": str(raw.get("password_env") or "").strip(),
        "token_env": str(raw.get("token_env") or "").strip(),
        "verify_tls": bool(raw.get("verify_tls", True)),
        "deploy_mode": deploy_mode,
        "dags_dir": str(raw.get("dags_dir") or "").strip(),
        "bundles_subdir": re.sub(
            r"[^A-Za-z0-9_.-]+", "_", str(raw.get("bundles_subdir") or "blueprint_bundles").strip()
        ) or "blueprint_bundles",
        "execution_mode": exec_mode,
        "python_bin": str(raw.get("python_bin") or "python3").strip() or "python3",
        "docker_image": str(raw.get("docker_image") or "blueprint-studio-runner:latest").strip(),
        "studio_url": str(raw.get("studio_url") or "http://host.docker.internal:8790").strip().rstrip("/"),
        "studio_token_var": str(raw.get("studio_token_var") or "BLUEPRINT_STUDIO_TOKEN").strip(),
        "output_dir_var": str(raw.get("output_dir_var") or "BLUEPRINT_STUDIO_OUTPUT_DIR").strip(),
        "default_queue": str(raw.get("default_queue") or "").strip(),
        "default_pool": str(raw.get("default_pool") or "").strip(),
        "notes": str(raw.get("notes") or "").strip(),
        "updated_at": str(raw.get("updated_at") or _utc_now()),
    }
    if keep_secrets:
        prof["password"] = str(raw.get("password") or "")
        prof["token"] = str(raw.get("token") or "")
    else:
        prof["password"] = ""
        prof["token"] = ""
    return prof


def mask_profile(profile: dict[str, Any]) -> dict[str, Any]:
    out = dict(profile)
    out["has_password"] = bool(profile.get("password")) or bool(_resolve_secret("", profile.get("password_env", "")))
    out["has_token"] = bool(profile.get("token")) or bool(_resolve_secret("", profile.get("token_env", "")))
    out["password"] = ""
    out["token"] = ""
    return out


def _default_profiles_store() -> dict[str, Any]:
    local = normalize_profile(
        {
            "id": "local_airflow",
            "name": "Local Airflow",
            "provider": "local",
            "base_url": "http://127.0.0.1:8080",
            "api_version": "auto",
            "auth_type": "basic",
            "username": "airflow",
            "password_env": "AIRFLOW_LOCAL_PASSWORD",
            "deploy_mode": "bundle_zip",
            "dags_dir": "",
            "bundles_subdir": "blueprint_bundles",
            "execution_mode": "python_bundle",
            "python_bin": "python3",
            "notes": "Default portable profile. Switch or add MWAA / Composer / Astronomer / Self-Hosted anytime.",
        }
    )
    return {
        "schema": SCHEMA_VERSION,
        "active_profile_id": local["id"],
        "profiles": [local],
        "updated_at": _utc_now(),
    }


def load_profiles_store(workspace_dir: Path) -> dict[str, Any]:
    p = _profiles_path(workspace_dir)
    if not p.exists():
        return _default_profiles_store()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return _default_profiles_store()
    profiles = [normalize_profile(item) for item in (raw.get("profiles") or []) if isinstance(item, dict)]
    if not profiles:
        return _default_profiles_store()
    active_id = str(raw.get("active_profile_id") or "")
    if not any(pr["id"] == active_id for pr in profiles):
        active_id = profiles[0]["id"]
    return {
        "schema": SCHEMA_VERSION,
        "active_profile_id": active_id,
        "profiles": profiles,
        "updated_at": str(raw.get("updated_at") or _utc_now()),
    }


def save_profiles_store(workspace_dir: Path, store: dict[str, Any]) -> dict[str, Any]:
    p = _profiles_path(workspace_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    clean = {
        "schema": SCHEMA_VERSION,
        "active_profile_id": str(store.get("active_profile_id") or ""),
        "profiles": [normalize_profile(pr) for pr in (store.get("profiles") or [])],
        "updated_at": _utc_now(),
    }
    if clean["profiles"] and not any(pr["id"] == clean["active_profile_id"] for pr in clean["profiles"]):
        clean["active_profile_id"] = clean["profiles"][0]["id"]
    p.write_text(json.dumps(clean, indent=2), encoding="utf-8")
    return clean


def list_profiles(workspace_dir: Path) -> dict[str, Any]:
    store = load_profiles_store(workspace_dir)
    return {
        "ok": True,
        "schema": SCHEMA_VERSION,
        "active_profile_id": store["active_profile_id"],
        "profiles": [mask_profile(pr) for pr in store["profiles"]],
        "presets": PROVIDER_PRESETS,
        "schedule_presets": SCHEDULE_PRESETS,
        "flow_templates": list(FLOW_TEMPLATES.values()),
        "task_kinds": TASK_KINDS,
    }


def get_profile(workspace_dir: Path, profile_id: str | None = None) -> dict[str, Any]:
    store = load_profiles_store(workspace_dir)
    pid = str(profile_id or store["active_profile_id"] or "").strip()
    for pr in store["profiles"]:
        if pr["id"] == pid:
            return pr
    return store["profiles"][0]


def upsert_profile(workspace_dir: Path, payload: dict[str, Any], *, set_active: bool = False) -> dict[str, Any]:
    store = load_profiles_store(workspace_dir)
    existing_map = {pr["id"]: pr for pr in store["profiles"]}
    incoming = dict(payload or {})
    pid_guess = slugify(str(incoming.get("id") or incoming.get("name") or "")).replace("-", "_")
    prev = existing_map.get(pid_guess)
    if prev is not None:
        if not incoming.get("password") and not incoming.get("clear_password"):
            incoming["password"] = prev.get("password", "")
        if not incoming.get("token") and not incoming.get("clear_token"):
            incoming["token"] = prev.get("token", "")
    norm = normalize_profile(incoming)
    norm["updated_at"] = _utc_now()

    updated = False
    new_list: list[dict[str, Any]] = []
    for pr in store["profiles"]:
        if pr["id"] == norm["id"]:
            new_list.append(norm)
            updated = True
        else:
            new_list.append(pr)
    if not updated:
        new_list.append(norm)
    store["profiles"] = new_list
    if set_active or not store.get("active_profile_id"):
        store["active_profile_id"] = norm["id"]
    saved = save_profiles_store(workspace_dir, store)
    return {
        "ok": True,
        "profile": mask_profile(norm),
        "active_profile_id": saved["active_profile_id"],
        "profiles": [mask_profile(pr) for pr in saved["profiles"]],
    }


def set_active_profile(workspace_dir: Path, profile_id: str) -> dict[str, Any]:
    store = load_profiles_store(workspace_dir)
    pid = str(profile_id or "").strip()
    if not any(pr["id"] == pid for pr in store["profiles"]):
        raise KeyError(f"Unknown Airflow profile: {pid}")
    store["active_profile_id"] = pid
    saved = save_profiles_store(workspace_dir, store)
    return {
        "ok": True,
        "active_profile_id": saved["active_profile_id"],
        "profiles": [mask_profile(pr) for pr in saved["profiles"]],
    }


def delete_profile(workspace_dir: Path, profile_id: str) -> dict[str, Any]:
    store = load_profiles_store(workspace_dir)
    pid = str(profile_id or "").strip()
    remaining = [pr for pr in store["profiles"] if pr["id"] != pid]
    if not remaining:
        raise ValueError("Cannot delete the last remaining Airflow server profile.")
    store["profiles"] = remaining
    if store["active_profile_id"] == pid:
        store["active_profile_id"] = remaining[0]["id"]
    saved = save_profiles_store(workspace_dir, store)
    return {
        "ok": True,
        "active_profile_id": saved["active_profile_id"],
        "profiles": [mask_profile(pr) for pr in saved["profiles"]],
    }


def export_profiles_portable(workspace_dir: Path) -> dict[str, Any]:
    """Export all server profiles with zero raw secrets so teams/servers can swap cleanly."""
    store = load_profiles_store(workspace_dir)
    clean_profiles = []
    for pr in store["profiles"]:
        c = normalize_profile(pr, keep_secrets=False)
        c.pop("password", None)
        c.pop("token", None)
        clean_profiles.append(c)
    return {
        "schema": SCHEMA_VERSION,
        "portable": True,
        "secrets_stripped": True,
        "exported_at": _utc_now(),
        "active_profile_id": store["active_profile_id"],
        "profiles": clean_profiles,
    }


def import_profiles_portable(workspace_dir: Path, payload: dict[str, Any], *, replace: bool = False) -> dict[str, Any]:
    raw_list = payload.get("profiles") if isinstance(payload, dict) else None
    if not isinstance(raw_list, list) or not raw_list:
        raise ValueError("Import payload must contain a non-empty 'profiles' array.")
    store = _default_profiles_store() if replace else load_profiles_store(workspace_dir)
    by_id = {} if replace else {pr["id"]: pr for pr in store["profiles"]}
    imported_ids: list[str] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        norm = normalize_profile(item, keep_secrets=False)
        prev = by_id.get(norm["id"])
        if prev:
            norm["password"] = prev.get("password", "")
            norm["token"] = prev.get("token", "")
        by_id[norm["id"]] = norm
        imported_ids.append(norm["id"])
    if not by_id:
        raise ValueError("No valid Airflow profiles found in import payload.")
    store["profiles"] = list(by_id.values())
    req_active = str(payload.get("active_profile_id") or "")
    if req_active and req_active in by_id:
        store["active_profile_id"] = req_active
    elif store["active_profile_id"] not in by_id:
        store["active_profile_id"] = store["profiles"][0]["id"]
    saved = save_profiles_store(workspace_dir, store)
    return {
        "ok": True,
        "imported": len(imported_ids),
        "active_profile_id": saved["active_profile_id"],
        "profiles": [mask_profile(pr) for pr in saved["profiles"]],
    }


# ---------------------------------------------------------------------------
# Blueprint Automation Config
# ---------------------------------------------------------------------------

def default_airflow_config(blueprint: dict[str, Any], *, project_id: str | None = None) -> dict[str, Any]:
    bp = normalize_blueprint(blueprint)
    slug = slugify(project_id or bp.get("name") or "blueprint_report").replace("-", "_")
    existing = bp.get("airflow") if isinstance(bp.get("airflow"), dict) else {}

    param_mappings: dict[str, str] = {}
    raw_map = existing.get("param_mappings") if isinstance(existing.get("param_mappings"), dict) else {}
    for p in (bp.get("params") or []):
        pname = str(p.get("name") or "").strip()
        if not pname:
            continue
        if pname in raw_map:
            param_mappings[pname] = str(raw_map[pname])
        elif pname == "report_period":
            param_mappings[pname] = "{{ ds[:7] }}"
        elif pname == "as_of_date":
            param_mappings[pname] = "{{ ds }}"
        else:
            param_mappings[pname] = str(p.get("default") if p.get("default") is not None else "")
    for k, v in raw_map.items():
        if k not in param_mappings and str(k).strip():
            param_mappings[str(k).strip()] = str(v)

    formats = [
        str(f).strip().lower()
        for f in (existing.get("formats") or ["pdf", "pptx"])
        if str(f).strip().lower() in {"pdf", "pptx", "docx", "xlsx", "html", "md"}
    ] or ["pdf", "pptx"]

    exec_mode = str(existing.get("execution_mode") or "inherit").strip().lower()
    if exec_mode not in {"inherit", "python_bundle", "docker", "http_studio"}:
        exec_mode = "inherit"

    ai_mode = str(existing.get("ai_mode") or "reuse").strip().lower()
    if ai_mode not in {"reuse", "require", "skip"}:
        ai_mode = "reuse"

    tags = existing.get("tags")
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    elif not isinstance(tags, list) or not tags:
        tags = ["blueprint-studio", slug]
    else:
        tags = [str(t).strip() for t in tags if str(t).strip()]

    graph = normalize_airflow_graph(existing.get("graph") if isinstance(existing.get("graph"), dict) else default_airflow_graph())
    return {
        "dag_id": sanitize_dag_id(str(existing.get("dag_id") or f"bp_{slug}")),
        "project_id": slug,
        "blueprint_name": str(bp.get("name") or slug),
        "schedule": str(existing.get("schedule") if existing.get("schedule") is not None else "0 6 1 * *").strip(),
        "timezone": str(existing.get("timezone") or "America/New_York").strip() or "America/New_York",
        "owner": str(existing.get("owner") or "blueprint_studio").strip() or "blueprint_studio",
        "tags": tags,
        "retries": max(0, min(10, int(existing.get("retries", 1)))),
        "retry_delay_minutes": max(1, min(120, int(existing.get("retry_delay_minutes", 5)))),
        "catchup": bool(existing.get("catchup", False)),
        "max_active_runs": max(1, min(16, int(existing.get("max_active_runs", 1)))),
        "email_on_failure": bool(existing.get("email_on_failure", False)),
        "alert_emails": [str(e).strip() for e in (existing.get("alert_emails") or []) if str(e).strip()],
        "execution_mode": exec_mode,
        "formats": formats,
        "ai_mode": ai_mode,
        "param_mappings": param_mappings,
        "graph": graph,
        "mermaid": graph_to_mermaid(graph),
        "description": str(existing.get("description") or f"Automated Blueprint Studio pipeline & build for {bp.get('name') or slug}."),
    }


def merge_airflow_config(blueprint: dict[str, Any], patch: dict[str, Any] | None = None, *, project_id: str | None = None) -> dict[str, Any]:
    merged_bp = copy.deepcopy(blueprint)
    base = default_airflow_config(merged_bp, project_id=project_id)
    if isinstance(patch, dict):
        for k, v in patch.items():
            if v is not None:
                base[k] = v
    merged_bp["airflow"] = base
    return default_airflow_config(merged_bp, project_id=project_id)


# ---------------------------------------------------------------------------
# Portable DAG Code Generator
# ---------------------------------------------------------------------------

def generate_airflow_variables(config: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    dag_id = config["dag_id"]
    return {
        "blueprint_studio_bundles_dir": "",
        "blueprint_studio_output_dir": "",
        f"blueprint_studio_{dag_id}_config": {
            "project_id": config["project_id"],
            "formats": config["formats"],
            "ai_mode": config["ai_mode"],
            "param_mappings": config["param_mappings"],
            "studio_url": profile.get("studio_url") or "",
            "docker_image": profile.get("docker_image") or "",
        },
    }


def generate_dag_code(
    blueprint: dict[str, Any],
    profile: dict[str, Any],
    config_patch: dict[str, Any] | None = None,
    *,
    project_id: str | None = None,
    is_workbench: bool = False,
) -> dict[str, Any]:
    """Generate a portable, AST-verified Airflow 2.x/3.x compatible Python DAG."""
    cfg = merge_airflow_config(blueprint, config_patch, project_id=project_id)
    eff_exec_mode = profile.get("execution_mode", "python_bundle") if cfg["execution_mode"] == "inherit" else cfg["execution_mode"]
    bundles_subdir = profile.get("bundles_subdir") or "blueprint_bundles"
    python_bin = profile.get("python_bin") or "python3"
    docker_image = profile.get("docker_image") or "blueprint-studio-runner:latest"
    studio_url_default = profile.get("studio_url") or "http://127.0.0.1:8790"
    studio_token_var = profile.get("studio_token_var") or "BLUEPRINT_STUDIO_TOKEN"
    output_dir_var = profile.get("output_dir_var") or "BLUEPRINT_STUDIO_OUTPUT_DIR"
    default_queue = profile.get("default_queue") or ""
    default_pool = profile.get("default_pool") or ""

    sched_raw = cfg["schedule"]
    if sched_raw and sched_raw.lower() != "none":
        valid_presets = {"@once", "@hourly", "@daily", "@weekly", "@monthly", "@quarterly", "@yearly", "@annually"}
        if sched_raw not in valid_presets:
            fields = sched_raw.split()
            if len(fields) != 5 or any(not re.match(r"^[0-9*/,-]+$", f) for f in fields):
                raise ValueError(f"Invalid Airflow cron schedule {sched_raw!r}: expected 5-field cron or preset")
    schedule_literal = "None" if (not sched_raw or sched_raw.lower() == "none") else json.dumps(sched_raw)

    dag_id = cfg["dag_id"]
    slug = cfg["project_id"]
    formats_lit = json.dumps(cfg["formats"])
    graph = normalize_airflow_graph(cfg.get("graph"))
    topo_ids = topological_order(graph)
    graph_lit = json.dumps(redact_secrets(graph), indent=4)
    topo_lit = json.dumps(topo_ids)
    mermaid_text = graph_to_mermaid(graph)

    op_lines = []
    for node in graph["nodes"]:
        nid = node["id"]
        op_lines.append(
            f'        tasks[{json.dumps(nid)}] = PythonOperator(task_id={json.dumps(nid)}, '
            f'python_callable=make_task_callable({json.dumps(nid)}))'
        )
    edge_lines = []
    for edge in graph["edges"]:
        edge_lines.append(
            f'        tasks[{json.dumps(edge["from"])}] >> tasks[{json.dumps(edge["to"])}]'
        )
    dag_ops_block = "\n".join(op_lines)
    dag_edges_block = "\n".join(edge_lines) if edge_lines else "        pass"
    param_map_lit = json.dumps(cfg["param_mappings"], indent=4)
    tags_lit = json.dumps(cfg["tags"])
    emails_lit = json.dumps(cfg["alert_emails"])
    desc_lit = json.dumps(cfg["description"])
    owner_lit = json.dumps(cfg["owner"])
    tz_lit = json.dumps(cfg["timezone"])

    extra_task_kwargs = []
    if default_queue:
        extra_task_kwargs.append(f'        "queue": {json.dumps(default_queue)},')
    if default_pool:
        extra_task_kwargs.append(f'        "pool": {json.dumps(default_pool)},')
    extra_kw_block = ("\n".join(extra_task_kwargs) + "\n") if extra_task_kwargs else ""

    code = f'''"""Auto-generated portable Apache Airflow DAG for Blueprint Studio.

DAG ID         : {dag_id}
Project        : {slug}
Execution Mode : {eff_exec_mode}
Schema         : {SCHEMA_VERSION}

Portability contract:
- Zero hardcoded host paths or credentials.
- Bundle directory resolves in order:
    1. Environment variable BLUEPRINT_STUDIO_BUNDLES_DIR / <project_slug>
    2. Airflow Variable "blueprint_studio_bundles_dir" / <project_slug>
    3. Sibling folder <this_dag_dir>/{bundles_subdir}/{slug}
- Compatible with Apache Airflow 2.6+ and Airflow 3.0+ (auto-imports operators).
- Can also be dry-run directly in plain Python without Airflow:
      python {dag_id}.py --local --param report_period=2026-12
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

DAG_ID = {json.dumps(dag_id)}
PROJECT_SLUG = {json.dumps(slug)}
BUNDLES_SUBDIR = {json.dumps(bundles_subdir)}
EXECUTION_MODE = {json.dumps(eff_exec_mode)}
IS_WORKBENCH = {repr(bool(is_workbench))}
DEFAULT_FORMATS = {formats_lit}
AI_MODE = {json.dumps(cfg["ai_mode"])}
PYTHON_BIN_DEFAULT = {json.dumps(python_bin)}
DOCKER_IMAGE_DEFAULT = {json.dumps(docker_image)}
STUDIO_URL_DEFAULT = {json.dumps(studio_url_default)}
STUDIO_TOKEN_VAR = {json.dumps(studio_token_var)}
OUTPUT_DIR_VAR = {json.dumps(output_dir_var)}
DEFAULT_PARAM_MAPPINGS: dict[str, str] = {param_map_lit}


def _get_var(name: str, default: str = "") -> str:
    env_val = os.environ.get(name) or os.environ.get(name.upper())
    if env_val:
        return env_val
    try:
        from airflow.models import Variable  # type: ignore

        val = Variable.get(name, default_var=default)
        return str(val) if val is not None else default
    except Exception:
        return default


def resolve_bundle_dir() -> Path:
    """Locate the portable blueprint bundle without hardcoded host paths."""
    override = _get_var("blueprint_studio_bundles_dir", "") or os.environ.get("BLUEPRINT_STUDIO_BUNDLES_DIR", "")
    if override:
        cand = Path(override) / PROJECT_SLUG
        if cand.exists():
            return cand
        if (Path(override) / "blueprint.json").exists():
            return Path(override)
    sibling = Path(__file__).resolve().parent / BUNDLES_SUBDIR / PROJECT_SLUG
    if sibling.exists():
        return sibling
    here = Path(__file__).resolve().parent
    if (here / "blueprint.json").exists():
        return here
    raise FileNotFoundError(
        f"Portable Blueprint bundle not found for {{PROJECT_SLUG!r}}. "
        f"Expected at {{sibling}} or via BLUEPRINT_STUDIO_BUNDLES_DIR."
    )


def _prev_month(ds: str) -> str:
    d = datetime.strptime(ds[:10], "%Y-%m-%d").date()
    first = d.replace(day=1)
    prev = first - timedelta(days=1)
    return f"{{prev.year:04d}}-{{prev.month:02d}}"


def _month_end(ds: str) -> str:
    import calendar
    d = datetime.strptime(ds[:10], "%Y-%m-%d").date()
    last_day = calendar.monthrange(d.year, d.month)[1]
    return f"{{d.year:04d}}-{{d.month:02d}}-{{last_day:02d}}"


def _expand_macros(raw: str, ds: str) -> str:
    val = str(raw)
    pm = _prev_month(ds)
    me = _month_end(ds)
    val = val.replace("{{{{ prev_month }}}}", pm).replace("{{{{prev_month}}}}", pm)
    val = val.replace("{{{{ month_end }}}}", me).replace("{{{{month_end}}}}", me)
    val = val.replace("{{{{ ds[:7] }}}}", ds[:7]).replace("{{{{ds[:7]}}}}", ds[:7])
    val = val.replace("{{{{ ds }}}}", ds).replace("{{{{ds}}}}", ds)
    val = val.replace("{{{{ today }}}}", ds).replace("{{{{today}}}}", ds)
    return val


def task_resolve_params(**context: Any) -> dict[str, Any]:
    """Merge blueprint defaults, Airflow logical date macros, context[params], and dag_run.conf overrides."""
    ds = str(context.get("ds") or datetime.utcnow().strftime("%Y-%m-%d"))
    dag_run = context.get("dag_run")
    conf = (getattr(dag_run, "conf", None) or {{}}) if dag_run is not None else (context.get("conf") or {{}})
    ctx_params = context.get("params") if isinstance(context.get("params"), dict) else {{}}

    params: dict[str, Any] = {{}}
    for k, v in DEFAULT_PARAM_MAPPINGS.items():
        params[k] = _expand_macros(v, ds)

    nested_ctx = ctx_params.get("params") if isinstance(ctx_params.get("params"), dict) else {{}}
    for src_map in (nested_ctx, conf.get("params") if isinstance(conf.get("params"), dict) else {{}}):
        for k, v in src_map.items():
            if v is None:
                continue
            sval = str(v)
            params[str(k)] = _expand_macros(sval, ds) if ("{{{{" in sval and "}}}}" in sval) else v

    formats = (
        conf.get("formats")
        if isinstance(conf.get("formats"), list) and conf.get("formats")
        else (ctx_params.get("formats") if isinstance(ctx_params.get("formats"), list) and ctx_params.get("formats") else list(DEFAULT_FORMATS))
    )
    return {{
        "ds": ds,
        "params": params,
        "formats": [str(f).strip().lower() for f in formats if str(f).strip()],
        "ai_mode": str(conf.get("ai_mode") or ctx_params.get("ai_mode") or AI_MODE),
    }}


_SAFE_ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP", "VIRTUAL_ENV", "PYTHONPATH")


def _run_subprocess(cmd: list[str], cwd: Path, env_extra: dict[str, str] | None = None, timeout: int = 600) -> str:
    env = {{k: v for k, v in os.environ.items() if k in _SAFE_ENV_KEYS or k.startswith(("BPS_", "BLUEPRINT_STUDIO_"))}}
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({{proc.returncode}}): {{' '.join(cmd)}}\\n"
            f"STDOUT:\\n{{proc.stdout[-2000:]}}\\nSTDERR:\\n{{proc.stderr[-2000:]}}"
        )
    return proc.stdout


def _effective_payload(context: dict[str, Any]) -> dict[str, Any]:
    ti = context.get("ti")
    if ti is not None:
        pulled = ti.xcom_pull(task_ids="resolve_params")
        if isinstance(pulled, dict):
            return pulled
    return task_resolve_params(**context)


def task_run_data_pipeline(**context: Any) -> dict[str, Any]:
    """Execute pipeline.py (DuckDB + pandas ELT) with resolved report parameters."""
    payload = _effective_payload(context)
    params = payload["params"]

    if EXECUTION_MODE == "http_studio":
        return {{"skipped": True, "reason": "Delegated to Blueprint Studio API in build_documents"}}

    bundle_dir = resolve_bundle_dir()
    bp_file = bundle_dir / "blueprint.json"
    bp_data = json.loads(bp_file.read_text(encoding="utf-8")) if bp_file.exists() else {{}}
    cache_dir = bundle_dir / ".pipeline_cache"
    if cache_dir.exists():
        shutil.rmtree(cache_dir, ignore_errors=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    ext_count = 0
    if bp_data.get("external_sources") or bp_data.get("externalSources"):
        if str(bundle_dir) not in sys.path:
            sys.path.insert(0, str(bundle_dir))
        from blueprint_studio.external_sources import run_all_external_sources
        ext_res = run_all_external_sources(bp_data, base_dir=bundle_dir, params=params)
        for ds_name, df in (ext_res.get("datasets") or {{}}).items():
            df.to_parquet(cache_dir / f"{{ds_name}}.parquet", index=False)
            ext_count += 1

    pipe_script = bundle_dir / "pipeline.py"
    has_pipe_nodes = bool((bp_data.get("pipeline") or {{}}).get("nodes"))
    if not pipe_script.exists():
        if has_pipe_nodes:
            raise FileNotFoundError(f"Blueprint defines pipeline nodes but pipeline.py is missing in {{bundle_dir}}")
        return {{"ok": True, "external_datasets": ext_count, "skipped": ext_count == 0}}

    pipe_src = pipe_script.read_text(encoding="utf-8", errors="ignore")
    if "--params" in pipe_src:
        param_args = ["--params", json.dumps(params)]
    else:
        param_args = []
        for pk, pv in params.items():
            flag = "--" + str(pk).replace("_", "-")
            if flag in pipe_src:
                param_args += [flag, str(pv)]

    py_bin = _get_var("blueprint_studio_python_bin", "") or sys.executable or PYTHON_BIN_DEFAULT
    if EXECUTION_MODE == "docker":
        image = _get_var("blueprint_studio_docker_image", DOCKER_IMAGE_DEFAULT)
        cmd = [
            "docker", "run", "--rm",
            "-v", f"{{bundle_dir}}:/work",
            "-w", "/work",
            image, "python3", "pipeline.py", *param_args,
        ]
        out = _run_subprocess(cmd, cwd=bundle_dir)
        return {{"ok": True, "mode": "docker", "stdout": out[-1000:]}}

    cmd = [py_bin, str(pipe_script), *param_args]
    out = _run_subprocess(cmd, cwd=bundle_dir)
    return {{"ok": True, "mode": "python_bundle", "stdout": out[-1000:]}}


def task_prepare_ai_text(**context: Any) -> dict[str, Any]:
    """Audit or skip AI text-box answers deterministically before document build."""
    payload = _effective_payload(context)
    ai_mode = payload.get("ai_mode", AI_MODE)
    if ai_mode == "skip" or EXECUTION_MODE == "http_studio":
        return {{"ok": True, "ai_mode": ai_mode, "applied": False}}

    bundle_dir = resolve_bundle_dir()
    prompts_file = bundle_dir / "ai_prompts.json"
    answers_file = bundle_dir / "ai_answers.json"
    if not prompts_file.exists():
        return {{"ok": True, "ai_mode": ai_mode, "applied": False, "note": "No AI text boxes"}}

    prompts_data = json.loads(prompts_file.read_text(encoding="utf-8"))
    prompt_count = len(prompts_data.get("prompts") or [])
    if prompt_count == 0:
        return {{"ok": True, "ai_mode": ai_mode, "applied": False, "note": "Zero AI prompts"}}

    if not answers_file.exists():
        if ai_mode == "require":
            raise FileNotFoundError(
                f"ai_mode='require' but {{answers_file}} is missing ({{prompt_count}} AI prompts need answers)."
            )
        return {{"ok": True, "ai_mode": ai_mode, "applied": False, "note": "No ai_answers.json; using fallback/existing copy"}}

    return {{"ok": True, "ai_mode": ai_mode, "applied": True, "answers_path": str(answers_file)}}


def task_build_documents(**context: Any) -> dict[str, Any]:
    """Compile PDF/PPTX/DOCX/XLSX/HTML deliverables via Python bundle, Docker, or Studio HTTP API."""
    payload = _effective_payload(context)
    params = payload["params"]
    formats = payload["formats"]

    if EXECUTION_MODE == "http_studio":
        studio_url = (_get_var("blueprint_studio_url", STUDIO_URL_DEFAULT) or STUDIO_URL_DEFAULT).rstrip("/")
        token = _get_var(STUDIO_TOKEN_VAR, "")
        endpoint = "/api/workbench/build" if IS_WORKBENCH else "/api/build"
        body = (
            {{"projectId": PROJECT_SLUG, "formats": formats, "params": params}}
            if IS_WORKBENCH
            else {{"blueprint": json.loads((resolve_bundle_dir() / "blueprint.json").read_text(encoding="utf-8")), "formats": formats, "params": params}}
        )
        headers = {{"Content-Type": "application/json"}}
        if token:
            headers["Authorization"] = f"Bearer {{token}}"
        req = urllib.request.Request(studio_url + endpoint, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=300) as resp:
            return json.loads(resp.read().decode("utf-8"))

    bundle_dir = resolve_bundle_dir()
    build_script = bundle_dir / "build_all.py"
    py_bin = _get_var("blueprint_studio_python_bin", "") or sys.executable or PYTHON_BIN_DEFAULT

    if EXECUTION_MODE == "docker":
        image = _get_var("blueprint_studio_docker_image", DOCKER_IMAGE_DEFAULT)
        cmd = [
            "docker", "run", "--rm",
            "-v", f"{{bundle_dir}}:/work",
            "-w", "/work",
            image, "python3", "build_all.py", "--params", json.dumps(params), "--formats", ",".join(formats),
        ]
        out = _run_subprocess(cmd, cwd=bundle_dir)
        return {{"ok": True, "mode": "docker", "stdout": out[-1000:]}}

    if build_script.exists():
        cmd = [py_bin, str(build_script), "--params", json.dumps(params)]
        if formats:
            cmd += ["--formats", ",".join(formats)]
        answers_file = bundle_dir / "ai_answers.json"
        if answers_file.exists():
            cmd += ["--ai-answers", str(answers_file)]
        cache_dir = bundle_dir / ".pipeline_cache"
        if cache_dir.exists() and any(cache_dir.iterdir()):
            cmd += ["--skip-pipeline", "--datasets-dir", str(cache_dir)]
        out = _run_subprocess(cmd, cwd=bundle_dir)
        return {{"ok": True, "mode": "python_bundle", "stdout": out[-1000:]}}

    raise FileNotFoundError(f"build_all.py not found in {{bundle_dir}}")


def task_verify_and_publish(**context: Any) -> dict[str, Any]:
    """Verify built outputs and optionally publish to BLUEPRINT_STUDIO_OUTPUT_DIR."""
    payload = _effective_payload(context)
    ds = payload["ds"]
    if EXECUTION_MODE == "http_studio":
        return {{"ok": True, "mode": "http_studio", "ds": ds}}

    bundle_dir = resolve_bundle_dir()
    out_dir = bundle_dir / "output"
    artifacts = sorted(str(p.relative_to(bundle_dir)) for p in out_dir.rglob("*") if p.is_file()) if out_dir.exists() else []

    publish_root = _get_var(OUTPUT_DIR_VAR, "") or _get_var("blueprint_studio_output_dir", "")
    published_to: list[str] = []
    if not artifacts:
        raise RuntimeError(f"verify_and_publish failed: zero artifacts produced in {{out_dir}}")

    if publish_root and out_dir.exists():
        dest = Path(publish_root) / PROJECT_SLUG / ds
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True, exist_ok=True)
        for src_file in out_dir.rglob("*"):
            if src_file.is_file():
                target = dest / src_file.relative_to(out_dir)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, target)
                published_to.append(str(target))

    return {{
        "ok": True,
        "ds": ds,
        "artifacts": artifacts,
        "published_to": published_to,
    }}


TASK_GRAPH: dict[str, Any] = {graph_lit}
TOPOLOGICAL_ORDER: list[str] = {topo_lit}
_NODES_BY_ID: dict[str, dict[str, Any]] = {{n["id"]: n for n in TASK_GRAPH.get("nodes") or []}}


def execute_graph_task(task_id: str, **context: Any) -> dict[str, Any]:
    """Dispatch any task card from the canonical Blueprint Studio Airflow graph."""
    node = _NODES_BY_ID.get(task_id) or {{"id": task_id, "kind": "python", "config": {{}}}}
    kind = str(node.get("kind") or "python").lower()
    tcfg = node.get("config") or {{}}

    if kind == "params":
        return task_resolve_params(**context)
    if kind == "pipeline":
        return task_run_data_pipeline(**context)
    if kind == "ai_text":
        return task_prepare_ai_text(**context)
    if kind == "build":
        card_formats = [str(f).lower() for f in (tcfg.get("formats") or []) if str(f).strip()]
        if card_formats:
            sub_ctx = dict(context)
            conf = dict(sub_ctx.get("conf") or {{}})
            conf["formats"] = card_formats
            sub_ctx["conf"] = conf
            ti = sub_ctx.get("ti")
            if ti is not None:
                pulled = ti.xcom_pull(task_ids="resolve_params")
                if isinstance(pulled, dict):
                    conf.setdefault("params", pulled.get("params") or {{}})
                    sub_ctx["ti"] = None
            return task_build_documents(**sub_ctx)
        return task_build_documents(**context)
    if kind == "publish":
        return task_verify_and_publish(**context)
    if kind == "sensor":
        import time as _time
        rel = str(tcfg.get("path") or "").strip()
        if not rel:
            raise ValueError(f"Sensor '{{task_id}}' requires config.path")
        bundle_dir = resolve_bundle_dir()
        target = Path(rel) if Path(rel).is_absolute() else (bundle_dir / rel)
        timeout_s = max(0.0, float(tcfg.get("timeout_seconds") or 0.0))
        poke_s = max(0.05, float(tcfg.get("poke_interval") or 1.0))
        deadline = _time.monotonic() + timeout_s
        while not target.exists():
            if _time.monotonic() >= deadline:
                raise FileNotFoundError(f"Sensor '{{task_id}}' timed out waiting for: {{target}}")
            _time.sleep(min(poke_s, max(0.05, deadline - _time.monotonic())))
        max_age_h = tcfg.get("max_age_hours")
        if max_age_h is not None:
            age_h = (_time.time() - target.stat().st_mtime) / 3600.0
            if age_h > float(max_age_h):
                raise RuntimeError(f"Sensor '{{task_id}}' target {{target}} is stale ({{age_h:.2f}}h > {{max_age_h}}h)")
        return {{"ok": True, "kind": "sensor", "path": str(target), "exists": True}}
    if kind == "branch":
        cond = str(tcfg.get("condition") or "").strip()
        if not cond:
            raise ValueError(f"Branch task '{{task_id}}' requires a non-empty config.condition expression")
        payload = _effective_payload(context)
        eval_ns = {{"params": payload.get("params") or {{}}, "ds": payload.get("ds"), "formats": payload.get("formats") or []}}
        def _safe_eval_expr(expr: str, env: dict[str, Any]) -> Any:
            import ast as _ast
            import operator as _op

            _BINOPS = {{
                _ast.Add: _op.add, _ast.Sub: _op.sub, _ast.Mult: _op.mul,
                _ast.Div: _op.truediv, _ast.FloorDiv: _op.floordiv, _ast.Mod: _op.mod,
            }}
            _UNARY = {{_ast.Not: _op.not_, _ast.UAdd: _op.pos, _ast.USub: _op.neg}}
            _CMP = {{
                _ast.Eq: _op.eq, _ast.NotEq: _op.ne, _ast.Lt: _op.lt, _ast.LtE: _op.le,
                _ast.Gt: _op.gt, _ast.GtE: _op.ge,
                _ast.In: lambda a, b: a in b, _ast.NotIn: lambda a, b: a not in b,
                _ast.Is: _op.is_, _ast.IsNot: _op.is_not,
            }}
            _SAFE_FUNCS = {{"len": len, "int": int, "float": float, "str": str, "bool": bool, "abs": abs, "min": min, "max": max}}
            tree = _ast.parse(expr, mode="eval")

            def _visit(node: _ast.AST) -> Any:
                if isinstance(node, _ast.Expression):
                    return _visit(node.body)
                if isinstance(node, _ast.Constant):
                    return node.value
                if isinstance(node, _ast.Name):
                    if node.id in env:
                        return env[node.id]
                    if node.id in _SAFE_FUNCS:
                        return _SAFE_FUNCS[node.id]
                    raise ValueError(f"Unknown identifier in branch condition: {{node.id!r}}")
                if isinstance(node, _ast.BoolOp):
                    if isinstance(node.op, _ast.And):
                        res: Any = True
                        for v in node.values:
                            res = _visit(v)
                            if not res:
                                return res
                        return res
                    if isinstance(node.op, _ast.Or):
                        res = False
                        for v in node.values:
                            res = _visit(v)
                            if res:
                                return res
                        return res
                if isinstance(node, _ast.UnaryOp) and type(node.op) in _UNARY:
                    return _UNARY[type(node.op)](_visit(node.operand))
                if isinstance(node, _ast.BinOp) and type(node.op) in _BINOPS:
                    return _BINOPS[type(node.op)](_visit(node.left), _visit(node.right))
                if isinstance(node, _ast.Compare):
                    left = _visit(node.left)
                    for op, comp in zip(node.ops, node.comparators):
                        if type(op) not in _CMP:
                            raise ValueError(f"Unsupported operator in branch condition: {{type(op).__name__}}")
                        right = _visit(comp)
                        if not _CMP[type(op)](left, right):
                            return False
                        left = right
                    return True
                if isinstance(node, _ast.Subscript):
                    return _visit(node.value)[_visit(node.slice)]
                if isinstance(node, _ast.List):
                    return [_visit(e) for e in node.elts]
                if isinstance(node, _ast.Tuple):
                    return tuple(_visit(e) for e in node.elts)
                if isinstance(node, _ast.Set):
                    return {{_visit(e) for e in node.elts}}
                if isinstance(node, _ast.Dict):
                    return {{_visit(k): _visit(v) for k, v in zip(node.keys, node.values)}}
                if isinstance(node, _ast.Call):
                    if isinstance(node.func, _ast.Name) and node.func.id in _SAFE_FUNCS:
                        return _SAFE_FUNCS[node.func.id](*[_visit(a) for a in node.args])
                    if isinstance(node.func, _ast.Attribute) and node.func.attr in ("get", "lower", "upper", "strip", "startswith", "endswith"):
                        return getattr(_visit(node.func.value), node.func.attr)(*[_visit(a) for a in node.args])
                    raise ValueError("Unsupported function call in branch condition")
                raise ValueError(f"Unsupported syntax in branch condition: {{type(node).__name__}}")

            return _visit(tree)

        passed = bool(_safe_eval_expr(cond, eval_ns))
        if not passed and tcfg.get("fail_on_false", True):
            raise RuntimeError(f"Branch condition failed for '{{task_id}}': {{cond!r}}")
        return {{"ok": True, "kind": "branch", "condition": cond, "passed": passed}}
    if kind == "bash":
        cmd_str = str(tcfg.get("command") or "").strip()
        if not cmd_str:
            raise ValueError(f"Bash task '{{task_id}}' requires config.command")
        out = _run_subprocess(["bash", "-lc", cmd_str], cwd=resolve_bundle_dir())
        return {{"ok": True, "kind": "bash", "stdout": out[-1000:]}}
    if kind == "notify":
        msg = str(tcfg.get("message") or "").strip()
        webhook = str(tcfg.get("webhook_url") or "").strip()
        if not msg and not webhook:
            raise ValueError(f"Notify task '{{task_id}}' requires config.message or config.webhook_url")
        bundle_dir = resolve_bundle_dir()
        out_dir = bundle_dir / "output"
        out_dir.mkdir(parents=True, exist_ok=True)
        receipt = {{"task_id": task_id, "message": msg or node.get("label") or task_id, "channel": str(tcfg.get("channel") or "log")}}
        (out_dir / f"notification_{{task_id}}.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        if webhook:
            req = urllib.request.Request(webhook, data=json.dumps(receipt).encode("utf-8"), headers={{"Content-Type": "application/json"}}, method="POST")
            with urllib.request.urlopen(req, timeout=15) as resp:
                receipt["http_status"] = resp.status
        return {{"ok": True, "kind": "notify", **receipt}}
    script_rel = str(tcfg.get("script") or "").strip()
    code_str = str(tcfg.get("code") or "").strip()
    if script_rel:
        bundle_dir = resolve_bundle_dir()
        script_path = Path(script_rel) if Path(script_rel).is_absolute() else (bundle_dir / script_rel)
        if not script_path.exists():
            raise FileNotFoundError(f"Python task '{{task_id}}' script not found: {{script_path}}")
        payload = _effective_payload(context)
        py_bin = _get_var("blueprint_studio_python_bin", "") or sys.executable or PYTHON_BIN_DEFAULT
        out = _run_subprocess([py_bin, str(script_path), "--params", json.dumps(payload.get("params") or {{}})], cwd=bundle_dir)
        return {{"ok": True, "kind": "python", "task_id": task_id, "script": script_rel, "stdout": out[-1000:]}}
    if code_str:
        payload = _effective_payload(context)
        ns: dict[str, Any] = {{"params": payload.get("params") or {{}}, "ds": payload.get("ds"), "bundle_dir": resolve_bundle_dir()}}
        exec(compile(code_str, f"<python:{{task_id}}>", "exec"), ns)
        return {{"ok": True, "kind": "python", "task_id": task_id, "result": ns.get("result")}}
    raise ValueError(f"Python task '{{task_id}}' has neither config.script nor config.code configured")


def make_task_callable(task_id: str):
    def _runner(**context: Any) -> dict[str, Any]:
        return execute_graph_task(task_id, **context)
    _runner.__name__ = f"task_{{task_id}}"
    return _runner


def run_locally(params: dict[str, Any] | None = None, formats: list[str] | None = None, ds: str | None = None) -> dict[str, Any]:
    """Execute the full DAG graph in topological order directly in Python (no Airflow required)."""
    ctx: dict[str, Any] = {{
        "ds": ds or datetime.utcnow().strftime("%Y-%m-%d"),
        "conf": {{"params": params or {{}}, "formats": formats or list(DEFAULT_FORMATS)}},
    }}
    resolved = task_resolve_params(**ctx)
    ctx["conf"]["params"] = resolved["params"]
    ctx["conf"]["formats"] = resolved["formats"]

    task_results: dict[str, Any] = {{}}
    pipe_res: dict[str, Any] = {{}}
    ai_res: dict[str, Any] = {{}}
    build_res: dict[str, Any] = {{}}
    pub_res: dict[str, Any] = {{}}

    for tid in TOPOLOGICAL_ORDER:
        res = execute_graph_task(tid, **ctx)
        task_results[tid] = res
        kind = str((_NODES_BY_ID.get(tid) or {{}}).get("kind") or "")
        if kind == "params" and isinstance(res, dict) and "params" in res:
            resolved = res
            ctx["conf"]["params"] = resolved["params"]
        elif kind == "pipeline":
            pipe_res = res
        elif kind == "ai_text":
            ai_res = res
        elif kind == "build":
            build_res = res
        elif kind == "publish":
            pub_res = res

    return {{
        "ok": True,
        "order": list(TOPOLOGICAL_ORDER),
        "tasks": task_results,
        "resolved": resolved,
        "pipeline": pipe_res,
        "ai": ai_res,
        "build": build_res,
        "publish": pub_res,
    }}


# ---------------------------------------------------------------------------
# Airflow DAG Registration (Airflow 2.6+ and Airflow 3.0+ compatible)
# ---------------------------------------------------------------------------
def _tz_start_date(year: int, month: int, day: int, tz_name: str) -> datetime:
    try:
        import pendulum  # type: ignore
        return pendulum.datetime(year, month, day, tz=tz_name or "UTC")
    except Exception:
        try:
            from zoneinfo import ZoneInfo
            return datetime(year, month, day, tzinfo=ZoneInfo(tz_name or "UTC"))
        except Exception:
            return datetime(year, month, day)


try:
    try:
        from airflow.sdk import DAG  # Airflow 3.x
    except ImportError:
        from airflow import DAG  # Airflow 2.x

    try:
        from airflow.providers.standard.operators.python import PythonOperator  # Airflow 3.x
    except ImportError:
        from airflow.operators.python import PythonOperator  # Airflow 2.x

    _DEFAULT_ARGS: dict[str, Any] = {{
        "owner": {owner_lit},
        "depends_on_past": False,
        "email_on_failure": {repr(bool(cfg["email_on_failure"]))},
        "email": {emails_lit},
        "retries": {int(cfg["retries"])},
        "retry_delay": timedelta(minutes={int(cfg["retry_delay_minutes"])}),
{extra_kw_block}    }}

    with DAG(
        dag_id=DAG_ID,
        description={desc_lit},
        default_args=_DEFAULT_ARGS,
        start_date=_tz_start_date(2026, 1, 1, {tz_lit}),
        schedule={schedule_literal},
        catchup={repr(bool(cfg["catchup"]))},
        max_active_runs={int(cfg["max_active_runs"])},
        tags={tags_lit},
        params={{
            "params": DEFAULT_PARAM_MAPPINGS,
            "formats": DEFAULT_FORMATS,
            "ai_mode": AI_MODE,
            "timezone": {tz_lit},
        }},
    ) as dag:
        tasks: dict[str, Any] = {{}}
{dag_ops_block}
{dag_edges_block}
except ImportError:
    dag = None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=f"Run {{DAG_ID}} locally without Airflow")
    parser.add_argument("--local", action="store_true", help="Execute DAG tasks sequentially in Python")
    parser.add_argument("--ds", default="", help="Logical date YYYY-MM-DD (defaults to today UTC)")
    parser.add_argument("--param", action="append", default=[], help="Parameter override key=value")
    parser.add_argument("--formats", default="", help="Comma-separated formats (e.g. pdf,pptx)")
    args = parser.parse_args()
    if args.local:
        overrides: dict[str, Any] = {{}}
        for item in args.param:
            if "=" in item:
                k, v = item.split("=", 1)
                overrides[k.strip()] = v.strip()
        fmts = [x.strip() for x in args.formats.split(",") if x.strip()] if args.formats else None
        result = run_locally(params=overrides, formats=fmts, ds=args.ds or None)
        print(json.dumps(result, indent=2))
    else:
        print(f"DAG {{DAG_ID}} loaded (airflow_available={{dag is not None}}). Pass --local to run directly.")
'''

    ast.parse(code, filename=f"{dag_id}.py")
    variables = generate_airflow_variables(cfg, profile)
    return {
        "ok": True,
        "dag_id": dag_id,
        "filename": f"{dag_id}.py",
        "execution_mode": eff_exec_mode,
        "ast_valid": True,
        "sha256": _sha256_bytes(code.encode("utf-8")),
        "code": code,
        "config": cfg,
        "graph": graph,
        "mermaid": mermaid_text,
        "variables": variables,
        "profile_id": profile["id"],
        "profile_name": profile["name"],
    }


# ---------------------------------------------------------------------------
# Portable Bundle Builder & Server Deploy
# ---------------------------------------------------------------------------

def _generate_readme_airflow(cfg: dict[str, Any], profile: dict[str, Any]) -> str:
    dag_id = cfg["dag_id"]
    slug = cfg["project_id"]
    subdir = profile.get("bundles_subdir") or "blueprint_bundles"
    lines = [
        f"# Blueprint Studio — Portable Apache Airflow Bundle ({dag_id})",
        "",
        "This bundle is 100% server-agnostic: zero hardcoded local paths or credentials.",
        "Move or swap it across Local Docker/Astro, Self-Hosted Linux, AWS MWAA,",
        "Google Cloud Composer, or Astronomer without editing the DAG.",
        "",
        "## Contents",
        f"- dags/{dag_id}.py — Apache Airflow 2.6+ / 3.0+ compatible DAG",
        f"- dags/{subdir}/{slug}/ — Self-contained workflow (blueprint.json, pipeline.py, build_all.py, data/)",
        "- airflow_variables.json — Importable Airflow Variables",
        "- requirements-airflow.txt — Python dependencies for Airflow workers",
        "- docker-compose.airflow.override.yml — Drop-in override for local Docker Airflow",
        "",
        "## Deploy / Swap on Any Airflow Server",
        "",
        "### 1. Local Docker / Astronomer / Self-Hosted Linux",
        "    cp -r dags/* /path/to/airflow/dags/",
        "    airflow variables import airflow_variables.json",
        "",
        "### 2. AWS MWAA",
        "    aws s3 sync dags/ s3://<your-mwaa-bucket>/dags/",
        "    aws s3 cp requirements-airflow.txt s3://<your-mwaa-bucket>/requirements.txt",
        "",
        "### 3. Google Cloud Composer",
        "    gcloud storage cp --recursive dags/* gs://<your-composer-bucket>/dags/",
        "",
        "### 4. Dry-Run Locally Without Airflow Installed",
        f"    python3 dags/{dag_id}.py --local --param report_period=2026-12",
        "",
        "## Process Flow (Mermaid)",
        "",
        "\x60\x60\x60mermaid",
        graph_to_mermaid(cfg.get("graph")).rstrip(),
        "\x60\x60\x60",
        "",
    ]
    return "\n".join(lines)


def _generate_requirements_airflow() -> str:
    return "\n".join(
        [
            "# Blueprint Studio Airflow Worker Dependencies",
            "duckdb>=1.0.0",
            "pandas>=2.0.0",
            "python-pptx>=1.0.0",
            "python-docx>=1.1.0",
            "openpyxl>=3.1.0",
            "matplotlib>=3.8.0",
            "Pillow>=10.0.0",
            "PyYAML>=6.0.0",
            "requests>=2.31.0",
            "",
        ]
    )


def _generate_docker_override(profile: dict[str, Any]) -> str:
    subdir = profile.get("bundles_subdir") or "blueprint_bundles"
    return f"""# Drop-in Docker Compose override for local Apache Airflow
services:
  airflow-webserver:
    environment:
      BLUEPRINT_STUDIO_BUNDLES_DIR: /opt/airflow/dags/{subdir}
      BLUEPRINT_STUDIO_OUTPUT_DIR: /opt/airflow/outputs
    volumes:
      - ./dags:/opt/airflow/dags
      - ./outputs:/opt/airflow/outputs
  airflow-scheduler:
    environment:
      BLUEPRINT_STUDIO_BUNDLES_DIR: /opt/airflow/dags/{subdir}
      BLUEPRINT_STUDIO_OUTPUT_DIR: /opt/airflow/outputs
    volumes:
      - ./dags:/opt/airflow/dags
      - ./outputs:/opt/airflow/outputs
"""


def _ensure_build_all_accepts_params(build_all_path: Path) -> None:
    orig = build_all_path.read_text(encoding="utf-8")
    if "--params" in orig:
        return
    wrapper = '''#!/usr/bin/env python3
"""Airflow-ready build entrypoint for Blueprint Studio bundles."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Blueprint Studio deliverables")
    parser.add_argument("--params", default="{}", help="JSON dict of runtime parameters")
    parser.add_argument("--formats", default="", help="Comma-separated formats override")
    args, _unknown = parser.parse_known_args()

    params = json.loads(args.params) if args.params else {}
    formats = [f.strip().lower() for f in args.formats.split(",") if f.strip()] if args.formats else None

    import sys
    for cand in (HERE / "engine", HERE):
        if cand.exists() and str(cand) not in sys.path:
            sys.path.insert(0, str(cand))

    from blueprint_studio.bind import apply_bindings
    from blueprint_studio.model import normalize_blueprint
    from blueprint_studio.pipeline.runner import run_pipeline
    from blueprint_studio.render import render_format

    bp = normalize_blueprint(json.loads((HERE / "blueprint.json").read_text(encoding="utf-8")))
    datasets = {}
    if (bp.get("pipeline") or {}).get("nodes"):
        res = run_pipeline(bp, params=params, base_dir=HERE)
        datasets = res.datasets
    bound = apply_bindings(bp, datasets)
    out_dir = HERE / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for fmt in (formats or ["pdf", "pptx"]):
        norm_fmt = "markdown" if fmt == "md" else fmt
        path = render_format(norm_fmt, bound, out_dir)
        written.append(str(path))
    print(json.dumps({"ok": True, "outputs": written}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
    build_all_path.write_text(wrapper, encoding="utf-8")


def _prepare_bundle_payload_dir(
    workspace_dir: Path,
    blueprint: dict[str, Any],
    cfg: dict[str, Any],
    staging_bundle_dir: Path,
    *,
    workbench_project_dir: Path | None = None,
) -> list[str]:
    bp = normalize_blueprint(blueprint)
    staging_bundle_dir.mkdir(parents=True, exist_ok=True)
    prepare_workflow(
        bp,
        staging_bundle_dir,
        base_dir=workspace_dir,
    )
    # Canonical build_all.py already accepts --params, --param, --formats, --ai-answers, --skip-pipeline.
    # Never overwrite it with a stripped wrapper. Copy global DATA_RULES.md if present.
    try:
        from .data_rules import read_data_rules
        rules_info = read_data_rules(workspace_dir)
        rules_md = str(rules_info.get("markdown") or "").strip()
        if rules_md:
            (staging_bundle_dir / "DATA_RULES.md").write_text(rules_md, encoding="utf-8")
    except Exception:
        pass

    if workbench_project_dir and workbench_project_dir.exists():
        for sub in ("data", "template"):
            src = workbench_project_dir / sub
            if src.exists():
                shutil.copytree(src, staging_bundle_dir / sub, dirs_exist_ok=True)
        for fname in ("manifest.json", "theme.yaml", "blueprint.md", "ai_answers.json"):
            sf = workbench_project_dir / fname
            if sf.exists():
                shutil.copy2(sf, staging_bundle_dir / fname)

    data_dest = staging_bundle_dir / "data"
    for node in (bp.get("pipeline") or {}).get("nodes") or []:
        if node.get("kind") != "extract":
            continue
        raw_path = str((node.get("config") or {}).get("path") or "").strip()
        if not raw_path or raw_path.startswith("dataflow://"):
            continue
        src_cand = Path(raw_path) if Path(raw_path).is_absolute() else (Path(workspace_dir) / raw_path)
        if src_cand.exists() and src_cand.is_file():
            rel_dst = staging_bundle_dir / raw_path if not Path(raw_path).is_absolute() else (data_dest / src_cand.name)
            rel_dst.parent.mkdir(parents=True, exist_ok=True)
            if rel_dst.resolve() != src_cand.resolve():
                shutil.copy2(src_cand, rel_dst)

    for ext_src in (bp.get("external_sources") or bp.get("externalSources") or []):
        if not isinstance(ext_src, dict) or not ext_src.get("path"):
            continue
        raw_sp = str(ext_src["path"])
        cand_sp = Path(raw_sp) if Path(raw_sp).is_absolute() else (workspace_dir / raw_sp)
        if cand_sp.exists() and cand_sp.is_file():
            dst_sp = (staging_bundle_dir / raw_sp) if not Path(raw_sp).is_absolute() else (staging_bundle_dir / "scripts" / cand_sp.name)
            dst_sp.parent.mkdir(parents=True, exist_ok=True)
            if dst_sp.resolve() != cand_sp.resolve():
                shutil.copy2(cand_sp, dst_sp)

    if (staging_bundle_dir / "workflow_manifest.json").exists():
        rebuild_workflow_manifest(staging_bundle_dir)

    return sorted(str(p.relative_to(staging_bundle_dir)) for p in staging_bundle_dir.rglob("*") if p.is_file())


def build_airflow_bundle(
    workspace_dir: Path,
    blueprint: dict[str, Any],
    *,
    profile_id: str | None = None,
    config_patch: dict[str, Any] | None = None,
    project_id: str | None = None,
    workbench_project_dir: Path | None = None,
) -> dict[str, Any]:
    """Create a complete portable Airflow bundle ZIP (zero hardcoded paths, zero secrets)."""
    ws = Path(workspace_dir)
    profile = get_profile(ws, profile_id)
    is_wb = bool(workbench_project_dir and workbench_project_dir.exists())
    gen = generate_dag_code(blueprint, profile, config_patch, project_id=project_id, is_workbench=is_wb)
    cfg = gen["config"]
    dag_id = cfg["dag_id"]
    slug = cfg["project_id"]
    subdir = profile.get("bundles_subdir") or "blueprint_bundles"

    bundles_root = _bundles_dir(ws)
    stage_dir = bundles_root / f"_stage_{dag_id}"
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    dags_dir = stage_dir / "dags"
    dags_dir.mkdir(parents=True, exist_ok=True)

    dag_file = dags_dir / f"{dag_id}.py"
    dag_file.write_text(gen["code"], encoding="utf-8")

    payload_dir = dags_dir / subdir / slug
    payload_files = _prepare_bundle_payload_dir(
        ws, blueprint, cfg, payload_dir, workbench_project_dir=workbench_project_dir
    )

    (stage_dir / "airflow_variables.json").write_text(
        json.dumps(gen["variables"], indent=2), encoding="utf-8"
    )
    (stage_dir / "airflow_connections.template.json").write_text(
        json.dumps(
            {
                "blueprint_studio_api": {
                    "conn_type": "http",
                    "host": profile.get("studio_url") or "http://127.0.0.1:8790",
                    "extra": {"note": "Set token via Airflow Variable BLUEPRINT_STUDIO_TOKEN"},
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (stage_dir / "requirements-airflow.txt").write_text(_generate_requirements_airflow(), encoding="utf-8")
    (stage_dir / "docker-compose.airflow.override.yml").write_text(_generate_docker_override(profile), encoding="utf-8")
    (stage_dir / "README_AIRFLOW.md").write_text(_generate_readme_airflow(cfg, profile), encoding="utf-8")

    zip_name = f"{dag_id}_airflow_bundle.zip"
    zip_path = bundles_root / zip_name
    zip_files: list[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(stage_dir.rglob("*")):
            if file_path.is_file():
                rel = file_path.relative_to(stage_dir).as_posix()
                zf.write(file_path, arcname=rel)
                zip_files.append(rel)

    standalone_dag = bundles_root / f"{dag_id}.py"
    standalone_dag.write_text(gen["code"], encoding="utf-8")

    zip_bytes = zip_path.read_bytes()
    return {
        "ok": True,
        "dag_id": dag_id,
        "project_id": slug,
        "profile_id": profile["id"],
        "profile_name": profile["name"],
        "zip_name": zip_name,
        "zip_path": str(zip_path),
        "download_url": f"/airflow-files/{zip_name}",
        "dag_download_url": f"/airflow-files/{dag_id}.py",
        "size_bytes": len(zip_bytes),
        "sha256": _sha256_bytes(zip_bytes),
        "files": zip_files,
        "payload_files": payload_files,
        "config": cfg,
        "variables": gen["variables"],
    }


def deploy_to_profile(
    workspace_dir: Path,
    blueprint: dict[str, Any],
    *,
    profile_id: str | None = None,
    config_patch: dict[str, Any] | None = None,
    project_id: str | None = None,
    workbench_project_dir: Path | None = None,
) -> dict[str, Any]:
    """Deploy portable DAG + bundle to the active Airflow server profile."""
    ws = Path(workspace_dir)
    profile = get_profile(ws, profile_id)
    bundle = build_airflow_bundle(
        ws,
        blueprint,
        profile_id=profile["id"],
        config_patch=config_patch,
        project_id=project_id,
        workbench_project_dir=workbench_project_dir,
    )
    deploy_mode = profile.get("deploy_mode") or "bundle_zip"
    if deploy_mode == "bundle_zip" or not profile.get("dags_dir"):
        return {
            **bundle,
            "deployed": False,
            "deploy_mode": "bundle_zip",
            "message": f"Portable bundle ready ({bundle['zip_name']}). Upload dags/ to {profile['name']}.",
        }

    raw_dags = str(profile["dags_dir"]).strip()
    target_dags_dir = Path(raw_dags).expanduser()
    if not target_dags_dir.is_absolute():
        target_dags_dir = (ws / target_dags_dir).resolve()
    target_dags_dir.mkdir(parents=True, exist_ok=True)

    stage_dags = _bundles_dir(ws) / f"_stage_{bundle['dag_id']}" / "dags"
    written: list[str] = []
    for src_file in sorted(stage_dags.rglob("*")):
        if src_file.is_file():
            rel = src_file.relative_to(stage_dags)
            dst = target_dags_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst)
            written.append(str(dst))

    return {
        **bundle,
        "deployed": True,
        "deploy_mode": deploy_mode,
        "target_dags_dir": str(target_dags_dir),
        "written_files": written,
        "message": f"Deployed {len(written)} files to {target_dags_dir} ({profile['name']}).",
    }


# ---------------------------------------------------------------------------
# Live Airflow REST API Client (Supports Airflow 2.x /api/v1 & 3.x /api/v2)
# ---------------------------------------------------------------------------

class _NoRedirectSession(requests.Session):
    """Requests session that refuses HTTP redirects to prevent SSRF redirect bypasses."""

    def request(self, *args: Any, **kwargs: Any) -> requests.Response:
        kwargs["allow_redirects"] = False
        return super().request(*args, **kwargs)


def _build_session(profile: dict[str, Any]) -> tuple[requests.Session, str]:
    sess = _NoRedirectSession()
    sess.verify = bool(profile.get("verify_tls", True))
    sess.headers.update({"Accept": "application/json", "Content-Type": "application/json"})

    auth_type = str(profile.get("auth_type") or "none").lower()
    if auth_type == "basic":
        user = str(profile.get("username") or "").strip()
        pwd = _resolve_secret(profile.get("password", ""), profile.get("password_env", ""))
        if user:
            sess.auth = (user, pwd)
    elif auth_type in {"bearer", "airflow3_token"}:
        tok = _resolve_secret(profile.get("token", ""), profile.get("token_env", ""))
        if tok:
            sess.headers["Authorization"] = f"Bearer {tok}"

    return sess, str(profile.get("base_url") or "").rstrip("/")


def _detect_api_prefix(sess: requests.Session, base_url: str, preferred: str = "auto", timeout: int = 8) -> tuple[str, dict[str, Any]]:
    order = ["v2", "v1"] if preferred == "auto" else [preferred]
    last_err = ""
    for ver in order:
        health_path = "/api/v2/monitor/health" if ver == "v2" else "/api/v1/health"
        ver_path = f"/api/{ver}/version"
        try:
            r = sess.get(base_url + health_path, timeout=timeout)
            if r.status_code == 200:
                health_json = r.json() if r.content else {}
                version_info: dict[str, Any] = {}
                try:
                    rv = sess.get(base_url + ver_path, timeout=timeout)
                    if rv.status_code == 200:
                        version_info = rv.json()
                except Exception:
                    pass
                return f"/api/{ver}", {"api_version": ver, "health": health_json, "version": version_info}
            last_err = f"HTTP {r.status_code} on {health_path}"
        except Exception as exc:
            last_err = str(exc)
    raise ConnectionError(f"Could not reach Airflow API at {base_url} ({last_err})")


#: Link-local metadata addresses: a profile must never be able to make the
#: server read instance credentials. Loopback stays allowed because a local
#: Airflow is the documented default.
BLOCKED_BASE_HOSTS = frozenset({
    "169.254.169.254",
    "100.100.100.200",
    "metadata.google.internal",
    "metadata.goog",
    "instance-data",
    "fd00:ec2::254",
})


def _allow_private_airflow_network() -> bool:
    return os.environ.get("BLUEPRINT_STUDIO_ALLOW_PRIVATE_NETWORK", "").strip().lower() in {"1", "true", "yes", "on"}


def _check_ip_allowed(ip_obj: Any) -> None:
    import ipaddress
    ip = ip_obj
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return
    if ip.is_link_local or str(ip) in BLOCKED_BASE_HOSTS:
        raise ValueError("Airflow base_url points at a link-local metadata address.")
    if ip.is_unspecified:
        raise ValueError("Airflow base_url cannot target an unspecified address (0.0.0.0 / ::).")
    if ip.is_multicast or ip.is_reserved:
        raise ValueError(f"Airflow base_url targets a reserved or multicast address ({ip}).")
    if ip.is_private and not _allow_private_airflow_network():
        raise ValueError(
            f"Airflow base_url targets a private network address ({ip}). "
            "Set BLUEPRINT_STUDIO_ALLOW_PRIVATE_NETWORK=1 to allow private LAN targets."
        )


def _parse_numeric_ip_literal(host: str) -> Any | None:
    import ipaddress
    import socket
    cleaned = host.strip("[]")
    try:
        return ipaddress.ip_address(cleaned)
    except ValueError:
        pass
    # Catch decimal (2852039166), hex (0xa9fea9fe), octal (0251.0376...), or shorthand IPv4 literals
    try:
        packed = socket.inet_aton(cleaned)
        return ipaddress.IPv4Address(packed)
    except OSError:
        return None


def validate_base_url(base_url: str) -> str:
    """Reject non-http(s) URLs and SSRF targets (metadata, IPv4-mapped IPv6, decimal/hex IPs, 0.0.0.0, private LAN)."""
    import ipaddress
    import socket
    raw = str(base_url or "").strip().rstrip("/")
    if not raw:
        raise ValueError("Airflow base_url is empty.")
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"Airflow base_url must use http or https (got {parsed.scheme or 'none'!r}).")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError("Airflow base_url is missing a hostname.")
    if host in BLOCKED_BASE_HOSTS:
        raise ValueError("Airflow base_url points at a blocked metadata host.")
    lit_ip = _parse_numeric_ip_literal(host)
    if lit_ip is not None:
        _check_ip_allowed(lit_ip)
        return raw
    if host == "localhost":
        return raw
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme.lower() == "https" else 80), type=socket.SOCK_STREAM)
    except OSError:
        infos = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr:
            try:
                _check_ip_allowed(ipaddress.ip_address(sockaddr[0]))
            except ValueError as exc:
                if "Airflow base_url" in str(exc):
                    raise
    return raw


def test_connection(workspace_dir: Path, profile_id: str | None = None, profile_override: dict[str, Any] | None = None) -> dict[str, Any]:
    prof = normalize_profile(profile_override) if isinstance(profile_override, dict) else get_profile(workspace_dir, profile_id)
    if not prof.get("base_url"):
        return {"ok": False, "error": "Airflow base_url is empty."}
    try:
        prof["base_url"] = validate_base_url(prof["base_url"])
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    t0 = time.monotonic()
    sess, base_url = _build_session(prof)
    try:
        prefix, info = _detect_api_prefix(sess, base_url, preferred=prof.get("api_version", "auto"))
        ms = round((time.monotonic() - t0) * 1000.0, 1)
        return {
            "ok": True,
            "profile_id": prof["id"],
            "profile_name": prof["name"],
            "base_url": base_url,
            "api_prefix": prefix,
            "api_version": info["api_version"],
            "airflow_version": (info.get("version") or {}).get("version") or "unknown",
            "health": info.get("health") or {},
            "latency_ms": ms,
        }
    except Exception as exc:
        ms = round((time.monotonic() - t0) * 1000.0, 1)
        return {
            "ok": False,
            "profile_id": prof["id"],
            "profile_name": prof["name"],
            "base_url": base_url,
            "latency_ms": ms,
            "error": str(exc),
        }


def get_dag_status_and_runs(workspace_dir: Path, dag_id: str, *, profile_id: str | None = None, limit: int = 10) -> dict[str, Any]:
    prof = get_profile(workspace_dir, profile_id)
    sess, base_url = _build_session(prof)
    try:
        prefix, info = _detect_api_prefix(sess, base_url, preferred=prof.get("api_version", "auto"))
        r_dag = sess.get(f"{base_url}{prefix}/dags/{dag_id}", timeout=10)
        if r_dag.status_code == 404:
            return {
                "ok": True,
                "exists": False,
                "dag_id": dag_id,
                "profile_name": prof["name"],
                "api_version": info["api_version"],
                "runs": [],
                "message": f"DAG '{dag_id}' is not yet deployed on {prof['name']}.",
            }
        r_dag.raise_for_status()
        dag_meta = r_dag.json()

        r_runs = sess.get(
            f"{base_url}{prefix}/dags/{dag_id}/dagRuns",
            params={"limit": max(1, min(50, int(limit))), "order_by": "-start_date"},
            timeout=10,
        )
        runs = (r_runs.json().get("dag_runs") or []) if r_runs.status_code == 200 else []
        return {
            "ok": True,
            "exists": True,
            "dag_id": dag_id,
            "profile_name": prof["name"],
            "base_url": base_url,
            "api_version": info["api_version"],
            "is_paused": bool(dag_meta.get("is_paused")),
            "is_active": bool(dag_meta.get("is_active", True)),
            "schedule": dag_meta.get("timetable_description") or dag_meta.get("schedule_interval"),
            "ui_url": f"{base_url}/dags/{dag_id}/grid",
            "runs": [
                {
                    "dag_run_id": rn.get("dag_run_id"),
                    "state": rn.get("state"),
                    "logical_date": rn.get("logical_date") or rn.get("execution_date"),
                    "start_date": rn.get("start_date"),
                    "end_date": rn.get("end_date"),
                    "conf": rn.get("conf") or {},
                }
                for rn in runs
            ],
        }
    except Exception as exc:
        return {
            "ok": False,
            "exists": False,
            "dag_id": dag_id,
            "profile_name": prof["name"],
            "error": str(exc),
            "runs": [],
        }


def trigger_dag_run(
    workspace_dir: Path,
    dag_id: str,
    *,
    profile_id: str | None = None,
    params: dict[str, Any] | None = None,
    formats: list[str] | None = None,
) -> dict[str, Any]:
    prof = get_profile(workspace_dir, profile_id)
    sess, base_url = _build_session(prof)
    try:
        prefix, info = _detect_api_prefix(sess, base_url, preferred=prof.get("api_version", "auto"))
        conf: dict[str, Any] = {"params": params or {}}
        if formats:
            conf["formats"] = formats
        body: dict[str, Any] = {"conf": conf}
        if info["api_version"] == "v2":
            body["logical_date"] = _utc_now()
        r = sess.post(f"{base_url}{prefix}/dags/{dag_id}/dagRuns", json=body, timeout=15)
        if r.status_code >= 400:
            return {"ok": False, "status": r.status_code, "error": r.text[:400]}
        data = r.json()
        return {
            "ok": True,
            "dag_id": dag_id,
            "dag_run_id": data.get("dag_run_id"),
            "state": data.get("state"),
            "conf": data.get("conf") or conf,
            "ui_url": f"{base_url}/dags/{dag_id}/grid",
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def toggle_dag_pause(workspace_dir: Path, dag_id: str, *, is_paused: bool, profile_id: str | None = None) -> dict[str, Any]:
    prof = get_profile(workspace_dir, profile_id)
    sess, base_url = _build_session(prof)
    try:
        prefix, _info = _detect_api_prefix(sess, base_url, preferred=prof.get("api_version", "auto"))
        r = sess.patch(f"{base_url}{prefix}/dags/{dag_id}", json={"is_paused": bool(is_paused)}, timeout=10)
        if r.status_code >= 400:
            return {"ok": False, "status": r.status_code, "error": r.text[:400]}
        data = r.json()
        return {
            "ok": True,
            "dag_id": dag_id,
            "is_paused": bool(data.get("is_paused")),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
