"""The optional research CLI must boot from the repository root."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_cli_boots_from_repo_root():
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "vectorbt_scan.py"), "--help"],
        cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert "vectorbt parameter scan" in r.stdout
