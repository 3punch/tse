"""No-lookahead backtest for the gold-relative arbitrage proxy.

This is deliberately **not** a NAV backtest: the project does not have a NAV
history. It measures the one thing the local store can measure — a gold ETF (or
an IME gold fund) versus the free-market 18k gold price — and answers whether
the discount signal survives realistic execution and costs.

Rules:
* signal is computed at close t;
* entry is the next session's close, never the signal close;
* exit is entry + `horizon` sessions;
* signals may not overlap;
* `cost_pct` is a round-trip cost, subtracted from every trade.

The output is evidence, not a recommendation. A thin positive mean is reported
as `thin_edge`, not as a green light.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
GOLD_PATH = ROOT / "data" / "raw" / "tgju" / "geram18.parquet"
IME_PATH = ROOT / "data" / "raw" / "tgju" / "ime_funds_all.parquet"
BARS_DIR = ROOT / "final_5min"


def _daily_gold(path: Path | str | None = None) -> pd.Series:
    df = pd.read_parquet(path or GOLD_PATH)
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"])
        df = df.set_index("date")
    else:
        df.index = pd.to_datetime(df.index)
    return df["close"].astype(float).sort_index().rename("gold")


def _daily_etf(symbol: str, bars_dir: Path | str | None = None) -> pd.Series:
    d = Path(bars_dir) if bars_dir else BARS_DIR
    df = pd.read_parquet(d / f"{symbol}.parquet", columns=["DateTime", "Close"])
    df["date"] = pd.to_datetime(df["DateTime"]).dt.normalize()
    return (df.groupby("date")["Close"].last().astype(float)
            .sort_index().rename("etf"))


def _daily_ime(fund: str, path: Path | str | None = None) -> pd.Series:
    df = pd.read_parquet(path or IME_PATH)
    df = df[df["fund"] == fund].copy()
    df["date"] = pd.to_datetime(df["date"])
    return (df.set_index("date")["close"].astype(float)
            .sort_index().rename("etf"))


def build_series(*, kind: str = "etf", symbol: str = "عیار",
                 fund: str = "ime_fund_ayar",
                 bars_dir: Path | str | None = None,
                 gold_path: Path | str | None = None,
                 ime_path: Path | str | None = None) -> pd.DataFrame:
    gold = _daily_gold(gold_path)
    if kind == "ime":
        etf = _daily_ime(fund, ime_path)
    elif kind == "etf":
        etf = _daily_etf(symbol, bars_dir)
    else:
        raise ValueError("kind must be 'etf' or 'ime'")
    return pd.concat([etf, gold], axis=1).dropna().sort_index()


def _verdict(n: int, net_mean: float, t_stat: float | None) -> str:
    if n < 20:
        return "not_enough_evidence"
    if net_mean <= 0:
        return "loses_after_costs"
    if net_mean < 1.5:
        return "thin_edge"
    if t_stat is None or t_stat < 2:
        return "not_significant"
    return "candidate_for_paper"


def run_backtest(series: pd.DataFrame, *, z_window: int = 60,
                 entry_z: float = 2.0, horizon: int = 10,
                 cost_pct: float = 2.5) -> dict:
    """Run the no-lookahead, non-overlapping version of the signal."""
    if not {"etf", "gold"}.issubset(series.columns):
        raise ValueError("series must contain etf and gold columns")
    if z_window < 10 or horizon < 1:
        raise ValueError("z_window must be >= 10 and horizon >= 1")

    df = series.dropna().sort_index().copy()
    df["ratio"] = df["etf"] / df["gold"]
    roll = df["ratio"].rolling(z_window)
    df["z"] = (df["ratio"] - roll.mean()) / roll.std()

    trades = []
    last_exit = -1
    for i in range(z_window, len(df) - horizon - 1):
        if i <= last_exit or not np.isfinite(df["z"].iloc[i]):
            continue
        if df["z"].iloc[i] > -abs(entry_z):
            continue
        entry_i, exit_i = i + 1, i + 1 + horizon
        if exit_i >= len(df):
            break
        etf_ret = df["etf"].iloc[exit_i] / df["etf"].iloc[entry_i] - 1
        gold_ret = df["gold"].iloc[exit_i] / df["gold"].iloc[entry_i] - 1
        gross = (etf_ret - gold_ret) * 100
        trades.append({
            "signal_date": df.index[i].date().isoformat(),
            "entry_date": df.index[entry_i].date().isoformat(),
            "exit_date": df.index[exit_i].date().isoformat(),
            "z": round(float(df["z"].iloc[i]), 3),
            "etf_return_pct": round(float(etf_ret * 100), 4),
            "gold_return_pct": round(float(gold_ret * 100), 4),
            "gross_pct": round(float(gross), 4),
            "net_pct": round(float(gross - cost_pct), 4),
        })
        last_exit = exit_i

    if trades:
        net = np.array([t["net_pct"] for t in trades], dtype=float)
        gross = np.array([t["gross_pct"] for t in trades], dtype=float)
        mean_net = float(net.mean())
        t_stat = (float(net.mean() / (net.std(ddof=1) / np.sqrt(len(net))))
                  if len(net) > 1 and net.std(ddof=1) > 0 else None)
        first, last = trades[0]["entry_date"], trades[-1]["exit_date"]
    else:
        mean_net, t_stat, first, last = 0.0, None, None, None

    summary = {
        "trades": len(trades),
        "gross_mean_pct": round(float(np.mean([t["gross_pct"] for t in trades])), 4)
        if trades else 0.0,
        "net_mean_pct": round(mean_net, 4),
        "median_net_pct": round(float(np.median([t["net_pct"] for t in trades])), 4)
        if trades else 0.0,
        "hit_rate_pct": round(100 * float(np.mean([t["net_pct"] > 0 for t in trades])), 1)
        if trades else 0.0,
        "t_stat": round(t_stat, 3) if t_stat is not None else None,
        "cost_pct": cost_pct,
        "entry_z": -abs(entry_z),
        "horizon_sessions": horizon,
        "z_window": z_window,
        "first_entry": first,
        "last_exit": last,
        "verdict": _verdict(len(trades), mean_net, t_stat),
    }
    return {
        "ok": True,
        "summary": summary,
        "trades": trades,
        "note": ("پروکسی ETF/صندوق طلا در برابر طلای ۱۸ عیار است، نه NAV واقعی. "
                 "ورود در Close روز بعد و خروج پس از افق نگهداری اعمال شده؛ "
                 "سیگنال های هم پوشان حذف شده اند."),
    }
