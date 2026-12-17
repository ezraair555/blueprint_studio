"""Tests for the reproducible workflow engine, AI prompts/answers, build_all.py, and agent actions."""

from __future__ import annotations

import base64
import io
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from blueprint_studio import agent
from blueprint_studio.bundle import (
    build_bundle_dir,
    build_bundle_zip,
    generate_build_all_py,
)
from blueprint_studio.model import load_blueprint, normalize_blueprint
from blueprint_studio.workflow import (
    WORKFLOW_SCHEMA_ID,
    apply_ai_answers,
    collect_ai_prompts,
    collect_blueprint_sources,
    prepare_workflow,
    run_workflow,
    verify_workflow,
)
from blueprint_studio.workflow import main as workflow_main
from blueprint_studio.workflow_cli import main as workflow_cli_main

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_BP = REPO_ROOT / "examples" / "workforce.blueprint.json"


def _ai_enabled_blueprint() -> dict:
    return normalize_blueprint(
        {
            "meta": {"name": "AI Board Brief", "slug": "ai_board_brief"},
            "params": [{"name": "period", "type": "string", "default": "2026-11", "description": "Month"}],
            "outputs": {
                "pdf": {"enabled": True},
                "pptx": {"enabled": False},
                "docx": {"enabled": False},
                "xlsx": {"enabled": False},
                "html": {"enabled": True},
                "markdown": {"enabled": True},
            },
            "pages": [
                {
                    "id": "p1",
                    "name": "Executive Summary",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Overview",
                            "role": "page",
                            "preset": "letter",
                            "children": [
                                {
                                    "id": "n_title",
                                    "type": "text",
                                    "name": "Headline",
                                    "x": 40,
                                    "y": 40,
                                    "w": 600,
                                    "h": 40,
                                    "text": "Fallback headline for {{period}}",
                                    "aiText": {
                                        "enabled": True,
                                        "prompt": "Write the monthly headline.",
                                        "context": "Use summary_metrics dataset.",
                                        "target": "One concise sentence.",
                                        "criteria": "No invented numbers.",
                                    },
                                },
                                {
                                    "id": "n_callout",
                                    "type": "rect",
                                    "name": "Callout Box",
                                    "x": 40,
                                    "y": 100,
                                    "w": 600,
                                    "h": 80,
                                    "text": "Fallback callout",
                                    "aiText": {
                                        "enabled": True,
                                        "prompt": "Summarize key variance.",
                                        "context": "Compare actual vs plan.",
                                        "target": "Two sentences.",
                                        "criteria": "Stay under 40 words.",
                                    },
                                },
                                {
                                    "id": "n_disabled",
                                    "type": "text",
                                    "name": "Static Disclaimer",
                                    "x": 40,
                                    "y": 200,
                                    "w": 600,
                                    "h": 30,
                                    "text": "Static unchanged text",
                                    "aiText": {
                                        "enabled": False,
                                        "prompt": "Should be ignored",
                                    },
                                },
                                {
                                    "id": "g1",
                                    "type": "group",
                                    "name": "Notes Group",
                                    "children": [
                                        {
                                            "id": "n_note",
                                            "type": "note",
                                            "name": "Reviewer Note",
                                            "x": 40,
                                            "y": 250,
                                            "w": 300,
                                            "h": 60,
                                            "text": "Fallback note",
                                            "aiText": {
                                                "enabled": True,
                                                "prompt": "Note data caveats.",
                                                "context": "Audit trail.",
                                                "target": "Bullet list.",
                                                "criteria": "Flag missing periods.",
                                            },
                                        }
                                    ],
                                },
                                {
                                    "id": "n_kpi",
                                    "type": "kpi",
                                    "name": "Total Headcount",
                                    "x": 40,
                                    "y": 330,
                                    "w": 200,
                                    "h": 80,
                                    "text": "0",
                                    "bind": {"dataset": "summary_metrics", "column": "value", "agg": "sum"},
                                    "aiText": {"enabled": True, "prompt": "KPI should not be eligible"},
                                },
                            ],
                        }
                    ],
                }
            ],
            "pipeline": {
                "nodes": [
                    {
                        "id": "pn1",
                        "kind": "extract",
                        "op": "inline",
                        "name": "raw_metrics",
                        "config": {"columns": ["metric", "value"], "rows": [["headcount", 42], ["open_roles", 5]]},
                    },
                    {
                        "id": "pn2",
                        "kind": "publish",
                        "op": "dataset",
                        "name": "summary_metrics",
                        "config": {},
                    },
                ],
                "edges": [{"id": "pe1", "from": "pn1", "to": "pn2"}],
            },
        }
    )


def test_collect_ai_prompts_and_apply_roundtrip():
    bp = _ai_enabled_blueprint()
    prompts = collect_ai_prompts(bp)

    # Document order, eligible types only (text/rect/ellipse/note), disabled and KPI excluded
    assert [p["node_id"] for p in prompts] == ["n_title", "n_callout", "n_note"]
    assert prompts[0]["page_id"] == "p1"
    assert prompts[0]["frame_id"] == "f1"
    assert prompts[0]["name"] == "Headline"
    assert prompts[0]["prompt"] == "Write the monthly headline."
    assert prompts[0]["context"] == "Use summary_metrics dataset."
    assert prompts[0]["target"] == "One concise sentence."
    assert prompts[0]["criteria"] == "No invented numbers."
    assert prompts[0]["fallback_text"] == "Fallback headline for {{period}}"

    # Apply list-form answers with unknown ID, duplicate ID, and blank entry
    answers_list = {
        "answers": [
            {"node_id": "n_title", "text": "Initial draft"},
            {"node_id": "n_title", "text": "Final grounded headline for {{period}}"},
            {"node_id": "n_callout", "text": ""},
            {"node_id": "unknown_layer", "text": "Should not be applied"},
            {"node_id": "n_disabled", "text": "Should not touch disabled node"},
            {"node_id": "n_kpi", "text": "Should not touch KPI"},
        ]
    }
    updated, report = apply_ai_answers(bp, answers_list)

    # Original blueprint is not mutated
    assert bp["pages"][0]["nodes"][0]["children"][0]["text"] == "Fallback headline for {{period}}"

    assert report["applied"] == ["n_title"]
    assert report["applied_count"] == 1
    assert report["skipped_empty"] == ["n_callout"]
    assert set(report["unknown_ids"]) == {"unknown_layer", "n_disabled", "n_kpi"}
    assert report["duplicate_ids"] == ["n_title"]
    assert report["unanswered_ids"] == ["n_callout", "n_note"]
    assert updated["meta"]["aiAppliedAt"].endswith("Z")
    assert len(updated["meta"]["aiAnswersSha256"]) == 64

    # Layout and prompts preserved; empty answer kept fallback; disabled node untouched
    children = updated["pages"][0]["nodes"][0]["children"]
    assert children[0]["text"] == "Final grounded headline for {{period}}"
    assert children[0]["x"] == 40 and children[0]["w"] == 600
    assert children[0]["aiText"]["prompt"] == "Write the monthly headline."
    assert children[1]["text"] == "Fallback callout"
    assert children[2]["text"] == "Static unchanged text"

    # Dict-form mapping produces identical deterministic aiAnswersSha256
    updated_map, report_map = apply_ai_answers(bp, {"n_title": "Final grounded headline for {{period}}"})
    assert updated_map["meta"]["aiAnswersSha256"] == updated["meta"]["aiAnswersSha256"]
    assert report_map["aiAnswersSha256"] == report["aiAnswersSha256"]


def test_prepare_workflow_creates_all_artifacts_and_hashes(tmp_path: Path):
    bp = _ai_enabled_blueprint()
    wf_dir = tmp_path / "ai_wf"
    res = prepare_workflow(bp, wf_dir)

    assert res["ok"] is True
    assert Path(res["path"]) == wf_dir.resolve()
    assert len(res["prompts"]) == 3

    required_files = [
        "blueprint.json",
        "theme.json",
        "pipeline.py",
        "build_all.py",
        "BLUEPRINT.md",
        "spec.md",
        "THEME.md",
        "requirements.txt",
        "constitution.md",
        "tasks.md",
        "checklist.md",
        "canvas.json",
        "bundle-manifest.json",
        "ai_prompts.json",
        "ai_answers.template.json",
        "AGENT_RUNBOOK.md",
        "verify_workflow.py",
        "workflow.json",
        "workflow_manifest.json",
        "metrics.json",
        "qa_report.json",
        "blueprint_studio/__init__.py",
        "blueprint_studio/workflow.py",
    ]
    for rel in required_files:
        assert (wf_dir / rel).is_file(), f"Missing workflow file: {rel}"

    wf_meta = json.loads((wf_dir / "workflow.json").read_text(encoding="utf-8"))
    assert wf_meta["schema"] == WORKFLOW_SCHEMA_ID
    assert wf_meta["slug"] == "ai_board_brief"
    assert wf_meta["engineVersion"]
    assert len(wf_meta["blueprintSha256"]) == 64
    assert len(wf_meta["themeSha256"]) == 64
    assert wf_meta["promptCount"] == 3
    assert wf_meta["createdAt"].endswith("Z")
    assert isinstance(wf_meta["formats"], list)
    assert isinstance(wf_meta["parameters"], list)

    template = json.loads((wf_dir / "ai_answers.template.json").read_text(encoding="utf-8"))
    assert template == {
        "answers": [
            {"node_id": "n_title", "text": "", "citations": []},
            {"node_id": "n_callout", "text": "", "citations": []},
            {"node_id": "n_note", "text": "", "citations": []},
        ]
    }

    runbook = (wf_dir / "AGENT_RUNBOOK.md").read_text(encoding="utf-8")
    assert "blueprint.json" in runbook
    assert "pipeline.py" in runbook
    assert "build_all.py --ai-answers ai_answers.json" in runbook
    assert "ai_prompts.json" in runbook
    assert "Never invent numbers" in runbook
    assert "python -m blueprint_studio.workflow verify" in runbook
    assert "verify_workflow.py" in runbook

    manifest = res["manifest"]
    assert "workflow.json" in manifest["files"]
    assert "blueprint.json" in manifest["files"]
    assert "AGENT_RUNBOOK.md" in manifest["files"]
    assert len(manifest["files"]["blueprint.json"]["sha256"]) == 64

    v_ok = verify_workflow(wf_dir)
    assert v_ok["ok"] is True
    assert not v_ok["missing"]
    assert not v_ok["changed"]
    assert "workflow.json" in v_ok["checked"]


def test_build_all_py_supports_ai_answers_and_writes_manifest(tmp_path: Path):
    bp = _ai_enabled_blueprint()
    code = generate_build_all_py(bp)
    assert "--ai-answers" in code
    assert "run_manifest.json" in code
    compile(code, "<build_all.py>", "exec")

    wf_dir = tmp_path / "wf_exec"
    prepare_workflow(bp, wf_dir)
    answers_path = wf_dir / "ai_answers.json"
    answers_path.write_text(
        json.dumps({"answers": [{"node_id": "n_title", "text": "Grounded AI Headline 42"}]}),
        encoding="utf-8",
    )

    proc = subprocess.run(
        [sys.executable, str(wf_dir / "build_all.py"), "--formats", "html", "--ai-answers", str(answers_path)],
        cwd=str(wf_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    html_text = (wf_dir / "output" / "ai_board_brief.html").read_text(encoding="utf-8")
    assert "Grounded AI Headline 42" in html_text
    assert (wf_dir / "output" / "run_manifest.json").is_file()

    # Standalone verify_workflow.py validates both workflow_manifest.json and output/run_manifest.json
    v_proc = subprocess.run(
        [sys.executable, str(wf_dir / "verify_workflow.py")],
        cwd=str(wf_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert v_proc.returncode == 0, v_proc.stderr
    v_data = json.loads(v_proc.stdout)
    assert v_data["ok"] is True
    assert "workflow_manifest.json" in v_data["manifests"]
    assert "output/run_manifest.json" in v_data["manifests"]


def test_run_workflow_workforce_verify_and_tamper_detection(tmp_path: Path):
    out_dir = tmp_path / "workforce_out"
    res = run_workflow(
        EXAMPLE_BP,
        out_dir=out_dir,
        formats=["pdf", "html", "markdown"],
        base_dir=tmp_path,
    )
    assert res["ok"] is True
    assert not res["errors"]
    assert [o["format"] for o in res["outputs"]] == ["pdf", "html", "markdown"]
    assert "division_scorecard" in res["datasets"]
    assert res["datasets"]["division_scorecard"]["rows"] == 5
    assert (out_dir / "run_manifest.json").is_file()
    assert (out_dir / "resolved_blueprint.json").is_file()
    assert "resolved_blueprint.json" in res["manifest"]["files"]

    for o in res["outputs"]:
        p = Path(o["path"])
        assert p.is_file()
        assert p.stat().st_size == o["bytes"]
        assert len(o["sha256"]) == 64

    v_clean = verify_workflow(out_dir)
    assert v_clean["ok"] is True
    assert not v_clean["missing"]
    assert not v_clean["changed"]
    assert len(v_clean["checked"]) >= 4
    assert "resolved_blueprint.json" in v_clean["checked"]
    assert "metrics.json" in v_clean["checked"]
    assert "qa_report.json" in v_clean["checked"]

    # Tamper with HTML output
    html_path = next(Path(o["path"]) for o in res["outputs"] if o["format"] == "html")
    html_path.write_text(html_path.read_text(encoding="utf-8") + "<!-- tampered -->", encoding="utf-8")
    v_tampered = verify_workflow(out_dir)
    assert v_tampered["ok"] is False
    assert html_path.name in v_tampered["changed"]

    # Delete markdown output
    md_path = next(Path(o["path"]) for o in res["outputs"] if o["format"] == "markdown")
    md_path.unlink()
    v_missing = verify_workflow(out_dir)
    assert v_missing["ok"] is False
    assert md_path.name in v_missing["missing"]


def test_ai_enabled_blueprint_answers_appear_in_rendered_html(tmp_path: Path):
    bp = _ai_enabled_blueprint()
    out_dir = tmp_path / "ai_out"
    res = run_workflow(
        bp,
        out_dir=out_dir,
        formats=["html"],
        params={"period": "2026-12"},
        ai_answers={
            "n_title": "Board Narrative Verified For {{period}}",
            "n_callout": "Headcount stands at 42 with 5 open roles.",
        },
        base_dir=tmp_path,
    )
    assert res["ok"] is True
    assert res["aiReport"]["applied_count"] == 2
    html_text = Path(res["outputs"][0]["path"]).read_text(encoding="utf-8")
    assert "Board Narrative Verified For 2026-12" in html_text
    assert "Headcount stands at 42 with 5 open roles." in html_text
    assert "Fallback headline" not in html_text


def test_agent_workflow_actions_and_workflow_cli(tmp_path: Path, capsys):
    desc = agent.describe()
    man = agent.manifest()
    for action_name in ("workflow_prepare", "workflow_run", "ai_prompts", "ai_apply", "workflow_verify"):
        assert action_name in agent.ACTION_NAMES
        assert action_name in desc["actions"]
        assert action_name in man["input_schema"]["properties"]["action"]["enum"]

    bp = _ai_enabled_blueprint()
    bp_path = tmp_path / "ai.blueprint.json"
    bp_path.write_text(json.dumps(bp), encoding="utf-8")

    # ai_prompts via agent.run
    p_res = agent.run("ai_prompts", blueprint=bp_path)
    assert p_res["ok"] is True
    assert p_res["count"] == 3

    # ai_apply via agent.run
    a_res = agent.run(
        "ai_apply",
        blueprint=bp_path,
        answers={"n_title": "Agent Applied Headline"},
        out=tmp_path / "applied.blueprint.json",
    )
    assert a_res["ok"] is True
    assert a_res["report"]["applied"] == ["n_title"]
    assert Path(a_res["path"]).is_file()

    # workflow_prepare + workflow_run + workflow_verify via agent.run
    wf_dir = tmp_path / "agent_wf"
    prep_res = agent.run("workflow_prepare", blueprint=bp_path, out=wf_dir)
    assert prep_res["ok"] is True
    assert (wf_dir / "workflow_manifest.json").is_file()

    run_res = agent.run("workflow_run", blueprint=wf_dir, formats=["html"], base_dir=tmp_path)
    assert run_res["ok"] is True

    ver_res = agent.run("workflow_verify", path=wf_dir)
    assert ver_res["ok"] is True

    # Structured error on missing file (never raises traceback)
    bad = agent.run("ai_prompts", blueprint=tmp_path / "does_not_exist.json")
    assert bad["ok"] is False
    assert bad["error"]["type"] == "FileNotFoundError"

    # workflow CLI & workflow_cli entry points return JSON
    assert workflow_main(["prompts", str(bp_path)]) == 0
    out_prompts = json.loads(capsys.readouterr().out)
    assert out_prompts["ok"] is True and out_prompts["count"] == 3

    assert workflow_cli_main(["verify", str(wf_dir)]) == 0
    out_ver = json.loads(capsys.readouterr().out)
    assert out_ver["ok"] is True


def test_windows_launcher_files_and_docs_exist():
    start_ps1 = REPO_ROOT / "launchers" / "Start-BlueprintStudio.ps1"
    stop_ps1 = REPO_ROOT / "launchers" / "Stop-BlueprintStudio.ps1"
    launcher_readme = REPO_ROOT / "launchers" / "README.md"
    win_doc = REPO_ROOT / "docs" / "LOCAL_WINDOWS.md"

    for p in (start_ps1, stop_ps1, launcher_readme, win_doc):
        assert p.is_file(), f"Missing launcher artifact: {p}"

    start_text = start_ps1.read_text(encoding="utf-8")
    assert "$Port = 8050" in start_text
    assert "$HostName = '127.0.0.1'" in start_text
    assert ".studio-token" in start_text
    assert "/api/health" in start_text
    assert "run_studio.py" in start_text
    assert "$PSScriptRoot" in start_text
    assert "$NoBrowser" in start_text
    assert "$Restart" in start_text
    assert "$Stop" in start_text
    assert "$Status" in start_text
    assert "$Install" in start_text
    assert "$Python" in start_text
    assert "WindowStyle" in start_text and "Hidden" in start_text

    stop_text = stop_ps1.read_text(encoding="utf-8")
    assert "Start-BlueprintStudio.ps1" in stop_text
    assert "-Stop" in stop_text
    assert "8050" in stop_text

    doc_text = win_doc.read_text(encoding="utf-8")
    assert "ExecutionPolicy Bypass" in doc_text
    assert "8050" in doc_text
    assert ".studio-token" in doc_text

    readme_text = launcher_readme.read_text(encoding="utf-8")
    assert "ExecutionPolicy Bypass" in readme_text
    assert "8050" in readme_text
    assert load_blueprint(EXAMPLE_BP)["meta"]["slug"] == "workforce_brief"


_TINY_PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)


def _portable_blueprint_with_csv_and_assets(csv_rel: str, img_rel: str, logo_rel: str | None = None) -> dict:
    theme_cfg: dict = {}
    if logo_rel is not None:
        theme_cfg["logo"] = {"src": logo_rel, "placement": "top-right"}
    return normalize_blueprint(
        {
            "meta": {"name": "Portable Sales Brief", "slug": "portable_sales_brief"},
            "params": [{"name": "quarter", "type": "string", "default": "2026-Q4", "description": "Quarter"}],
            "theme": theme_cfg,
            "outputs": {
                "pdf": {"enabled": False},
                "pptx": {"enabled": False},
                "docx": {"enabled": False},
                "xlsx": {"enabled": False},
                "html": {"enabled": True},
                "markdown": {"enabled": True},
            },
            "pages": [
                {
                    "id": "p1",
                    "name": "Overview",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Slide 1",
                            "role": "slide",
                            "preset": "slide-16x9",
                            "children": [
                                {
                                    "id": "t_intro",
                                    "type": "text",
                                    "name": "Intro",
                                    "x": 40,
                                    "y": 30,
                                    "w": 520,
                                    "h": 50,
                                    "text": "Fallback intro for {{quarter}}",
                                    "aiText": {
                                        "enabled": True,
                                        "prompt": "Summarize quarterly sales.",
                                        "context": "Use sales_summary dataset.",
                                        "target": "One sentence.",
                                        "criteria": "Grounded in CSV figures.",
                                    },
                                },
                                {
                                    "id": "k_rev",
                                    "type": "kpi",
                                    "name": "Total Revenue",
                                    "x": 40,
                                    "y": 100,
                                    "w": 220,
                                    "h": 90,
                                    "label": "Total Revenue",
                                    "value": "$0",
                                    "bind": {
                                        "dataset": "sales_summary",
                                        "column": "revenue",
                                        "agg": "sum",
                                        "format": "${:,.0f}",
                                    },
                                },
                                {
                                    "id": "img_hero",
                                    "type": "image",
                                    "name": "Hero Photo",
                                    "x": 300,
                                    "y": 100,
                                    "w": 200,
                                    "h": 120,
                                    "src": img_rel,
                                },
                            ],
                        }
                    ],
                }
            ],
            "pipeline": {
                "nodes": [
                    {
                        "id": "n_csv",
                        "kind": "extract",
                        "op": "csv",
                        "name": "sales_raw",
                        "config": {"path": csv_rel, "delimiter": ",", "header": True},
                    },
                    {
                        "id": "n_pub",
                        "kind": "publish",
                        "op": "dataset",
                        "name": "sales_summary",
                        "config": {},
                    },
                ],
                "edges": [{"id": "e1", "from": "n_csv", "to": "n_pub"}],
            },
        }
    )


def test_portable_workflow_copies_csv_and_image_runs_after_source_removed_and_detects_tamper(tmp_path: Path):
    src_dir = tmp_path / "original_workspace"
    (src_dir / "imports" / "acme").mkdir(parents=True)
    (src_dir / "assets").mkdir(parents=True)
    csv_file = src_dir / "imports" / "acme" / "sales.csv"
    csv_file.write_text("region,revenue\nNorth,1500\nSouth,2500\n", encoding="utf-8")
    img_file = src_dir / "assets" / "hero.png"
    img_file.write_bytes(_TINY_PNG_BYTES)
    logo_file = src_dir / "assets" / "brand_logo.png"
    logo_file.write_bytes(_TINY_PNG_BYTES)

    # Symlinked data directory inside source base should work via lexical resolution
    external_shared = tmp_path / "shared_external_data"
    external_shared.mkdir()
    (external_shared / "extra.json").write_text('[{"k": 1}]', encoding="utf-8")
    (src_dir / "data").symlink_to(external_shared, target_is_directory=True)

    bp = _portable_blueprint_with_csv_and_assets(
        "imports/acme/sales.csv",
        "assets/hero.png",
        "assets/brand_logo.png",
    )
    bp["pipeline"]["nodes"].append(
        {
            "id": "n_json",
            "kind": "extract",
            "op": "json",
            "name": "extra_meta",
            "config": {"path": "data/extra.json"},
        }
    )
    bp_path = src_dir / "portable.blueprint.json"
    bp_path.write_text(json.dumps(bp, indent=2), encoding="utf-8")

    wf_dir = tmp_path / "portable_workflow"
    prep = prepare_workflow(bp_path, wf_dir)
    assert prep["ok"] is True
    assert prep["sourceWarnings"] == []

    # All dependencies copied preserving relative paths
    copied_csv = wf_dir / "imports" / "acme" / "sales.csv"
    copied_img = wf_dir / "assets" / "hero.png"
    copied_logo = wf_dir / "assets" / "brand_logo.png"
    copied_symlink_file = wf_dir / "data" / "extra.json"
    for copied in (copied_csv, copied_img, copied_logo, copied_symlink_file):
        assert copied.is_file()

    # workflow.json and workflow_manifest.json both record sources with {path, kind, bytes, sha256}
    wf_meta = json.loads((wf_dir / "workflow.json").read_text(encoding="utf-8"))
    wf_manifest = json.loads((wf_dir / "workflow_manifest.json").read_text(encoding="utf-8"))
    for doc in (wf_meta, wf_manifest):
        by_path = {s["path"]: s for s in doc["sources"]}
        assert set(by_path.keys()) == {
            "imports/acme/sales.csv",
            "assets/hero.png",
            "assets/brand_logo.png",
            "data/extra.json",
        }
        assert by_path["imports/acme/sales.csv"]["kind"] == "csv"
        assert by_path["assets/hero.png"]["kind"] == "image"
        assert by_path["assets/brand_logo.png"]["kind"] == "logo"
        assert by_path["data/extra.json"]["kind"] == "json"
        for s in by_path.values():
            assert s["bytes"] > 0
            assert len(s["sha256"]) == 64
        assert doc["sourceWarnings"] == []

    # Bundles (dir and zip) also include local data/assets under relative paths
    bundle_root = build_bundle_dir(bp, tmp_path / "bundle_out", base_dir=src_dir)
    assert (bundle_root / "imports" / "acme" / "sales.csv").is_file()
    assert (bundle_root / "assets" / "hero.png").is_file()
    assert (bundle_root / "assets" / "brand_logo.png").is_file()
    assert (bundle_root / "data" / "extra.json").is_file()

    zbytes = build_bundle_zip(bp, base_dir=src_dir)
    with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
        znames = set(zf.namelist())
        assert "portable_sales_brief/imports/acme/sales.csv" in znames
        assert "portable_sales_brief/assets/hero.png" in znames
        assert "portable_sales_brief/assets/brand_logo.png" in znames
        assert "portable_sales_brief/data/extra.json" in znames

    # Remove the entire original source directory and symlink target
    shutil.rmtree(src_dir)
    shutil.rmtree(external_shared)
    assert not src_dir.exists()
    assert not external_shared.exists()

    # 1. run_workflow runs cleanly from the prepared directory without original sources
    answers = {"t_intro": "Total {{quarter}} revenue reached $4,000."}
    run_res = run_workflow(
        wf_dir,
        out_dir=wf_dir / "out_api",
        formats=["html", "markdown"],
        ai_answers=answers,
    )
    assert run_res["ok"] is True, run_res
    assert run_res["datasets"]["sales_summary"]["rows"] == 2
    api_resolved = wf_dir / "out_api" / "resolved_blueprint.json"
    assert api_resolved.is_file()
    assert "resolved_blueprint.json" in run_res["manifest"]["files"]
    resolved_doc = json.loads(api_resolved.read_text(encoding="utf-8"))
    intro_node = resolved_doc["pages"][0]["nodes"][0]["children"][0]
    kpi_node = resolved_doc["pages"][0]["nodes"][0]["children"][1]
    assert intro_node["text"] == "Total {{quarter}} revenue reached $4,000."  # AI applied, pre-binding
    assert kpi_node["value"] == "$0"  # pre-binding static value preserved in resolved_blueprint.json

    api_html = (wf_dir / "out_api" / "portable_sales_brief.html").read_text(encoding="utf-8")
    assert "Total 2026-Q4 revenue reached $4,000." in api_html
    assert "$4,000" in api_html
    assert "data:image/png;base64," in api_html

    # 2. Standalone build_all.py runs cleanly from the prepared directory without original sources
    answers_file = wf_dir / "ai_answers.json"
    answers_file.write_text(json.dumps({"answers": [{"node_id": "t_intro", "text": "CLI {{quarter}} summary."}]}), encoding="utf-8")
    proc = subprocess.run(
        [
            sys.executable,
            str(wf_dir / "build_all.py"),
            "--formats",
            "html,markdown",
            "--ai-answers",
            str(answers_file),
        ],
        cwd=str(wf_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"

    built_html = wf_dir / "output" / "portable_sales_brief.html"
    built_md = wf_dir / "output" / "BLUEPRINT.md"
    built_manifest = wf_dir / "output" / "run_manifest.json"
    built_resolved = wf_dir / "output" / "resolved_blueprint.json"
    for p in (built_html, built_md, built_manifest, built_resolved):
        assert p.is_file(), f"Missing build_all.py artifact: {p}"

    built_manifest_data = json.loads(built_manifest.read_text(encoding="utf-8"))
    assert "resolved_blueprint.json" in built_manifest_data["files"]
    assert "CLI 2026-Q4 summary." in built_html.read_text(encoding="utf-8")
    assert "$4,000" in built_html.read_text(encoding="utf-8")
    assert "data:image/png;base64," in built_html.read_text(encoding="utf-8")

    # Verification passes cleanly before tampering
    v_ok = verify_workflow(wf_dir)
    assert v_ok["ok"] is True
    assert "imports/acme/sales.csv" in v_ok["checked"]
    assert "output/resolved_blueprint.json" in v_ok["checked"]

    # 3. Tampering with a copied source file is detected by verify_workflow
    copied_csv.write_text("region,revenue\nNorth,999999\n", encoding="utf-8")
    v_tampered = verify_workflow(wf_dir)
    assert v_tampered["ok"] is False
    assert "imports/acme/sales.csv" in v_tampered["changed"]

    # Direct verification of workflow.json also checks recorded source hashes
    v_wf_json = verify_workflow(wf_dir / "workflow.json")
    assert v_wf_json["ok"] is False
    assert "imports/acme/sales.csv" in v_wf_json["changed"]


def test_source_warnings_for_http_sql_parameterized_missing_and_outside_deps(tmp_path: Path):
    base_dir = tmp_path / "ws"
    base_dir.mkdir()
    outside_secret = tmp_path / "outside_secret.csv"
    outside_secret.write_text("secret\n42\n", encoding="utf-8")

    bp = normalize_blueprint(
        {
            "meta": {"name": "Warnings Demo", "slug": "warnings_demo"},
            "theme": {"logo": {"src": "assets/{{brand}}/logo.png", "placement": "top-right"}},
            "pages": [
                {
                    "id": "p1",
                    "name": "Page 1",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Slide 1",
                            "role": "slide",
                            "children": [
                                {
                                    "id": "img_missing",
                                    "type": "image",
                                    "name": "Missing Img",
                                    "src": "assets/does_not_exist.png",
                                },
                                {
                                    "id": "img_data",
                                    "type": "image",
                                    "name": "Inline Data Img",
                                    "src": "data:image/png;base64," + base64.b64encode(_TINY_PNG_BYTES).decode("ascii"),
                                },
                            ],
                        }
                    ],
                }
            ],
            "pipeline": {
                "nodes": [
                    {
                        "id": "n_http",
                        "kind": "extract",
                        "op": "http_json",
                        "name": "api_feed",
                        "config": {"url": "https://api.example.test/v1/items?api_key=SUPER_SECRET_TOKEN"},
                    },
                    {
                        "id": "n_sql",
                        "kind": "extract",
                        "op": "sql_db",
                        "name": "warehouse_db",
                        "config": {
                            "connection": "postgresql://admin:ULTRA_SECRET_PASS@db.internal:5432/prod",
                            "query": "SELECT 1",
                        },
                    },
                    {
                        "id": "n_param",
                        "kind": "extract",
                        "op": "csv",
                        "name": "monthly_csv",
                        "config": {"path": "imports/${period}/data.csv"},
                    },
                    {
                        "id": "n_outside",
                        "kind": "extract",
                        "op": "csv",
                        "name": "escaped_csv",
                        "config": {"path": "../outside_secret.csv"},
                    },
                    {
                        "id": "n_missing",
                        "kind": "extract",
                        "op": "parquet",
                        "name": "missing_pq",
                        "config": {"path": "imports/missing.parquet"},
                    },
                ],
                "edges": [],
            },
        }
    )

    deps, warnings = collect_blueprint_sources(bp, base_dir)
    assert deps == []
    joined = "\n".join(warnings)
    assert "http_json" in joined
    assert "sql_db" in joined
    assert "imports/${period}/data.csv" in joined
    assert "assets/{{brand}}/logo.png" in joined
    assert "../outside_secret.csv" in joined
    assert "imports/missing.parquet" in joined
    assert "assets/does_not_exist.png" in joined
    # Credentials and secrets must never leak into warnings
    assert "ULTRA_SECRET_PASS" not in joined
    assert "SUPER_SECRET_TOKEN" not in joined

    wf_dir = tmp_path / "warnings_wf"
    prep = prepare_workflow(bp, wf_dir, base_dir=base_dir)
    assert prep["sources"] == []
    assert len(prep["sourceWarnings"]) == len(warnings)
    assert not (wf_dir / "outside_secret.csv").exists()

    wf_json_text = (wf_dir / "workflow.json").read_text(encoding="utf-8")
    wf_manifest_text = (wf_dir / "workflow_manifest.json").read_text(encoding="utf-8")
    assert "ULTRA_SECRET_PASS" not in wf_json_text
    assert "ULTRA_SECRET_PASS" not in wf_manifest_text
    assert "SUPER_SECRET_TOKEN" not in wf_json_text
    assert "SUPER_SECRET_TOKEN" not in wf_manifest_text
    assert json.loads(wf_json_text)["sourceWarnings"] == warnings
    assert json.loads(wf_manifest_text)["sourceWarnings"] == warnings

    # Bundle zip must not include outside files
    zbytes = build_bundle_zip(bp, base_dir=base_dir)
    with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
        assert not any("outside_secret" in name for name in zf.namelist())

