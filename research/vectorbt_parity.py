"""Parity report: vectorbt exploratory engine vs current reference backtester.

This module imports the project's plain-pandas reference backtest, never the
live runtime. It reports timing, cost, and return differences. It does not
declare either engine correct and never writes to the reference leaderboard.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from research.vectorbt_scan import (
    LABEL,
    UNSUPPORTED,
    ScanConfig,
    run_strategy,
)

ROOT = Path(__file__).resolve().parent.parent


def reference_run(close: pd.DataFrame, open_: pd.DataFrame,
                  *, cost_rt: float) -> dict:
    """Load the current isolated reference backtester without importing live."""
    import importlib.util
    path = ROOT / "scripts" / "backtest_momentum.py"
    spec = importlib.util.spec_from_file_location("reference_momentum", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.COST_RT = float(cost_rt)
    return mod.run(close, open_)


def parity(close: pd.DataFrame, open_: pd.DataFrame, gold: pd.Series, *,
           lookback: int = 5, quantile: float = 0.90, hold: int = 3,
           cost_rt: float = 0.0125, seed: int = 42) -> dict[str, Any]:
    cfg = ScanConfig(cost_round_trip=cost_rt, seed=seed)
    vb = run_strategy(close, open_, gold, lookback=lookback,
                      quantile=quantile, hold=hold, cfg=cfg)
    ref = reference_run(close, open_, cost_rt=cost_rt)
    ref_eq = ref["equity"].reindex(vb["equity_vs_gold"].index).ffill()
    ref_gold = gold.reindex(ref_eq.index).ffill()
    ref_gold = ref_gold / ref_gold.iloc[0]
    ref_vs_gold = (ref_eq / ref_gold).dropna()

    first_ref = ref["trades"]["entry"].iloc[0] if len(ref["trades"]) else None
    vb_orders = vb["orders"]
    first_vbt = vb_orders["Timestamp"].iloc[0] if len(vb_orders) else None
    return {
        "label": LABEL,
        "verdict": "PARITY_NOT_CLAIMED",
        "configuration": {"lookback": lookback, "quantile": quantile,
                          "hold": hold, "cost_rt": cost_rt, "seed": seed},
        "timing": {
            "reference_first_decision": str(first_ref),
            "vectorbt_first_fill": str(first_vbt),
            "reference_rule": "decision(t) -> fill(t+1 open)",
            "vectorbt_rule": "signals shifted by 1 -> fill(t+1 open)",
        },
        "cost": {
            "reference": "1.25% charged once at exit",
            "vectorbt": "0.625% entry + 0.625% exit proportional fees",
            "vectorbt_slippage": 0.0,
            "exact_match": False,
            "note": "mathematically different compounding; reported, not hidden",
        },
        "returns": {
            "reference_vs_gold_final": round(float(ref_vs_gold.iloc[-1] - 1), 8)
            if len(ref_vs_gold) else None,
            "vectorbt_vs_gold_final": round(float(vb["equity_vs_gold"].iloc[-1] - 1), 8),
            "reference_trades": len(ref["trades"]),
            "vectorbt_orders": len(vb_orders),
        },
        "unsupported": list(UNSUPPORTED),
        "screening_only": True,
        "reference_leaderboard_entry": False,
    }
