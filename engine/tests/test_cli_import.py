"""Tests for the first-class ``python -m blueprint_studio`` import & figma CLI."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from openpyxl import Workbook
from pptx import Presentation
from pptx.util import Inches

from blueprint_studio import agent, cli
from blueprint_studio.model import default_theme, load_blueprint, save_json

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "figma"
REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_BP = REPO_ROOT / "examples" / "workforce.blueprint.json"


def _make_pptx(path: Path) -> Path:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(6), Inches(1)).text_frame.text = "CLI Deck"
    prs.save(path)
    return path


def _make_xlsx(path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Metrics"
    ws.append(["Team", "Count"])
    for idx in range(1, 40):
        ws.append([f"Team {idx}", idx * 10])
    wb.save(path)
    return path


def test_cli_parser_help_and_token_flags() -> None:
    parser = cli.build_parser()
    top_help = parser.format_help()
    assert "import" in top_help
    assert "figma" in top_help
    assert "build" in top_help

    args_imp = parser.parse_args(["import", "deck.pptx", "--reference", "--no-extract-theme", "--json"])
    assert args_imp.command == "import"
    assert args_imp.reference is True
    assert args_imp.extract_theme is False
    assert args_imp.json is True

    args_fu = parser.parse_args(["figma", "url", "AbC1234567890", "--token-env", "MY_FIGMA", "--no-reference"])
    assert args_fu.command == "figma"
    assert args_fu.figma_cmd == "url"
    assert args_fu.token_env == "MY_FIGMA"
    assert args_fu.reference is False

    # figma url never exposes a --token literal CLI flag
    with pytest.raises(SystemExit):
        parser.parse_args(["figma", "url", "AbC1234567890", "--token", "secret"])

    # agent figma-url also does not require --token
    agent_parser = agent.build_parser()
    agent_fu = agent_parser.parse_args(["figma-url", "AbC1234567890"])
    assert agent_fu.url == "AbC1234567890"
    assert agent_fu.token is None
    assert agent_fu.token_env == "FIGMA_TOKEN"


def test_cli_preserves_existing_build_and_agent_commands(tmp_path: Path, capsys) -> None:
    out_dir = tmp_path / "built"
    rc = cli.main(["build", str(EXAMPLE_BP), "--out", str(out_dir), "--formats", "markdown"])
    assert rc == 0
    assert (out_dir / "BLUEPRINT.md").is_file()
    capsys.readouterr()

    rc_agent = cli.main(["agent", "describe", "--pretty"])
    assert rc_agent == 0
    desc = json.loads(capsys.readouterr().out)
    assert desc["ok"] is True
    assert "import" in desc["actions"]


def test_cli_import_pptx_and_safe_paths(tmp_path: Path, capsys) -> None:
    src = _make_pptx(tmp_path / "source_deck.pptx")
    out_dir = tmp_path / "staged"
    ws_dir = tmp_path / "workspace"

    rc = cli.main(["import", str(src), "--out", str(out_dir), "--workspace", str(ws_dir), "--json"])
    assert rc == 0
    res = json.loads(capsys.readouterr().out)
    assert res["ok"] is True
    assert res["action"] == "import"
    assert res["format"] == "pptx"
    assert res["validation"]["ok"] is True
    bp_path = Path(res["blueprintPath"])
    report_path = Path(res["reportPath"])
    assert bp_path.is_file()
    assert report_path.is_file()
    assert bp_path.parent == out_dir.resolve()
    assert not (ws_dir / "imports" / "_references").exists()

    # Refuses to overwrite existing blueprint without --overwrite
    rc_dup = cli.main(["import", str(src), "--out", str(out_dir), "--json"])
    assert rc_dup == 1
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False
    assert err["error"]["type"] == "FileExistsError"

    # Succeeds with --overwrite and explicit --theme override
    custom_theme = default_theme()
    custom_theme["name"] = "Custom Override"
    custom_theme["colors"]["primary"] = "#123456"
    theme_path = tmp_path / "theme.json"
    save_json(theme_path, custom_theme)

    rc_over = cli.main(
        [
            "import",
            str(src),
            "--out",
            str(bp_path),
            "--theme",
            str(theme_path),
            "--overwrite",
            "--pretty",
        ]
    )
    assert rc_over == 0
    over = json.loads(capsys.readouterr().out)
    assert over["ok"] is True
    loaded = load_blueprint(bp_path)
    assert loaded["theme"]["colors"]["primary"] == "#123456"


def test_cli_import_refuses_to_overwrite_source_file(tmp_path: Path, capsys) -> None:
    figma_json = tmp_path / "export.json"
    figma_json.write_text(json.dumps({"name": "Demo", "document": {"children": []}}), encoding="utf-8")

    rc = cli.main(["import", str(figma_json), "--out", str(figma_json), "--overwrite", "--json"])
    assert rc == 1
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False
    assert "Refusing to overwrite" in err["error"]["message"]


def test_cli_import_xlsx_save_source_and_non_tabular_rejection(tmp_path: Path, capsys) -> None:
    xlsx_src = _make_xlsx(tmp_path / "metrics.xlsx")
    ws_dir = tmp_path / "workspace"
    out_dir = tmp_path / "out_xlsx"

    rc = cli.main(
        [
            "import",
            str(xlsx_src),
            "--out",
            str(out_dir),
            "--workspace",
            str(ws_dir),
            "--save-source",
            "--json",
        ]
    )
    assert rc == 0
    res = json.loads(capsys.readouterr().out)
    assert res["ok"] is True
    assert res["savedSource"]["kind"] == "excel"
    assert res["savedSource"]["rows"] == 39
    saved_file = ws_dir / res["savedSource"]["path"]
    assert saved_file.is_file()

    # Non-tabular file rejects --save-source
    html_src = tmp_path / "note.html"
    html_src.write_text("<html><body><h1>Hi</h1></body></html>", encoding="utf-8")
    rc_bad = cli.main(["import", str(html_src), "--out", str(tmp_path / "out_html"), "--save-source", "--json"])
    assert rc_bad == 1
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False
    assert "--save-source" in err["error"]["message"]


def test_cli_figma_import_with_reference_and_json_output(tmp_path: Path, capsys) -> None:
    pytest.importorskip("cairosvg")
    pytest.importorskip("pypdfium2")
    fig_src = FIXTURES / "vector.fig"
    ws_dir = tmp_path / "workspace"
    out_dir = tmp_path / "out_fig"

    rc = cli.main(
        [
            "figma",
            "import",
            str(fig_src),
            "--out",
            str(out_dir),
            "--workspace",
            str(ws_dir),
            "--reference",
            "--json",
        ]
    )
    assert rc == 0
    res = json.loads(capsys.readouterr().out)
    assert res["ok"] is True
    assert res["action"] == "figma import"
    assert res["format"] == "fig"
    assert res["fidelity"]["referencePages"] == 1
    assert res["fidelity"]["comparedFrames"] == 1
    bp = load_blueprint(res["blueprintPath"])
    ref_rel = bp["pages"][0]["nodes"][0]["reference"]["path"].removeprefix("imports/")
    assert (ws_dir / "imports" / ref_rel).is_file()


def test_cli_figma_url_token_env_and_stdin(tmp_path: Path, monkeypatch, capsys) -> None:
    from blueprint_studio import figma as figma_mod

    secret_token = "figd_super_secret_test_token"
    seen_tokens: list[str] = []

    def fake_api_import(url, token, **kwargs):
        seen_tokens.append(token)
        bp = {
            "schema": "blueprint-studio/2",
            "meta": {"name": "Remote", "slug": "remote", "version": "1.0.0"},
            "pages": [
                {
                    "id": "pg1",
                    "name": "Page 1",
                    "nodes": [
                        {
                            "id": "f1",
                            "type": "frame",
                            "name": "Hero",
                            "x": 0,
                            "y": 0,
                            "w": 800,
                            "h": 600,
                            "role": "slide",
                            "children": [],
                        }
                    ],
                }
            ],
        }
        return bp, ["Imported Figma (rest): 1 page(s), 1 frame(s) from Remote."]

    monkeypatch.setattr(figma_mod, "figma_api_import", fake_api_import)

    # 1. Missing env var fails cleanly
    monkeypatch.delenv("FIGMA_TOKEN", raising=False)
    rc_missing = cli.main(["figma", "url", "AbC1234567890", "--out", str(tmp_path / "m"), "--json"])
    assert rc_missing == 1
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False
    assert "FIGMA_TOKEN" in err["error"]["message"]

    # 2. Reads from FIGMA_TOKEN env var and never leaks token
    monkeypatch.setenv("FIGMA_TOKEN", secret_token)
    out_env = tmp_path / "out_env"
    rc_env = cli.main(["figma", "url", "AbC1234567890", "--out", str(out_env), "--no-reference", "--json"])
    assert rc_env == 0
    stdout_env = capsys.readouterr().out
    assert secret_token not in stdout_env
    res_env = json.loads(stdout_env)
    assert res_env["ok"] is True
    assert Path(res_env["blueprintPath"]).is_file()
    assert secret_token not in Path(res_env["blueprintPath"]).read_text(encoding="utf-8")
    assert secret_token not in Path(res_env["reportPath"]).read_text(encoding="utf-8")

    # 3. Reads from --token-stdin even when env var is unset
    monkeypatch.delenv("FIGMA_TOKEN", raising=False)
    monkeypatch.setattr("sys.stdin", io.StringIO(f"  {secret_token}\n"))
    out_stdin = tmp_path / "out_stdin"
    rc_stdin = cli.main(
        ["figma", "url", "AbC1234567890", "--token-stdin", "--out", str(out_stdin), "--no-reference", "--json"]
    )
    assert rc_stdin == 0
    stdout_stdin = capsys.readouterr().out
    assert secret_token not in stdout_stdin
    assert seen_tokens == [secret_token, secret_token]


def test_json_import_requires_explicit_figma_flag(tmp_path: Path, capsys) -> None:
    doc = {
        "name": "Synthetic",
        "document": {
            "children": [
                {
                    "id": "0:1",
                    "type": "CANVAS",
                    "name": "Page 1",
                    "children": [
                        {
                            "id": "1:1",
                            "type": "FRAME",
                            "name": "Hero",
                            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 800, "height": 600},
                            "fills": [{"type": "SOLID", "color": {"r": 1, "g": 1, "b": 1}}],
                            "children": [],
                        }
                    ],
                }
            ]
        },
    }
    source = tmp_path / "export.json"
    source.write_text(json.dumps(doc), encoding="utf-8")

    rc_plain = cli.main(["import", str(source), "--out", str(tmp_path / "plain"), "--json"])
    assert rc_plain == 1
    plain = json.loads(capsys.readouterr().out)
    assert plain["ok"] is False
    assert "--figma-json" in plain["error"]["message"]

    rc_figma = cli.main(
        ["import", str(source), "--figma-json", "--out", str(tmp_path / "figma"), "--json"]
    )
    assert rc_figma == 0
    figma = json.loads(capsys.readouterr().out)
    assert figma["ok"] is True
    assert figma["format"] == "figma-json"
    assert Path(figma["blueprintPath"]).is_file()


def test_agent_import_validation_failure_sets_ok_false(tmp_path: Path, monkeypatch) -> None:
    src = _make_pptx(tmp_path / "invalid.pptx")
    invalid_bp = {
        "schema": "blueprint-studio/2",
        "meta": {"name": "Invalid", "slug": "invalid", "version": "1.0.0"},
        "pages": [],
    }
    monkeypatch.setattr(
        "blueprint_studio.importer.import_document",
        lambda *args, **kwargs: (invalid_bp, ["Synthetic invalid import"]),
    )
    result = agent.run("import", file=str(src))
    assert result["ok"] is False
    assert result["error"]["type"] == "ValidationError"
    assert result["validation"]["ok"] is False


def test_agent_import_and_failure_cases(tmp_path: Path, capsys) -> None:
    # Missing file
    res_missing = agent.run("import", file=str(tmp_path / "missing.pptx"))
    assert res_missing["ok"] is False
    assert res_missing["error"]["type"] == "FileNotFoundError"

    # Unsupported extension
    bad_file = tmp_path / "legacy.ppt"
    bad_file.write_bytes(b"legacy")
    res_bad = agent.run("import", file=str(bad_file))
    assert res_bad["ok"] is False
    assert "Unsupported" in res_bad["error"]["message"]

    # Successful agent CLI import with staging
    src = _make_pptx(tmp_path / "agent_deck.pptx")
    out_dir = tmp_path / "agent_out"
    rc = agent.main(["import", str(src), "--out", str(out_dir), "--pretty"])
    assert rc == 0
    out_json = json.loads(capsys.readouterr().out)
    assert out_json["ok"] is True
    assert Path(out_json["blueprintPath"]).is_file()
