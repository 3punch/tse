"""M6b — reconciliation, decomposition, fold audit, timestamp evidence.

Measurement only. No models trained, no configs changed.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

sys.path.insert(0, str(Path(__file__).parent))
import m5_engine as eng  # noqa: E402
import m6_analysis as m6  # noqa: E402

OUT = Path("reports")


def item1_slippage(panel, gold, sessions, dev, df):
    """Which sample does each number use?"""
    # (i) break-even table: median range over ALL dev symbol-days
    dev_panel = panel[panel["session_date"].isin(dev)]
    rng_all = dev_panel["range_pct"].median()

    # (ii) baseline: the ranges of the names actually traded, on entry/exit days
    d = df[df["session_date"].isin(dev)].dropna(subset=["score"])
    top = d.sort_values(["session_date", "score"], ascending=[True, False]) \
           .groupby("session_date").head(1)
    # bi-weekly decisions with the top-q gate, as in the baseline
    hist_ok = []
    dec_dates = []
    for i, s in enumerate(dev):
        if i % 10 == 0:
            dec_dates.append(s)
    px = panel.set_index(["symbol", "session_date"])
    traded_ranges = []
    prev = None
    for s in dec_dates:
        g = top[top["session_date"] == s]
        if g.empty:
            continue
        prev = g.iloc[0]["symbol"]
        hist_ok.append(prev)
        key = (prev, s)
        if key in px.index:
            traded_ranges.append(float(px.loc[key, "range_pct"]))
    traded_ranges = np.array([r for r in traded_ranges if np.isfinite(r)])

    rows = []
    for p in (0.10, 0.20, 0.30):
        slip_all = 5e-4 + 0.25 * p * rng_all
        slip_tr = 5e-4 + 0.25 * p * traded_ranges.mean()
        rows.append({
            "participation": p,
            "median_range_all_days": rng_all,
            "mean_range_traded_days": float(traded_ranges.mean()),
            "slip_leg_breakeven": slip_all,
            "slip_leg_realised": slip_tr,
            "rt_breakeven_1.25": 0.0125 + 2 * slip_all,
            "rt_realised_1.25": 0.0125 + 2 * slip_tr,
            "delta_rt_pp": float((2 * slip_all - 2 * slip_tr) * 100),
        })
    return pd.DataFrame(rows), len(traded_ranges)


def item2_split(panel, gold, sessions, dev, df, h=3):
    """Top-1 vs gold = (universe vs gold) + (Top-1 vs universe)."""
    fw = m6.forward_rel(panel, gold, sessions, h)
    d = df[df["session_date"].isin(dev)].dropna(subset=["score"])
    rows = []
    top1, ew, diff = [], [], []
    for s, g in d.groupby("session_date"):
        if s not in fw.index:
            continue
        vals = fw.loc[s].dropna()
        if len(vals) < 10:
            continue
        best = g.sort_values("score", ascending=False).iloc[0]["symbol"]
        if best not in vals.index:
            continue
        top1.append(float(vals[best]))
        ew.append(float(vals.mean()))
        diff.append(float(vals[best] - vals.mean()))
    for name, arr in (("universe vs gold (EW)", ew),
                      ("Top-1 vs EW universe", diff),
                      ("Top-1 vs gold (sum)", top1)):
        m, se, lo, hi = m6.block_t(np.array(arr))
        rows.append({"h": h, "component": name, "n": len(arr), "mean": m,
                     "se": se, "ci_lo": lo, "ci_hi": hi,
                     "t_stat": m / se if se else np.nan})
    return pd.DataFrame(rows)


def item3_fold_audit():
    """label horizon vs purge/embargo for every model in the project."""
    specs = [
        ("A2 / h3 (M3)", 3, 3, "purge = h+2 = 5"),
        ("news (M3)", 5, 5, "purge = 7"),
        ("h10 (M3)", 10, 10, "purge = 12"),
        ("L2a (M5)", 3, 3, "purge = 5"),
        ("L2b (M5)", 5, 5, "purge = 7"),
        ("L3 fixed (M6)", 3, 5, "purge = 7 (conservative)"),
        ("L3 buggy (M5)", 5, 3, "purge = 5 -> OVERLAP 2 sessions"),
    ]
    rows = []
    for name, label_h, purge_h, note in specs:
        gap = purge_h + 2
        rows.append({"model": name, "label_horizon": label_h,
                     "purge_basis_h": purge_h, "gap_sessions": gap,
                     "compliant": gap >= label_h + 2,
                     "overlap_sessions": max(0, label_h - gap), "note": note})
    return pd.DataFrame(rows)


def item4_timestamps():
    """Is ts_utc a bar start or a bar end? Evidence, read-only."""
    b = pd.read_parquet("data/interim/bars_5m.parquet",
                        columns=["ts_utc", "session_date", "is_tal", "volume"])
    tz = "Asia/Tehran"
    b["local"] = pd.to_datetime(b["ts_utc"], utc=True).dt.tz_convert(tz)
    b["hhmm"] = b["local"].dt.strftime("%H:%M")
    cont = b[~b["is_tal"].fillna(False)]
    per_day = cont.groupby("session_date")["hhmm"].agg(["min", "max", "size"])
    first = per_day["min"].value_counts().head(5)
    last = per_day["max"].value_counts().head(5)
    # minute-of-hour alignment: starts on :00/:05 vs :05/:10
    mins = cont["local"].dt.minute.value_counts().sort_index()
    # bars exactly at the 09:00 open and at the 12:30 close
    at_open = int((cont["hhmm"] == "09:00").sum())
    at_close = int((cont["hhmm"] == "12:30").sum())
    before_open = int((cont["hhmm"] < "09:00").sum())
    return {
        "first_bar_times": first.to_dict(),
        "last_bar_times": last.to_dict(),
        "minute_of_hour": {int(k): int(v) for k, v in mins.items()},
        "bars_at_0900": at_open,
        "bars_at_1230": at_close,
        "bars_before_0900": before_open,
        "median_bars_per_session": int(per_day["size"].median()),
    }


def main() -> None:
    panel, gold, sessions, dev, df = m6.load()
    print(f"dev {len(dev)} sessions")

    r1, n_traded = item1_slippage(panel, gold, sessions, dev, df)
    print(f"\n1. slippage reconciliation ({n_traded} traded entries):")
    print(r1.round(5).to_string(index=False))

    r2 = item2_split(panel, gold, sessions, dev, df)
    print("\n2. decomposition of Top-1 excess (h=3):")
    print(r2.round(5).to_string(index=False))

    r3 = item3_fold_audit()
    print("\n3. fold audit:")
    print(r3.to_string(index=False))

    r4 = item4_timestamps()
    print("\n4. timestamp evidence:")
    for k, v in r4.items():
        print(f"   {k}: {v}")

    r1.to_csv(OUT / "m6b_slippage.csv", index=False)
    r2.to_csv(OUT / "m6b_decomposition.csv", index=False)
    r3.to_csv(OUT / "m6b_fold_audit.csv", index=False)
    pd.DataFrame([r4]).to_csv(OUT / "m6b_timestamps.csv", index=False)
    print("\nwrote reports/m6b_*.csv")


if __name__ == "__main__":
    main()
