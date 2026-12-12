"""Structural checks for the repository's portable Agent Skills."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / ".agents" / "skills"
EXPECTED = {
    "smart-import",
    "pptx-import",
    "word-import",
    "html-import",
    "pdf-import",
    "figma-import",
    "xlsx-import",
    "slide-dataflow-infer",
}


def _skill_path(name: str) -> Path:
    return SKILLS / name / "SKILL.md"


def test_expected_import_skills_exist() -> None:
    assert {p.parent.name for p in SKILLS.glob("*/SKILL.md")} >= EXPECTED


def test_skill_frontmatter_and_body() -> None:
    for name in sorted(EXPECTED):
        path = _skill_path(name)
        text = path.read_text(encoding="utf-8")
        assert text.startswith("---\n"), f"{name}: missing frontmatter"
        _, raw_frontmatter, body = text.split("---", 2)
        meta = yaml.safe_load(raw_frontmatter)
        assert meta["name"] == name
        assert len(str(meta.get("description") or "")) >= 60
        assert "model" not in meta, f"{name}: do not pin a model in portable skill frontmatter"
        assert "## Workflow" in body
        assert "## Verification" in body
        assert "## Output contract" in body


def test_relative_markdown_links_resolve() -> None:
    link_pattern = re.compile(r"\[[^]]*\]\(([^)]+)\)")
    for path in SKILLS.glob("*/SKILL.md"):
        for target in link_pattern.findall(path.read_text(encoding="utf-8")):
            if target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            clean = target.split("#", 1)[0]
            if not clean:
                continue
            assert (path.parent / clean).resolve().exists(), f"{path}: broken link {target}"


def test_pptx_is_the_reference_priority() -> None:
    readme = (SKILLS / "README.md").read_text(encoding="utf-8")
    assert readme.index("[pptx-import]") < readme.index("[word-import]")
    assert readme.index("[word-import]") < readme.index("[html-import]")
    assert readme.index("[html-import]") < readme.index("[pdf-import]")
    assert readme.index("[pdf-import]") < readme.index("[figma-import]")
    assert readme.index("[figma-import]") < readme.index("[xlsx-import]")
