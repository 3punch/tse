"""Wrapper model on 13 years of TGJU data (2013-07 .. 2026-10).

coin = sekee (Emami, 7.3197 g fine gold)
18k  = geram18 (per gram, 0.750 fine)

Both are quoted rial prices, so the relative value is unit-free once normalised
per gram of fine gold:

    ratio  = (coin / 7.3197) / (geram18 / 0.750)
    spread = log(ratio)

Hold the coin when the spread is rising (momentum) or cheap (value); otherwise
hold 18k. The benchmark is holding 18k, which is the gold leg.

No look-ahead: every signal uses data up to t-1 only.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

COIN_FINE = 8.133 * 0.900
G18_FINE = 0.750


def load() -> pd.DataFrame:
    coin = pd.read_parquet("data/raw/tgju/sekee.parquet")["close"].rename("coin")
    g18 = pd.read_parquet("data/raw/tgju/geram18.parquet")["close"].rename("g18")
    d = pd.concat([coin, g18], axis=1).dropna()
    d = d[d.index >= "2013-07-22"]
    d["ratio"] = (d["coin"] / COIN_FINE) / (d["g18"] / G18_FINE)
    d["spread"] = np.log(d["ratio"])
    d["ret_coin"] = np.log(d["coin"]).diff()
    d["ret_g18"] = np.log(d["g18"]).diff()
    return d.dropna()


def signal(d: pd.DataFrame, mode: str, win: int, z_thr: float = 1.0) -> pd.Series:
    if mode == "momentum":
        return (d["spread"].diff(win) > 0).astype(float)
    # value: coin cheap relative to its own rolling mean -> long coin
    mu = d["spread"].rolling(win, min_periods=60).mean().shift(1)
    sd = d["spread"].rolling(win, min_periods=60).std().shift(1)
    z = (d["spread"] - mu) / sd
    return (z < -z_thr).astype(float)


def backtest(d: pd.DataFrame, pos: pd.Series, cost_rt: float, rebal: int = 5) -> pd.DataFrame:
    """pos=1 -> hold coin, 0 -> hold 18k. Weekly rebalance, cost on the switch."""
    pos = pos.shift(1)                       # decide on yesterday's close
    hold = pos.copy()
    idx = np.arange(len(d))
    mask = (idx % rebal) != 0
    hold[mask] = np.nan
    hold = hold.ffill().fillna(0.0)
    switch = hold.diff().abs().fillna(0.0)
    ret = hold * d["ret_coin"] + (1 - hold) * d["ret_g18"]
    pnl = ret - switch * cost_rt * 0.5       # one leg sold, one bought
    out = pd.DataFrame({"pnl": pnl, "pos": hold, "switch": switch})
    out["wealth"] = np.exp(pnl.cumsum())
    return out


def annual(o: pd.DataFrame, bench: pd.Series) -> pd.DataFrame:
    rows = []
    for y, g in o.groupby(o.index.year):
        b = bench.loc[g.index]
        rows.append({"year": y,
                     "strategy": np.exp(g["pnl"].sum()) - 1,
                     "bench_gold": np.exp(b.sum()) - 1,
                     "excess": np.exp(g["pnl"].sum()) - np.exp(b.sum()),
                     "switches": int(g["switch"].sum()),
                     "days_in_coin": float(g["pos"].mean())})
    return pd.DataFrame(rows)


def main() -> None:
    d = load()
    print(f"{len(d)} days  {d.index.min().date()} .. {d.index.max().date()}")
    print(f"spread: mean {d.spread.mean():+.3f} std {d.spread.std():.3f} "
          f"AC1 {d.spread.autocorr(1):.3f}\n")

    print("=" * 96)
    print("A. MOMENTUM (hold coin while spread rising)")
    print("=" * 96)
    for win in (20, 60):
        for cc in (0.005, 0.01):
            o = backtest(d, signal(d, "momentum", win), cc)
            a = annual(o, d["ret_g18"])
            tot = np.exp(o["pnl"].sum()) - 1
            bench = np.exp(d["ret_g18"].sum()) - 1
            pos_years = (a["excess"] > 0).mean()
            print(f"win={win:3d} cost={cc:.3f}  total {tot:+7.1%}  "
                  f"vs gold {tot-bench:+7.1%}  positive years {pos_years:.0%}  "
                  f"switches {int(o['switch'].sum())}")

    print("\n" + "=" * 96)
    print("B. VALUE (hold coin when cheap vs its own rolling mean)")
    print("=" * 96)
    for win in (120, 250):
        for cc in (0.005, 0.01):
            o = backtest(d, signal(d, "value", win, 1.0), cc)
            a = annual(o, d["ret_g18"])
            tot = np.exp(o["pnl"].sum()) - 1
            bench = np.exp(d["ret_g18"].sum()) - 1
            print(f"win={win:3d} cost={cc:.3f}  total {tot:+7.1%}  "
                  f"vs gold {tot-bench:+7.1%}  positive years {(a['excess']>0).mean():.0%}  "
                  f"switches {int(o['switch'].sum())}")

    print("\n" + "=" * 96)
    print("C. YEAR BY YEAR — momentum win=20, cost=1.0%")
    print("=" * 96)
    o = backtest(d, signal(d, "momentum", 20), 0.01)
    a = annual(o, d["ret_g18"])
    a["strategy"] = (a["strategy"] * 100).round(1)
    a["bench_gold"] = (a["bench_gold"] * 100).round(1)
    a["excess"] = (a["excess"] * 100).round(1)
    print(a.to_string(index=False))

    o.to_csv("fund_premium/wrapper_model_daily.csv")
    a.to_csv("fund_premium/wrapper_model_annual.csv", index=False)
    print("\nwrote fund_premium/wrapper_model_annual.csv")


if __name__ == "__main__":
    main()
