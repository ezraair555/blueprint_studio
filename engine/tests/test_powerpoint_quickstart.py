"""Keep the copy/paste PowerPoint onboarding lab working."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "examples" / "powerpoint_quickstart.py"


def test_quickstart_links_once_and_refills_two_periods(tmp_path: Path) -> None:
    root = tmp_path / "orders"
    env = {**os.environ, "PYTHONPATH": str(REPO / "engine")}

    def run(*args: str) -> str:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *args], cwd=REPO, env=env,
            capture_output=True, text=True, timeout=45, check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    run("seed", str(root))
    original = root / "orders_template.pptx"
    before = original.read_bytes()
    assert "Workbench KPI suggestion: KPI.Orders" in run("link", str(root))
    for period, expected in (("2025-01", 120), ("2025-02", 150)):
        log = run("run", str(root), "--period", period)
        assert f"Verified {period}: Orders={expected}" in log
        assert (root / "reports" / f"orders-{period}.pptx").is_file()
    assert original.read_bytes() == before
