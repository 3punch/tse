"""Exploratory vectorbt scanner for the frozen TSE research panel.

This module is deliberately isolated from `live`, the paper broker, and the
reference backtester. It never imports vectorbt until a function is called, so
the project runtime does not acquire a vectorbt dependency.

Hard contract
-------------
* A signal computed from data up to session ``t`` is shifted by one session and
  filled at session ``t+1`` OPEN. This matches the reference entry/exit rule.
* ``fees`` is a per-side fraction; the project's 1.25% round trip is split into
  0.625% on entry and 0.625% on exit by default.
* Slippage, halt/limit no-fill, order-book queue risk, and participation caps
  are NOT represented. They are listed as unsupported in every report.
* Results are labelled EXPLORATORY / UNVALIDATED and must not enter the
  reference leaderboard.
"""

from __future__ import annotations

import hashlib
import json
import platform
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
PANEL_PATH = ROOT / "data" / "processed" / "panel_v2.parquet"
GOLD_PATH = ROOT / "data" / "raw" / "tgju" / "mesghal.parquet"

LABEL = "EXPLORATORY / UNVALIDATED"
SUPPORTED = [
    "cross-sectional momentum signal from close <= t",
    "entry and exit at next session open via shifted signals",
    "long-only, one unit of notional per symbol",
    "per-side proportional fees",
    "gold (mesghal) as numeraire",
]
UNSUPPORTED = [
    "halted symbol no-fill",
    "price-limit/lock no-fill",
    "order-book queue position",
    "participation cap / finite liquidity",
    "project slippage rule 5bp + 0.25*range_pct*0.20",
    "exact portfolio cash sharing of the reference backtester",
    "paper-order audit trail and rule_hash",
    "any claim of profitability or validation",
]


@dataclass
class ScanConfig:
    """Explicit, replayable scan inputs."""

    lookbacks: list[int] = field(default_factory=lambda: [3, 5, 10])
    quantiles: list[float] = field(default_factory=lambda: [0.85, 0.90, 0.95])
    holds: list[int] = field(default_factory=lambda: [1, 3, 5])
    cost_round_trip: float = 0.0125
    slippage: float = 0.0
    init_cash: float = 1.0
    objective: str = "excess_cagr_vs_gold"
    seed: int = 42
    train_end: str | None = None
    test_start: str | None = None
    freq: str = "1D"
    trading_days: int = 240


def _vbt():
    try:
        import vectorbt as vbt
    except ImportError as e:                                    # pragma: no cover
        raise RuntimeError(
            "vectorbt is optional. Install research extras first: "
            "pip install -r requirements-research.txt") from e
    return vbt


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_panel(path: Path = PANEL_PATH) -> tuple[pd.DataFrame, pd.DataFrame]:
    p = pd.read_parquet(path, columns=["session_date", "symbol", "open", "close"])
    p["session_date"] = pd.to_datetime(p["session_date"])
    close = p.pivot(index="session_date", columns="symbol", values="close").sort_index()
    open_ = p.pivot(index="session_date", columns="symbol", values="open").sort_index()
    return close, open_


def load_gold(path: Path = GOLD_PATH) -> pd.Series:
    g = pd.read_parquet(path, columns=["close"])
    g.index = pd.to_datetime(g.index)
    return g["close"].sort_index()


def _scores(close: pd.DataFrame, lookback: int) -> pd.DataFrame:
    if lookback < 1:
        raise ValueError("lookback must be >= 1")
    mom = close / close.shift(lookback) - 1
    excess = mom.sub(mom.mean(axis=1), axis=0)
    above = (close > close.rolling(lookback).mean()).astype(float)
    score = excess.rank(axis=1, pct=True) * 0.75 + above.rank(axis=1, pct=True) * 0.25
    return score.dropna(how="all")


def _signals(score: pd.DataFrame, quantile: float, hold: int
             ) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Entry/exit decisions at t, then explicitly shifted to execution at t+1."""
    top = score.eq(score.max(axis=1), axis=0) & score.ge(
        score.quantile(quantile, axis=1), axis=0)
    entries = top.fillna(False)
    exits = pd.DataFrame(False, index=score.index, columns=score.columns)

    open_pos = {s: 0 for s in score.columns}
    for i, ts in enumerate(score.index):
        row = entries.loc[ts]
        for sym in score.columns:
            if open_pos[sym] > 0 and i - open_pos[sym] >= hold:
                exits.at[ts, sym] = True
                open_pos[sym] = 0
            if bool(row.get(sym, False)) and open_pos[sym] == 0:
                open_pos[sym] = i + 1
    # A decision at t can only be filled at the next session's open.
    return (entries.shift(1).astype("boolean").fillna(False).astype(bool),
            exits.shift(1).astype("boolean").fillna(False).astype(bool))


def run_strategy(close: pd.DataFrame, open_: pd.DataFrame, gold: pd.Series, *,
                 lookback: int, quantile: float, hold: int,
                 cfg: ScanConfig) -> dict:
    """Run one parameter tuple with explicit next-open execution and fees."""
    vbt = _vbt()
    common = close.index.intersection(open_.index)
    c, o = close.loc[common], open_.loc[common]
    score = _scores(c, lookback)
    entries, exits = _signals(score, quantile, hold)
    entries = entries.reindex(c.index).astype("boolean").fillna(False).astype(bool)
    exits = exits.reindex(c.index).astype("boolean").fillna(False).astype(bool)

    pf = vbt.Portfolio.from_signals(
        close=c, entries=entries, exits=exits, price=o,
        size=np.inf, direction="longonly",
        fees=float(cfg.cost_round_trip) / 2.0,
        slippage=float(cfg.slippage),
        init_cash=float(cfg.init_cash),
        freq=cfg.freq, seed=cfg.seed,
    )
    value = pf.value()
    equity = value.iloc[:, 0] if isinstance(value, pd.DataFrame) else value
    equity = equity / equity.iloc[0]

    g = gold.reindex(equity.index).ffill().dropna()
    g = g.reindex(equity.index).ffill()
    g = g / g.iloc[0]
    rel = (equity / g).dropna()
    if rel.empty or len(rel) < 2:
        raise ValueError("no overlapping strategy/gold observations")
    years = max((rel.index[-1] - rel.index[0]).days / 365.25, 1e-9)
    total = float(rel.iloc[-1] - 1)
    rel_cagr = float(rel.iloc[-1] ** (1 / years) - 1)
    gold_cagr = float(g.iloc[-1] ** (1 / years) - 1)
    rr = rel.pct_change().dropna()
    vol = float(rr.std() * np.sqrt(cfg.trading_days))
    sharpe = float(rr.mean() * cfg.trading_days / vol) if vol > 0 else 0.0
    maxdd = float((rel / rel.cummax() - 1).min())
    orders = pf.orders.records_readable
    return {
        "lookback": int(lookback), "quantile": float(quantile), "hold": int(hold),
        "total_vs_gold": round(total, 8),
        "excess_cagr_vs_gold": round(rel_cagr, 8),
        "gold_cagr": round(gold_cagr, 8),
        "sharpe_vs_gold": round(sharpe, 8),
        "maxdd_vs_gold": round(maxdd, 8),
        "n_orders": len(orders),
        "orders": orders,
        "equity_vs_gold": rel,
    }


def _objective(result: dict, name: str) -> float:
    if name not in result:
        raise ValueError(f"unknown objective: {name}")
    return float(result[name])


def _clean_results(results: list[dict]) -> list[dict]:
    out = []
    for r in results:
        rr = {k: v for k, v in r.items() if k not in {"orders", "equity_vs_gold"}}
        out.append(rr)
    return out


def scan(close: pd.DataFrame, open_: pd.DataFrame, gold: pd.Series,
         cfg: ScanConfig, *, train_only: bool = True) -> dict:
    """Grid scan. Parameter selection uses training data only."""
    idx = close.index
    train_end = pd.Timestamp(cfg.train_end) if cfg.train_end else None
    test_start = pd.Timestamp(cfg.test_start) if cfg.test_start else None
    train_idx = idx[idx <= train_end] if train_end is not None else idx
    if test_start is not None:
        train_idx = train_idx[train_idx < test_start]
    min_train = max(cfg.lookbacks) + 2
    if len(train_idx) < min_train:
        raise ValueError(
            f"not enough training sessions: {len(train_idx)} < {min_train}")

    results = []
    for lb in cfg.lookbacks:
        for q in cfg.quantiles:
            for h in cfg.holds:
                r = run_strategy(close.loc[train_idx], open_.loc[train_idx],
                                 gold, lookback=lb, quantile=q, hold=h, cfg=cfg)
                results.append(r)
    best = max(results, key=lambda r: _objective(r, cfg.objective))
    out = {
        "label": LABEL,
        "purpose": "parameter screening only; not a validation result",
        "selection": {
            "objective": cfg.objective,
            "used_test_or_oos_for_selection": False,
            "train_start": str(train_idx[0].date()),
            "train_end": str(train_idx[-1].date()),
            "train_sessions": len(train_idx),
        },
        "best": {k: v for k, v in best.items()
                 if k not in {"orders", "equity_vs_gold"}},
        "results": _clean_results(results),
    }
    return out


def evaluate_holdout(close: pd.DataFrame, open_: pd.DataFrame, gold: pd.Series,
                     cfg: ScanConfig, best: dict) -> dict:
    """One-shot diagnostic after selection. Never feeds back into selection."""
    start = pd.Timestamp(cfg.test_start) if cfg.test_start else None
    if start is None:
        return {"status": "NOT_RUN", "reason": "no test_start provided",
                "used_for_selection": False}
    idx = close.index[close.index >= start]
    min_holdout = max(cfg.lookbacks) + 2
    if len(idx) < min_holdout:
        return {"status": "NOT_RUN", "reason": "not enough holdout sessions",
                "used_for_selection": False}
    r = run_strategy(close.loc[idx], open_.loc[idx], gold,
                     lookback=best["lookback"], quantile=best["quantile"],
                     hold=best["hold"], cfg=cfg)
    return {"status": "DIAGNOSTIC_ONLY", "used_for_selection": False,
            **{k: v for k, v in r.items()
               if k not in {"orders", "equity_vs_gold"}}}


def walk_forward(close: pd.DataFrame, open_: pd.DataFrame, gold: pd.Series,
                 cfg: ScanConfig, *, fold_years: int = 1) -> dict:
    """Expanding-window walk-forward. Each fold selects on its train only."""
    if fold_years < 1:
        raise ValueError("fold_years must be >= 1")
    if cfg.test_start is None:
        return {"status": "NOT_RUN", "reason": "no test_start provided",
                "used_for_selection": False}
    start = pd.Timestamp(cfg.test_start)
    folds = []
    for year in range(start.year, close.index[-1].year + 1, fold_years):
        test_start = pd.Timestamp(f"{year}-01-01")
        test_end = pd.Timestamp(f"{year + fold_years}-01-01") - pd.Timedelta(days=1)
        test_idx = close.index[(close.index >= test_start) & (close.index <= test_end)]
        train_idx = close.index[close.index < test_start]
        min_train = max(cfg.lookbacks) + 2
        if len(train_idx) < min_train or len(test_idx) < 2:
            continue
        fold_cfg = ScanConfig(**{**asdict(cfg), "train_end": str(train_idx[-1].date()),
                                 "test_start": str(test_start.date())})
        selected = scan(close.loc[train_idx], open_.loc[train_idx], gold, fold_cfg)
        diag = evaluate_holdout(close, open_, gold, fold_cfg, selected["best"])
        folds.append({
            "test_start": str(test_start.date()),
            "test_end": str(test_end.date()),
            "train_sessions": len(train_idx),
            "test_sessions": len(test_idx),
            "selected": selected["best"],
            "diagnostic": diag,
        })
    return {
        "status": "DIAGNOSTIC_ONLY" if folds else "NOT_RUN",
        "fold_years": int(fold_years),
        "used_for_selection": False,
        "note": "each fold picks parameters on prior data only; diagnostics never feed back",
        "folds": folds,
    }


def make_report(close: pd.DataFrame, open_: pd.DataFrame, gold: pd.Series, cfg: ScanConfig,
                *, panel_path: Path = PANEL_PATH, gold_path: Path = GOLD_PATH,
                as_of: str | None = None) -> dict:
    """Build a fully labelled, reproducible run report."""
    scan_out = scan(close, open_, gold, cfg)
    holdout = evaluate_holdout(close, open_, gold, cfg, scan_out["best"])
    try:
        vbt_version = _vbt().__version__
    except Exception:                                            # noqa: BLE001
        vbt_version = "unavailable"
    payload = {
        "label": LABEL,
        "as_of": as_of or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "generated_by": "research.vectorbt_scan",
        "runtime_isolated": True,
        "research_verdict_unchanged": True,
        "versions": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "pandas": pd.__version__,
            "vectorbt": str(vbt_version),
        },
        "data": {
            "panel": str(panel_path),
            "panel_sha256": sha256_file(panel_path),
            "gold": str(gold_path),
            "gold_sha256": sha256_file(gold_path),
            "period_start": str(close.index[0].date()),
            "period_end": str(close.index[-1].date()),
            "n_symbols": int(close.shape[1]),
            "n_sessions": len(close),
        },
        "config": asdict(cfg),
        "assumptions": {
            "supported": SUPPORTED,
            "unsupported": UNSUPPORTED,
            "execution": "signal(t) -> order(t+1, OPEN)",
            "fees": f"{cfg.cost_round_trip:.6f} round trip, split per side",
            "slippage": float(cfg.slippage),
            "numeraire": "gold / mesghal",
        },
        "scan": scan_out,
        "holdout": holdout,
        "limitations": [
            "Not part of the reference leaderboard.",
            "No OOS/test data was used for parameter selection.",
            "Cross-sectional independence overstates tradability; no cash sharing.",
            "TSE microstructure gates are unsupported.",
        ],
    }
    canonical = json.dumps(
        {k: v for k, v in payload.items() if k != "as_of"},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload["report_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return payload


def write_report(report: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2,
                               allow_nan=False) + "\n", encoding="utf-8")
