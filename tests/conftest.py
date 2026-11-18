"""Shared skip rule for tests that need the local research data dump.

A fresh Git clone contains no `data/` (it is 298 MB and gitignored) and no
SQLite database. Those tests are marked `@pytest.mark.realdata` and are skipped
with an explicit reason instead of failing for colleagues who only want to run
the hermetic suite.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_DATA = (
    "data/processed/panel_v2.parquet",
    "data/raw/gold_daily.csv",
    "data/processed/oos_proba_h3.parquet",
    "live/paper.db",
)


def pytest_collection_modifyitems(config, items):
    missing = [p for p in REQUIRED_DATA if not (ROOT / p).exists()]
    if not missing:
        return
    skip = pytest.mark.skip(reason="requires local research data: " + ", ".join(missing))
    for item in items:
        if "realdata" in item.keywords:
            item.add_marker(skip)
