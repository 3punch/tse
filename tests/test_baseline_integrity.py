"""Small guards for the repository baseline and Phase 16 validator regression."""

from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _validator(tmp_path):
    path = ROOT / "src/models/phase16_validate.py"
    spec = importlib.util.spec_from_file_location("phase16_validate_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.P16 = tmp_path
    return mod


def test_phase16_validator_and_scratch_helper_parse() -> None:
    _parse(ROOT / "src/models/phase16_validate.py")
    _parse(ROOT / "check_shetaran.py")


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


def test_coverage_masks_keep_anomalies_and_reject_unknown_session(tmp_path):
    mod = _validator(tmp_path)
    sym, day = next(iter(mod.PILOT)), mod.PILOT_DAYS[0]
    cell = f"{sym}_{day}"
    ctx = {
        "l2": {s: {d: {} for d in mod.PILOT_DAYS} for s in mod.PILOT},
        "sync_detail": {s: {d: {} for d in mod.PILOT_DAYS} for s in mod.PILOT},
        "market_open": {d: None for d in mod.PILOT_DAYS},
        "l2_missing": [], "tp_missing": [],
        "anom": [{"sym": sym, "day": day, "id": f"l2-dup-rows {cell}", "n": 2}],
    }
    out = mod.write_masks_file(ctx)
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload[cell]["coverage"]["session"] is False
    assert payload[cell]["anomalies"][0]["id"] == f"l2-dup-rows {cell}"
