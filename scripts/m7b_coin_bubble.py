"""M7b — Emami/Bahar coin bubble. Descriptive only.

bubble_t = coin_price_t / intrinsic_t - 1
intrinsic_t = gold_ounce_usd_t x usd_irr_t x (fine_gold_g / 31.1035)

No trading simulation, no strategy. Dev = 2021-2024 for every decision-relevant
number; 2025+ is not used except the one closure description item 2 asks for.

Output: reports/M7b_coin_bubble.md, fund_premium/coin_bubble/*.csv
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("fund_premium/coin_bubble")
OUT.mkdir(parents=True, exist_ok=True)

# Emami and Bahar coins: 8.133 g gross, 900/1000 fine -> 7.322 g fine gold.
# Standard Central Bank specification; NOT verified against an official
# document in this environment (stated as such in the report).
GROSS_G = 8.133
PURITY = 0.900
FINE_G = GROSS_G * PURITY          # 7.3197
OZ_G = 31.1035
DEV_END = "2024-12-31"


def load():
    m = pd.read_parquet("data/raw/iran_market_daily.parquet")
    m["d"] = pd.to_datetime(m["timestamp_tehran"]).dt.tz_localize(None).dt.normalize()
    m = m.sort_values("d").drop_duplicates("d").set_index("d")
    cols = {"coin_emami_irr_close": "emami", "coin_bahar_irr_close": "bahar",
            "gold_ounce_usd_close": "ounce_usd", "usd_irr_close": "usd_irr"}
    df = m[[c for c in cols if c in m.columns]].rename(columns=cols).astype("float64")
    df = df.dropna(subset=["ounce_usd", "usd_irr"])
    df["gold_usd_g"] = df["ounce_usd"] / OZ_G
    df["intrinsic"] = df["gold_usd_g"] * df["usd_irr"] * FINE_G
    for c in ("emami", "bahar"):
        if c in df:
            df[f"bubble_{c}"] = df[c] / df["intrinsic"] - 1.0
    return df


def ou_half_life(x: pd.Series) -> dict:
    s = x.dropna()
    if len(s) < 50:
        return {"phi": np.nan, "halflife_days": np.nan, "n": len(s)}
    b = s.iloc[1:].to_numpy()
    a = s.iloc[:-1].to_numpy()
    phi = float(np.polyfit(a, b, 1)[0])
    hl = float(np.log(0.5) / np.log(phi)) if 0 < phi < 1 else np.nan
    return {"phi": phi, "halflife_days": hl, "n": len(s)}


def episodes(b: pd.Series, thr: float, window: int = 10) -> tuple[int, int]:
    """Non-overlapping 10-day blocks with a FIXED grid, so every threshold
    shares the same denominator and the shares are comparable."""
    v = b.dropna().to_numpy()
    n = len(v) // window
    moves = [abs(v[(i + 1) * window] - v[i * window]) for i in range(n - 1)]
    return len(moves), int(sum(m > thr for m in moves))


def main() -> None:
    df = load()
    dev = df[df.index <= DEV_END]
    print(f"rows {len(df)}  {df.index.min().date()} .. {df.index.max().date()}")
    print(f"dev  {len(dev)}  {dev.index.min().date()} .. {dev.index.max().date()}")
    print(f"fine gold assumed {FINE_G:.4f} g/coin")

    rows = []
    for coin in ("emami", "bahar"):
        col = f"bubble_{coin}"
        if col not in dev:
            continue
        b = dev[col].dropna()
        ou = ou_half_life(b)
        ac1 = float(b.autocorr(1))
        above = float((b.abs() > 0.03).mean())
        # run lengths of |bubble| > 3%
        flag = (b.abs() > 0.03).astype(int)
        runs = (flag.diff() == 1).cumsum()[flag == 1]
        run_len = runs.value_counts().sort_index()
        rows.append({
            "coin": coin, "n_days": len(b),
            "mean": float(b.mean()), "median": float(b.median()),
            "std": float(b.std()), "p05": float(b.quantile(0.05)),
            "p95": float(b.quantile(0.95)), "min": float(b.min()), "max": float(b.max()),
            "ac1": ac1, "phi": ou["phi"], "halflife_days": ou["halflife_days"],
            "share_abs_gt_3pct": above,
            "mean_run_len_gt_3pct": float(run_len.index.to_series().mul(run_len).sum()
                                          / max(run_len.sum(), 1)),
            "n_runs_gt_3pct": int(len(run_len)),
        })
    desc = pd.DataFrame(rows)
    print("\n--- descriptives (dev 2021-2024) ---")
    print(desc.round(4).to_string(index=False))

    # break-even table + episode counts
    be_rows = []
    for coin in ("emami", "bahar"):
        col = f"bubble_{coin}"
        if col not in dev:
            continue
        b = dev[col].dropna()
        for cost in (0.005, 0.01, 0.02):
            nd, ne = episodes(b, cost)
            be_rows.append({"coin": coin, "round_trip_cost": cost,
                            "break_even_bubble_move": cost,
                            "windows_tested": nd, "episodes": ne,
                            "share_windows": ne / nd if nd else np.nan,
                            "episodes_per_year": ne / (len(b) / 240) if len(b) else np.nan})
    be = pd.DataFrame(be_rows)
    print("\n--- break-even episode counts (dev) ---")
    print(be.round(3).to_string(index=False))

    # behaviour around the 80-day closure (post-dev, descriptive only)
    clo = df.loc["2026-02-20":"2026-06-10", ["emami", "intrinsic", "bubble_emami"]]
    print("\n--- around the 2026-02-28 -> 05-19 closure (descriptive, post-dev) ---")
    with pd.option_context("display.float_format", lambda x: f"{x:,.3f}"):
        print(clo.head(3).to_string())
        print("   ...")
        print(clo.tail(3).to_string())

    m = pd.read_parquet("data/raw/iran_market_daily.parquet")
    m["d"] = pd.to_datetime(m["timestamp_tehran"]).dt.tz_localize(None).dt.normalize()
    m = m.sort_values("d").drop_duplicates("d").set_index("d")
    hl = {}
    for k in ("coin_emami", "coin_bahar"):
        if f"{k}_irr_high" in m and f"{k}_irr_low" in m:
            r = (m[f"{k}_irr_high"] - m[f"{k}_irr_low"]) / m[f"{k}_irr_close"]
            hl[k] = {"median_hl_pct": float(r.median()), "p95_hl_pct": float(r.quantile(0.95))}
    print("\n--- intraday high-low range (a movement proxy, NOT a bid/ask spread) ---")
    print(hl)

    desc.to_csv(OUT / "coin_bubble_descriptives.csv", index=False)
    be.to_csv(OUT / "coin_bubble_breakeven.csv", index=False)
    df[["emami", "bahar", "ounce_usd", "usd_irr", "intrinsic",
        "bubble_emami", "bubble_bahar"]].to_csv(OUT / "coin_bubble_series.csv")
    (OUT / "assumptions.json").write_text(json.dumps({
        "gross_g": GROSS_G, "purity": PURITY, "fine_g": FINE_G, "oz_g": OZ_G,
        "fine_g_source": "standard CBI coin spec (8.133 g x 0.900); NOT verified "
                         "against an official document in this environment",
        "dev_end": DEV_END,
    }, indent=2))
    print(f"\nwrote {OUT}/")


if __name__ == "__main__":
    main()
