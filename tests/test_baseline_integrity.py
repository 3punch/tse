"""Small guards for the repository baseline and Phase 16 validator regression."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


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
