"""Self-contained export bundle generator (SCHEMA §5)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .governance import (
    GovernanceError,
    build_checklist,
    build_tasks,
    canvas_state,
    load_constitution,
)
from .model import ALL_FORMATS, normalize_blueprint, slugify
from .pipeline.codegen import generate_pipeline_code
from .render.markdown import render_markdown
from .theme.markdown import render_theme_markdown

REQUIREMENTS_TXT = """# Blueprint Studio export bundle dependencies
duckdb>=1.0.0
pandas>=2.0.0
python-pptx>=1.0.0
python-docx>=1.1.0
openpyxl>=3.1.0
matplotlib>=3.8.0
Pillow>=10.0.0
"""


def generate_build_all_py(blueprint: dict[str, Any]) -> str:
    """Generate a standalone ``build_all.py`` that renders all enabled outputs."""
    bp = normalize_blueprint(blueprint)
    meta = bp["meta"]
    safe_name = str(meta["name"]).replace('"""', "'").replace("'''", "'")
    enabled = [fmt for fmt in ALL_FORMATS if (bp["outputs"].get(fmt) or {}).get("enabled", True)]
    return f'''"""Build all enabled deliverables for {safe_name}."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from blueprint_studio import __version__
from blueprint_studio.bind import apply_bindings
from blueprint_studio.metrics import compute_metrics, validate_metrics
from blueprint_studio.model import ALL_FORMATS, load_blueprint, save_json
from blueprint_studio.pipeline.runner import run_pipeline
from blueprint_studio.qa import run_document_qa
from blueprint_studio.render import render_format
from blueprint_studio.workflow import RUN_MANIFEST_SCHEMA_ID, apply_ai_answers

DEFAULT_FORMATS = {enabled!r}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_json(obj: object) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def parse_params(items: list[str]) -> dict[str, str]:
    out: dict[str, str] = {{}}
    for item in items or []:
        if "=" not in item:
            raise SystemExit(f"Invalid --param {{item!r}}; expected key=value")
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build deliverables from blueprint.json")
    parser.add_argument("--blueprint", default=str(ROOT / "blueprint.json"), help="Path to blueprint.json")
    parser.add_argument("--out", default=str(ROOT / "output"), help="Output directory")
    parser.add_argument("--formats", default=",".join(DEFAULT_FORMATS), help="Comma-separated formats")
    parser.add_argument("--params", default="", help="JSON dict of parameter overrides")
    parser.add_argument("--param", action="append", default=[], help="Override parameter (key=value)")
    parser.add_argument("--ai-answers", default=None, help="Path to ai_answers.json to apply before binding")
    parser.add_argument("--no-pipeline", "--skip-pipeline", dest="no_pipeline", action="store_true", help="Skip ELT pipeline execution")
    parser.add_argument("--datasets-dir", default=None, help="Optional directory of precomputed Parquet/CSV datasets")
    args = parser.parse_args(argv)

    bp_path = Path(args.blueprint).resolve()
    bp = load_blueprint(bp_path)
    bp_sha256 = _sha256_json(bp)
    theme_sha256 = _sha256_json(bp.get("theme") or {{}})
    overrides: dict[str, object] = {{}}
    if args.params:
        parsed_json = json.loads(args.params)
        if isinstance(parsed_json, dict):
            overrides.update(parsed_json)
    overrides.update(parse_params(args.param))
    log: list[str] = []
    datasets = {{}}
    ai_report = None

    if args.ai_answers:
        answers_path = Path(args.ai_answers).expanduser().resolve()
        bp, ai_report = apply_ai_answers(bp, answers_path)
        log.append(
            f"[ai] applied {{ai_report['applied_count']}}/{{ai_report['total_prompts']}} answers"
        )

    _FMT_ALIASES = {{"md": "markdown"}}
    formats = [_FMT_ALIASES.get(f.strip().lower(), f.strip().lower()) for f in args.formats.split(",") if f.strip()]
    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    resolved_bp_path = save_json(out_dir / "resolved_blueprint.json", bp).resolve()
    files_manifest = {{
        "resolved_blueprint.json": {{
            "sha256": _sha256_file(resolved_bp_path),
            "bytes": resolved_bp_path.stat().st_size,
        }}
    }}

    if args.datasets_dir:
        import pandas as pd
        ds_root = Path(args.datasets_dir).resolve()
        if ds_root.exists():
            for fp in sorted(ds_root.iterdir()):
                if fp.suffix.lower() == ".parquet":
                    datasets[fp.stem] = pd.read_parquet(fp)
                elif fp.suffix.lower() == ".csv":
                    datasets[fp.stem] = pd.read_csv(fp)
            log.append(f"[build_all] loaded {{len(datasets)}} precomputed dataset(s) from {{ds_root}}")
    if not args.no_pipeline and ((bp.get("pipeline") or {{}}).get("nodes") or bp.get("external_sources") or bp.get("externalSources")):
        res = run_pipeline(bp, params=overrides, base_dir=ROOT)
        datasets.update(res.datasets)
        log.extend(res.log)

    bound_bp = apply_bindings(bp, datasets=datasets, param_overrides=overrides, log=log)
    metric_values = compute_metrics(bp, datasets, param_overrides=overrides)
    metric_validation = validate_metrics(bp, datasets)
    qa_report = run_document_qa(bp, datasets=datasets)

    outputs = []
    for fmt in formats:
        if fmt not in ALL_FORMATS:
            raise SystemExit(f"Unknown format: {{fmt!r}}")
        path = render_format(fmt, bound_bp, out_dir, datasets=datasets, base_dir=ROOT, log=log).resolve()
        rel_path = path.relative_to(out_dir).as_posix()
        digest = _sha256_file(path)
        size = path.stat().st_size
        outputs.append(
            {{
                "format": fmt,
                "file": path.name,
                "relPath": rel_path,
                "path": str(path),
                "bytes": size,
                "sha256": digest,
            }}
        )
        files_manifest[rel_path] = {{"sha256": digest, "bytes": size}}
        print(f"Built {{fmt:8s}} -> {{path}}")

    dataset_summaries = {{
        str(name): {{"rows": int(len(df)), "columns": [str(c) for c in list(df.columns)]}}
        for name, df in datasets.items()
    }}
    metrics_path = save_json(out_dir / "metrics.json", {{
        "definitions": bp.get("metrics") or [],
        "computed": metric_values,
        "validation": metric_validation,
    }})
    qa_path = save_json(out_dir / "qa_report.json", qa_report)
    files_manifest["metrics.json"] = {{
        "sha256": _sha256_file(metrics_path),
        "bytes": metrics_path.stat().st_size,
    }}
    files_manifest["qa_report.json"] = {{
        "sha256": _sha256_file(qa_path),
        "bytes": qa_path.stat().st_size,
    }}
    run_manifest = {{
        "schema": RUN_MANIFEST_SCHEMA_ID,
        "kind": "run",
        "slug": bp["meta"]["slug"],
        "engineVersion": __version__,
        "ranAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "ok": True,
        "inputs": {{
            "source": str(bp_path),
            "blueprintSha256": bp_sha256,
            "themeSha256": theme_sha256,
            "aiAnswersSha256": ai_report["aiAnswersSha256"] if ai_report else None,
            "params": overrides,
            "formats": formats,
        }},
        "aiReport": ai_report,
        "metrics": metric_values,
        "metricValidation": metric_validation,
        "qa": qa_report,
        "datasets": dataset_summaries,
        "outputs": outputs,
        "files": files_manifest,
        "log": log,
        "errors": [],
    }}
    save_json(out_dir / "run_manifest.json", run_manifest)

    for line in log:
        print(" ", line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def generate_readme_md(blueprint: dict[str, Any]) -> str:
    """Generate a clear ``README.md`` for the export bundle."""
    bp = normalize_blueprint(blueprint)
    meta = bp["meta"]
    slug = meta["slug"]
    params = bp.get("params") or []
    param_lines = (
        "\n".join(f"- `--param {p['name']}={p.get('default', '')}` — {p.get('description', '')}" for p in params)
        if params
        else "- _(No custom parameters)_"
    )
    return f"""# {meta["name"]}

{meta.get("description") or "Generated by Blueprint Studio."}

- **Slug**: `{slug}`
- **Version**: `{meta.get("version", "1.0.0")}`
- **Theme**: `{bp["theme"].get("name", "Blueprint Default")}`

## Bundle Structure

```text
{slug}/
├── constitution.md     # Workspace engineering contract
├── spec.md             # Unified design, data & build specification
├── tasks.md            # Dependency-ordered implementation tasks
├── checklist.md        # Pre-flight readiness gate
├── bundle-manifest.json # Status, artifact inventory, hashes
├── canvas.json         # Portable visual layout state
├── BLUEPRINT.md        # Legacy alias of spec.md
├── THEME.md            # Corporate theme guidelines + machine-readable tokens
├── blueprint.json      # Source of truth
├── theme.json          # Extracted / active theme JSON
├── pipeline.py         # Standalone DuckDB + pandas ELT pipeline
├── build_all.py        # Renders all enabled deliverables from blueprint.json
├── requirements.txt    # Python dependencies
├── blueprint_studio/   # Vendored pure-Python Blueprint Studio engine
└── README.md
```

## Quickstart

```bash
pip install -r requirements.txt

# 1. Run the data pipeline standalone
python pipeline.py

# 2. Build all enabled deliverables into ./output/
python build_all.py
```

Before handing the bundle to a coding agent, review `checklist.md`. A blocked
checklist is a hard stop, not a suggestion.

## Parameters

{param_lines}
"""


def _bundle_manifest(
    bp: dict[str, Any],
    constitution: dict[str, Any],
    tasks_result: dict[str, Any],
    checklist_result: dict[str, Any],
    artifacts: dict[str, str],
    *,
    sources: list[dict[str, Any]] | None = None,
    source_warnings: list[str] | None = None,
) -> str:
    """Build the machine-readable bundle status and artifact inventory."""
    source_list = list(sources or [])
    warning_list = list(source_warnings or [])
    artifact_names = sorted(
        {
            *artifacts.keys(),
            "blueprint.json",
            "theme.json",
            "requirements.txt",
            "bundle-manifest.json",
            *(str(item["path"]) for item in source_list if isinstance(item, dict) and item.get("path")),
        }
    )
    manifest = {
        "schema": "blueprint-studio/bundle-manifest/1",
        "generatedAt": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "status": checklist_result.get("status", "blocked"),
        "blueprint": {
            "name": bp.get("meta", {}).get("name"),
            "slug": bp.get("meta", {}).get("slug"),
            "version": bp.get("meta", {}).get("version"),
        },
        "constitution": {
            "file": "constitution.md",
            "title": constitution.get("title"),
            "version": constitution.get("version"),
            "source": constitution.get("source"),
            "sha256": constitution.get("sha256"),
        },
        "artifacts": {
            "spec": "spec.md",
            "legacySpec": "BLUEPRINT.md",
            "tasks": "tasks.md",
            "checklist": "checklist.md",
            "canvas": "canvas.json",
            "manifest": "bundle-manifest.json",
        },
        "files": artifact_names,
        "sources": source_list,
        "sourceWarnings": warning_list,
        "counts": {
            "pages": len(bp.get("pages") or []),
            "frames": sum(
                1
                for page in bp.get("pages") or []
                for node in page.get("nodes") or []
                if isinstance(node, dict) and node.get("type") == "frame"
            ),
            "pipelineNodes": len((bp.get("pipeline") or {}).get("nodes") or []),
            "tasks": tasks_result.get("counts", {}).get("total", 0),
            "checks": checklist_result.get("summary", {}).get("total", 0),
        },
        "tasks": {
            "counts": tasks_result.get("counts", {}),
            "phases": [phase.get("name") for phase in tasks_result.get("phases", [])],
        },
        "checklist": {
            "status": checklist_result.get("status"),
            "summary": checklist_result.get("summary", {}),
            "blockers": [
                {"id": item.get("id"), "title": item.get("title"), "details": item.get("details")}
                for item in checklist_result.get("blocked", [])
            ],
        },
        "artifactHashes": {
            fname: hashlib.sha256(content.encode("utf-8")).hexdigest()
            for fname, content in sorted(artifacts.items())
        },
    }
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def _governance_payload(
    bp: dict[str, Any],
    constitution: dict[str, Any] | str | Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    info = constitution if isinstance(constitution, dict) else load_constitution(constitution)
    tasks_result = build_tasks(bp, constitution=info)
    checklist_result = build_checklist(bp, constitution=info)
    return info, tasks_result, checklist_result


def _blocked_message(checklist_result: dict[str, Any]) -> str:
    ids = ", ".join(str(item.get("id")) for item in checklist_result.get("blocked", []))
    return f"Pre-flight checklist is blocked ({ids or 'unknown blockers'}); resolve checklist.md before export."


def generate_artifacts(
    blueprint: dict[str, Any],
    *,
    include_governance: bool = False,
    constitution: dict[str, Any] | str | Path | None = None,
    tasks_result: dict[str, Any] | None = None,
    checklist_result: dict[str, Any] | None = None,
    sources: list[dict[str, Any]] | None = None,
    source_warnings: list[str] | None = None,
    data_rules_markdown: str | None = None,
) -> dict[str, str]:
    """Generate text artifacts for ``/api/generate`` or a full bundle.

    ``include_governance=False`` preserves the original five-file HTTP
    contract. Bundle exporters pass ``True`` to add the constitution, tasks,
    checklist, canvas, and manifest.
    """
    bp = normalize_blueprint(blueprint)
    artifacts = {
        "BLUEPRINT.md": render_markdown(
            bp, data_rules_markdown=data_rules_markdown
        ),
        "THEME.md": render_theme_markdown(bp["theme"]),
        "pipeline.py": generate_pipeline_code(bp),
        "build_all.py": generate_build_all_py(bp),
        "README.md": generate_readme_md(bp),
    }
    if not include_governance:
        return artifacts

    if tasks_result is None or checklist_result is None:
        info, tasks_result, checklist_result = _governance_payload(bp, constitution)
    else:
        info = constitution if isinstance(constitution, dict) else load_constitution(constitution)
    spec = render_markdown(
        bp,
        constitution=info,
        data_rules_markdown=data_rules_markdown,
    )
    artifacts["BLUEPRINT.md"] = spec
    artifacts["spec.md"] = spec
    artifacts["constitution.md"] = str(info["text"])
    artifacts["tasks.md"] = str(tasks_result["markdown"])
    artifacts["checklist.md"] = str(checklist_result["markdown"])
    artifacts["canvas.json"] = json.dumps(canvas_state(bp), indent=2, ensure_ascii=False) + "\n"
    artifacts["bundle-manifest.json"] = _bundle_manifest(
        bp,
        info,
        tasks_result,
        checklist_result,
        artifacts,
        sources=sources,
        source_warnings=source_warnings,
    )
    return artifacts


def _iter_package_files() -> list[tuple[Path, str]]:
    """Return ``(abs_path, rel_posix_path)`` for all files in ``blueprint_studio/``."""
    pkg_root = Path(__file__).resolve().parent
    results: list[tuple[Path, str]] = []
    for p in sorted(pkg_root.rglob("*")):
        if not p.is_file():
            continue
        if "__pycache__" in p.parts or p.suffix in (".pyc", ".pyo"):
            continue
        rel = p.relative_to(pkg_root).as_posix()
        results.append((p, f"blueprint_studio/{rel}"))
    return results


def build_bundle_dir(
    blueprint: dict[str, Any],
    out_dir: str | Path,
    *,
    strict: bool = False,
    constitution: dict[str, Any] | str | Path | None = None,
    base_dir: str | Path | None = None,
    data_rules_markdown: str | None = None,
) -> Path:
    """Write an unpacked self-contained export bundle directory (SCHEMA §5)."""
    from .workflow import collect_blueprint_sources

    bp = normalize_blueprint(blueprint)
    slug = slugify(bp["meta"]["slug"])
    root = Path(out_dir)
    if root.name != slug:
        root = root / slug

    info, tasks_result, checklist_result = _governance_payload(bp, constitution)
    if strict and checklist_result["status"] == "blocked":
        raise GovernanceError(_blocked_message(checklist_result))

    raw_deps, source_warnings = collect_blueprint_sources(bp, base_dir)
    bundle_sources = [
        {
            "path": dep["path"],
            "kind": dep["kind"],
            "bytes": dep["bytes"],
            "sha256": dep["sha256"],
        }
        for dep in raw_deps
    ]

    root.mkdir(parents=True, exist_ok=True)
    artifacts = generate_artifacts(
        bp,
        include_governance=True,
        constitution=info,
        tasks_result=tasks_result,
        checklist_result=checklist_result,
        sources=bundle_sources,
        source_warnings=source_warnings,
        data_rules_markdown=data_rules_markdown,
    )
    for fname, content in artifacts.items():
        (root / fname).write_text(content, encoding="utf-8")

    (root / "blueprint.json").write_text(json.dumps(bp, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (root / "theme.json").write_text(json.dumps(bp["theme"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (root / "requirements.txt").write_text(REQUIREMENTS_TXT, encoding="utf-8")

    for src, rel in _iter_package_files():
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)

    for dep in raw_deps:
        src_file = Path(dep["sourcePath"])
        dst_file = root / Path(dep["path"])
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        if os.path.abspath(str(src_file)) != os.path.abspath(str(dst_file)):
            shutil.copy2(src_file, dst_file)

    return root


def build_bundle_zip(
    blueprint: dict[str, Any],
    *,
    strict: bool = False,
    constitution: dict[str, Any] | str | Path | None = None,
    base_dir: str | Path | None = None,
    data_rules_markdown: str | None = None,
) -> bytes:
    """Build an in-memory self-contained ``.zip`` export bundle (SCHEMA §5)."""
    from .workflow import collect_blueprint_sources

    bp = normalize_blueprint(blueprint)
    slug = slugify(bp["meta"]["slug"])
    info, tasks_result, checklist_result = _governance_payload(bp, constitution)
    if strict and checklist_result["status"] == "blocked":
        raise GovernanceError(_blocked_message(checklist_result))

    raw_deps, source_warnings = collect_blueprint_sources(bp, base_dir)
    bundle_sources = [
        {
            "path": dep["path"],
            "kind": dep["kind"],
            "bytes": dep["bytes"],
            "sha256": dep["sha256"],
        }
        for dep in raw_deps
    ]

    artifacts = generate_artifacts(
        bp,
        include_governance=True,
        constitution=info,
        tasks_result=tasks_result,
        checklist_result=checklist_result,
        sources=bundle_sources,
        source_warnings=source_warnings,
        data_rules_markdown=data_rules_markdown,
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname, content in artifacts.items():
            zf.writestr(f"{slug}/{fname}", content.encode("utf-8"))
        zf.writestr(f"{slug}/blueprint.json", (json.dumps(bp, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
        zf.writestr(f"{slug}/theme.json", (json.dumps(bp["theme"], indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
        zf.writestr(f"{slug}/requirements.txt", REQUIREMENTS_TXT.encode("utf-8"))
        for src, rel in _iter_package_files():
            zf.writestr(f"{slug}/{rel}", src.read_bytes())
        for dep in raw_deps:
            zf.writestr(f"{slug}/{dep['path']}", Path(dep["sourcePath"]).read_bytes())

    return buf.getvalue()
