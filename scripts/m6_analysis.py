"""M6 — high-power, cost-free diagnostics on the dev period.

No strategy tuning, no new models. Everything here measures the signal:
what the Top-1 pick actually earns, whether that can clear cost, and how
much of the holdout IC is one reopening session.

Decision-time convention: the score at session t uses data through the close
of t; the realised excess return is measured close(t) -> close(t+h). Execution
(next-open entry) is a separate, later question handled in item 5.

Output: reports/m6_power.csv, reports/m6_horizon_decay.csv, reports/m6_ic_audit.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

sys.path.insert(0, str(Path(__file__).parent))
import m5_engine as eng  # noqa: E402

COST_RT = {"1.25%": 0.0125, "2.6%": 0.026}
SLIP_BASE = 5e-4
SLIP_COEF = 0.25
PARTS = (0.10, 0.20, 0.30)


def load(proba_file="oos_proba_h3.parquet"):
    panel = eng.build_panel()
    gold = pd.read_csv("data/raw/gold_daily.csv", parse_dates=["date"]) \
        .set_index("date")["gold_irr"].sort_index()
    sessions = pd.DatetimeIndex(sorted(panel["session_date"].unique()))
    dev = sessions[sessions < eng.HOLDOUT_START]

    df = pd.read_parquet(f"data/processed/{proba_file}")
    df["session_date"] = pd.to_datetime(df["session_date"])
    df["year"] = df["session_date"].dt.year
    df["score"] = eng.walk_forward_isotonic(df)
    return panel, gold, sessions, dev, df


def forward_rel(panel, gold, sessions, h):
    """Realised h-session excess return over gold, wide by symbol."""
    g = gold.reindex(sessions).ffill()
    g_fwd = (g.shift(-h) / g) - 1.0
    wide = panel.pivot(index="session_date", columns="symbol", values="close")
    s_fwd = (wide.shift(-h) / wide) - 1.0
    return (1 + s_fwd).div(1 + g_fwd, axis=0) - 1.0


def block_t(x: np.ndarray, block: int = 5, n: int = 2000, seed: int = 42):
    """Mean, block-bootstrap SE and CI of a mean."""
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if len(x) < 10:
        return np.nan, np.nan, np.nan, np.nan
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(len(x) / block))
    starts = np.arange(0, len(x) - block + 1)
    means = np.empty(n)
    for k in range(n):
        idx = rng.choice(starts, nb, replace=True)
        means[k] = np.concatenate([x[i:i + block] for i in idx])[:len(x)].mean()
    lo, hi = np.quantile(means, [0.05, 0.95])
    return float(x.mean()), float(means.std(ddof=1)), float(lo), float(hi)


def item1(panel, gold, sessions, dev, df):
    rows = []
    fwd = {h: forward_rel(panel, gold, sessions, h) for h in (3, 5, 10, 20)}
    top = df[df["session_date"].isin(dev)].dropna(subset=["score"])
    top = top.sort_values(["session_date", "score"], ascending=[True, False]) \
             .groupby("session_date").head(1)
    for h, f in fwd.items():
        vals = [f.at[d, s] for d, s in zip(top["session_date"], top["symbol"])
                if d in f.index and s in f.columns]
        vals = np.array([v for v in vals if np.isfinite(v)])
        m, se, lo, hi = block_t(vals)
        rows.append({"item": "1a_top1", "h": h, "n": len(vals), "mean": m,
                     "std": float(np.std(vals, ddof=1)), "se": se,
                     "ci_lo": lo, "ci_hi": hi,
                     "t_stat": m / se if se else np.nan})
    # 1b decile spread
    for h, f in fwd.items():
        d = df[df["session_date"].isin(dev)].dropna(subset=["score"]).copy()
        d["rk"] = d.groupby("session_date")["score"].rank(pct=True)
        d["dec"] = np.ceil(d["rk"] * 10).clip(1, 10).astype(int)
        vals = [f.at[r.session_date, r.symbol] for r in d.itertuples()
                if r.session_date in f.index and r.symbol in f.columns]
        d["fwd"] = vals
        d = d.dropna(subset=["fwd"])
        per = d.groupby("dec")["fwd"].mean()
        spread = per.get(10, np.nan) - per.get(1, np.nan)
        rows.append({"item": "1b_decile_spread", "h": h, "n": len(d),
                     "mean": float(spread), "std": np.nan, "se": np.nan,
                     "ci_lo": np.nan, "ci_hi": np.nan, "t_stat": np.nan,
                     "d1": float(per.get(1, np.nan)), "d10": float(per.get(10, np.nan))})
    return pd.DataFrame(rows), fwd, top


def item1c(panel, dev):
    """Required gross excess per trade = RT cost + two slippage legs."""
    rng = float(panel.loc[panel["session_date"].isin(dev), "range_pct"].median())
    out = []
    for p in PARTS:
        slip_leg = SLIP_BASE + SLIP_COEF * p * rng
        for cname, c in COST_RT.items():
            out.append({"participation": p, "cost": cname,
                        "median_range": rng, "slip_per_leg": slip_leg,
                        "required_gross": c + 2 * slip_leg})
    return pd.DataFrame(out)


def item1d(vals, horizons=(3, 5, 10, 20)):
    """MDE and required sample for 80% power (two-sided 5%)."""
    z = 1.959964 + 0.8416212
    out = []
    for h in horizons:
        x = vals[h]
        n_ind = len(x) / h                      # non-overlapping trades
        sd = float(np.std(x, ddof=1))
        mde = z * sd / np.sqrt(max(n_ind, 1))
        need = ((z * sd / x.mean()) ** 2) if x.mean() else np.inf
        out.append({"h": h, "n_sessions": len(x), "n_independent": n_ind,
                    "sd": sd, "mde_80pct": mde, "n_needed_80pct": need})
    return pd.DataFrame(out)


def item2(panel, gold, sessions, dev):
    """IC and Top-1 mean excess for holding periods 1..20, two models."""
    rows = []
    for tag, f in (("h3", "oos_proba_h3.parquet"), ("h10", "oos_proba_h10.parquet")):
        df = pd.read_parquet(f"data/processed/{f}")
        df["session_date"] = pd.to_datetime(df["session_date"])
        df["year"] = df["session_date"].dt.year
        df["score"] = eng.walk_forward_isotonic(df)
        df = df[df["session_date"].isin(dev)].dropna(subset=["score"])
        top = df.sort_values(["session_date", "score"], ascending=[True, False]) \
                .groupby("session_date").head(1)
        for h in range(1, 21):
            fw = forward_rel(panel, gold, sessions, h)
            m = df.merge(fw.stack().rename("fwd").reset_index(),
                         on=["symbol", "session_date"], how="inner").dropna(subset=["fwd"])
            ic = float(spearmanr(m["score"], m["fwd"]).statistic) if len(m) > 100 else np.nan
            vals = [fw.at[d, s] for d, s in zip(top["session_date"], top["symbol"])
                    if d in fw.index and s in fw.columns]
            vals = np.array([v for v in vals if np.isfinite(v)])
            mean, se, lo, hi = block_t(vals)
            rows.append({"model": tag, "h": h, "ic": ic, "n": len(vals),
                         "top1_mean": mean, "ci_lo": lo, "ci_hi": hi})
    return pd.DataFrame(rows)


def item3(df_full, sessions):
    """Holdout IC with and without the reopening session (+-3)."""
    ho = sessions[sessions >= eng.HOLDOUT_START]
    df = df_full[df_full["session_date"].isin(ho)].copy()
    gold = pd.read_csv("data/raw/gold_daily.csv", parse_dates=["date"]) \
        .set_index("date")["gold_irr"].sort_index()
    panel = pd.read_parquet("data/processed/panel_v2.parquet")
    fw = forward_rel(panel, gold, sessions, 3)
    m = df.merge(fw.stack().rename("fwd").reset_index(),
                 on=["symbol", "session_date"], how="inner").dropna(subset=["fwd", "score"])
    base = float(spearmanr(m["score"], m["fwd"]).statistic)

    idx = list(sessions).index(pd.Timestamp("2026-05-19"))
    excl = set(sessions[max(0, idx - 3): idx + 4])
    m2 = m[~m["session_date"].isin(excl)]
    clean = float(spearmanr(m2["score"], m2["fwd"]).statistic)
    # contribution of those 7 sessions: IC on them alone and their weight
    only = m[m["session_date"].isin(excl)]
    return pd.DataFrame([{
        "holdout_ic": base, "n_full": len(m),
        "ic_excl_reopening_pm3": clean, "n_clean": len(m2),
        "sessions_excluded": len(excl),
        "share_excluded": len(excl) / len(ho),
        "ic_on_excluded_only": float(spearmanr(only["score"], only["fwd"]).statistic)
        if len(only) > 30 else np.nan,
        "n_excluded_rows": len(only),
    }])


def main() -> None:
    panel, gold, sessions, dev, df = load()
    print(f"dev {len(dev)} sessions, {len(df)} scored rows")

    r1, fwd, top = item1(panel, gold, sessions, dev, df)
    r1c = item1c(panel, dev)
    vals = {h: np.array([f.at[d, s] for d, s in zip(top["session_date"], top["symbol"])
                         if d in f.index and s in f.columns])
            for h, f in fwd.items()}
    vals = {h: v[np.isfinite(v)] for h, v in vals.items()}
    r1d = item1d(vals)

    print("\n1a Top-1 realised excess vs gold (all sessions):")
    print(r1[r1["item"] == "1a_top1"][["h", "n", "mean", "std", "t_stat", "ci_lo", "ci_hi"]]
          .round(5).to_string(index=False))
    print("\n1b decile spread:")
    print(r1[r1["item"] == "1b_decile_spread"][["h", "d1", "d10", "mean"]]
          .round(5).to_string(index=False))
    print("\n1c break-even required gross per trade:")
    print(r1c.round(5).to_string(index=False))
    print("\n1d power:")
    print(r1d.round(4).to_string(index=False))

    r2 = item2(panel, gold, sessions, dev)
    r3 = item3(df, sessions)
    print("\n3 holdout IC audit:")
    print(r3.round(4).to_string(index=False))

    r1.to_csv("reports/m6_power.csv", index=False)
    r1c.to_csv("reports/m6_breakeven.csv", index=False)
    r1d.to_csv("reports/m6_power_mde.csv", index=False)
    r2.to_csv("reports/m6_horizon_decay.csv", index=False)
    r3.to_csv("reports/m6_ic_audit.csv", index=False)
    print("\nwrote reports/m6_*.csv")


if __name__ == "__main__":
    main()
