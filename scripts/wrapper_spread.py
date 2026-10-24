"""The wrapper spread: stay 100% in gold, switch between the two wrappers.

The insight this tests
----------------------
Every previous attempt fought gold's +63%/yr drift with a stock book and lost.
This one never leaves gold. It holds gold through one of two wrappers — the
Emami coin or 18k bullion (via a fund) — and switches to whichever is cheap
relative to the other.

    d_t = premium_coin_t - premium_18k_t          (both vs the same melt value)
    return of switching = change in d, minus switching costs

Because both legs are gold, the numeraire cancels: you keep gold's drift and
only trade the relative mispricing. That is the one structure where the
benchmark is not a 63% headwind.

Dev 2021-2024, 2025 evaluated once, 2026 descriptive.
Output: reports/wrapper_spread.md
"""
from __future__ import annotations

import numpy as np
import pandas as pd

OZ = 31.1035
COIN_FINE = 8.133 * 0.900      # 7.3197 g fine per Emami coin
G18_FINE = 0.750               # 18k = 750/1000 fine, price quoted per gram
WARMUP = 250
DEV_END = "2024-12-31"
COST_FUND_LEG = 0.0011875      # fund sell side (buy 0.116%, sell 0.11875%)


def load():
    m = pd.read_parquet("data/raw/iran_market_daily.parquet")
    m["d"] = pd.to_datetime(m["timestamp_tehran"]).dt.tz_localize(None).dt.normalize()
    m = m.sort_values("d").drop_duplicates("d").set_index("d")
    d = m[["coin_emami_irr_close", "gold_18k_irr_close",
           "gold_ounce_usd_close", "usd_irr_close"]].rename(columns={
        "coin_emami_irr_close": "coin", "gold_18k_irr_close": "g18",
        "gold_ounce_usd_close": "ounce", "usd_irr_close": "usd"}).dropna()
    melt_g = d["ounce"] / OZ * d["usd"]          # rial per gram of fine gold
    d["coin_prem"] = d["coin"] / (melt_g * COIN_FINE) - 1.0
    d["g18_prem"] = d["g18"] / (melt_g * G18_FINE) - 1.0
    d["spread"] = d["coin_prem"] - d["g18_prem"]
    return d


def zscore(s, warmup=WARMUP):
    """Rolling, not expanding: the premium is a trending series (AC1 0.985),
    an expanding mean lags it by years and never generates a signal."""
    mu = s.rolling(warmup, min_periods=120).mean().shift(1)
    sd = s.rolling(warmup, min_periods=120).std().shift(1)
    return (s - mu) / sd


def run(d, cost_coin_rt, z_in=1.0, z_out=0.25, mode="value", mom=20):
    """Hold the cheap wrapper. z<0 means the coin is cheap vs bullion.

    Position 1 = hold coin, 0 = hold 18k/fund. Switching costs are charged on
    the leg you sell and the leg you buy.
    """
    z = zscore(d["spread"])
    ret_diff = (np.log(d["coin"]).diff() - np.log(d["g18"]).diff()).fillna(0.0)

    if mode == "value":
        sig = -z                      # coin cheap vs bullion -> long coin
    else:
        sig = d["spread"].diff(mom)   # premium momentum -> long coin while rising

    pos = np.zeros(len(d))
    cur = 0
    sv = sig.to_numpy()
    for i, si in enumerate(sv):
        if np.isnan(si):
            pos[i] = cur
            continue
        if mode == "value":
            if cur == 0 and si > z_in:
                cur = 1
            elif cur == 1 and si < z_out:
                cur = 0
        else:
            if cur == 0 and si > 0:
                cur = 1
            elif cur == 1 and si <= 0:
                cur = 0
        pos[i] = cur

    switch = np.abs(np.diff(np.concatenate([[0], pos])))
    # cost per switch: sell one wrapper, buy the other
    # coin leg costs the dealer spread; fund leg costs the fund fee
    cost_per_switch = 0.5 * (cost_coin_rt + 2 * COST_FUND_LEG)
    cost = switch * cost_per_switch

    pnl = pos * ret_diff.to_numpy() - cost
    out = pd.DataFrame({"d": d.index, "pos": pos, "pnl": pnl, "switch": switch})
    out["wealth"] = np.exp(np.cumsum(pnl))
    return out


def stats(o, yrs):
    w = o["wealth"].to_numpy()
    r = o["pnl"].to_numpy()
    return {
        "cagr_rel": float(w[-1] ** (1 / yrs) - 1),
        "sharpe": float(r.mean() / r.std(ddof=1) * np.sqrt(240)) if r.std(ddof=1) else 0.0,
        "maxdd": float((w / np.maximum.accumulate(w) - 1).min()),
        "terminal": float(w[-1]),
        "switches": int(o["switch"].sum()),
        "days_in_coin": float(o["pos"].mean()),
    }


def main() -> None:
    d = load()
    print(f"{len(d)} days, {d.index.min().date()} .. {d.index.max().date()}")
    print(f"coin premium  mean {d.coin_prem.mean():+.2%}  std {d.coin_prem.std():.2%}")
    print(f"18k premium   mean {d.g18_prem.mean():+.2%}  std {d.g18_prem.std():.2%}")
    print(f"spread        mean {d.spread.mean():+.2%}  std {d.spread.std():.2%}  "
          f"AC1 {d.spread.autocorr(1):.3f}")

    rows = []
    for mode in ("value", "momentum"):
        for cc in (0.01, 0.02, 0.03):
            full = run(d, cc, mode=mode)
            full = full.set_index("d")
            for label, lo, hi in [("dev 2021-2024", None, "2024-12-31"),
                                  ("2025 OOS", "2025-01-01", "2025-12-31"),
                                  ("2026 desc", "2026-01-01", None)]:
                seg = full.loc[lo:hi]
                if len(seg) < 60:
                    continue
                base = float(seg["wealth"].iloc[0])
                seg = seg.assign(wealth=seg["wealth"] / base)
                st = stats(seg.reset_index(), len(seg) / 240)
                st.update({"period": label, "mode": mode, "coin_rt_cost": cc})
                rows.append(st)
    R = pd.DataFrame(rows)
    print("\n" + R[["mode", "period", "coin_rt_cost", "cagr_rel", "sharpe", "maxdd",
                    "terminal", "switches", "days_in_coin"]].round(4).to_string(index=False))
    R.to_csv("fund_premium/wrapper_spread_results.csv", index=False)

    # benchmark: holding the fund alone is the numeraire, so 0% by definition
    print("\nbenchmark: holding 18k/fund alone = 0.00% by construction "
          "(that IS the gold leg)")


if __name__ == "__main__":
    main()
