"""Small guards for the repository baseline and Phase 16 validator regression."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src" / "models"))

import phase16_validate as validator


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def test_phase16_validator_and_scratch_helper_parse() -> None:
    # The one-off root scratch helper (check_shetaran.py) was removed in the
    # 2026-12 repo cleanup; the phase16 validator itself must still parse.
    _parse(ROOT / "src/models/phase16_validate.py")


def test_phase16_thresholds_remain_explicit_and_conservative() -> None:
    tree = _parse(ROOT / "src/models/phase16_validate.py")
    assignments = {
        node.targets[0].id: ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id.startswith("MAX_")
    }
    assert assignments == {
        "MAX_MISSING_CELLS_PCT": 10.0,
        "MAX_BAD_VALUES": 0,
        "MAX_LEVEL_ORDER_VIOL": 0,
        "MAX_STRICT_CROSS_PCT": 1.0,
        "MAX_SYNC_STALE_PCT": 2.0,
        "MAX_SYNC_AGE_P95_S": 60.0,
    }


def test_cell_anomalies_are_addressable_and_unknown_sessions_are_masked() -> None:
    anomaly = validator._cell_anomaly("فملی", "20220315", id="l2-test", severity="low")
    assert anomaly["sym"] == "فملی"
    assert anomaly["day"] == "20220315"

    ctx = {
        "l2_missing": [],
        "tp_missing": [],
        "l2": {"فملی": {"20220315": {"masked_invalid_events": 0}}},
        "sync_detail": {"فملی": {"20220315": {
            "n_hole": 0, "stale_gt120_pct": None, "age_p95_s": None,
        }}},
        "market_open": {"20220315": None},
    }
    masks = validator.masks_for("فملی", "20220315", ctx)
    assert masks["session"] is False
    assert masks["coverage"] is False


def test_write_masks_file_attaches_cell_anomalies(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(validator, "PILOT", {"فملی": "unused"})
    monkeypatch.setattr(validator, "PILOT_DAYS", ["20220315"])
    monkeypatch.setattr(validator, "P16", tmp_path)
    anomaly = validator._cell_anomaly("فملی", "20220315", id="l2-test", severity="low")
    ctx = {
        "l2_missing": [],
        "tp_missing": [],
        "l2": {"فملی": {"20220315": {"masked_invalid_events": 0}}},
        "sync_detail": {"فملی": {"20220315": {
            "n_hole": 0, "stale_gt120_pct": None, "age_p95_s": None,
        }}},
        "market_open": {"20220315": True},
        "anom": [anomaly, {"id": "global-only", "severity": "info"}],
    }

    output = validator.write_masks_file(ctx)
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["فملی_20220315"]["anomalies"] == [anomaly]
