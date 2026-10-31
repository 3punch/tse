"""M5 evaluator — runs the pre-registered configs on the dev period.

Configs are defined in `CONFIGS`; every one of them was written into
reports/M5_preregistration.md before this script was run.

Usage: python scripts/m5_eval.py B L1a L1b L6 ...
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

sys.path.insert(0, str(Path(__file__).parent))
import m5_engine as eng  # noqa: E402

TDY = 240.0
COST_MAIN = 0.0125
COST_STRESS = 0.026
SLEEVE = 0.30
Q = 0.90

# h3 barrier geometry, used to turn a probability into an expected excess
UP, DN = 0.03, -0.015


def load_all():
    panel = eng.build_panel()
    gold = pd.read_csv("data/raw/gold_daily.csv", parse_dates=["date"]) \
        .set_index("date")["gold_irr"].sort_index()
    sessions = pd.DatetimeIndex(sorted(panel["session_date"].unique()))
    import os
    if os.environ.get("M5_HOLDOUT") == "1":
        dev = sessions[sessions >= eng.HOLDOUT_START]
        print(f"HOLDOUT mode: {len(dev)} sessions from {dev[0].date()}")
    else:
        dev = sessions[sessions < eng.HOLDOUT_START]
    return panel, gold, sessions, dev


def forward_excess(panel: pd.DataFrame, gold: pd.Series, sessions, h: int) -> pd.Series:
    """Realised h-session forward return over gold, per (symbol, session)."""
    g = gold.reindex(sessions).ffill()
    g_fwd = (g.shift(-h) / g) - 1.0
    wide = panel.pivot(index="session_date", columns="symbol", values="close")
    s_fwd = (wide.shift(-h) / wide) - 1.0
    rel = (1 + s_fwd).div(1 + g_fwd, axis=0) - 1.0
    return rel.stack().rename("fwd_rel")


def decisions_from_scores(df: pd.DataFrame, sessions, dev, score_col: str,
                          q: float, mode: str, k: float | None = None,
                          allowed: set | None = None,
                          prev_hold=None) -> pd.Series:
    """Pick the Top-1 at every bi-weekly decision date.

    mode: 'topq'      -> score above the q-quantile of all prior scores
          'costgate'  -> barrier-implied expected excess > k * cost
    """
    dec = {}
    dates = [d for d in sessions if d in dev]
    for i in range(0, len(dates), 10):
        d = dates[i]
        g = df[df["session_date"] == d]
        if g.empty:
            continue
        hist = df[df["session_date"] < d][score_col].dropna()
        if len(hist) < 200:
            continue
        if mode == "topq":
            thr = hist.quantile(q)
            # isotonic produces plateaus: a strict > can exclude every tied
            # row, so compare with >= and let the argmax pick
            cand = g[g[score_col] >= thr]
        else:
            p = g[score_col].clip(0, 1)
            e_excess = p * UP + (1 - p) * DN          # barrier-implied expectation
            cand = g[e_excess > k * COST_MAIN]
        if allowed is not None:
            cand = cand[cand["symbol"].isin(allowed.get(d, set()))]
        if cand.empty:
            dec[i] = None
            continue
        best = cand.loc[cand[score_col].idxmax(), "symbol"]
        if mode == "costgate" and prev_hold is not None and best == prev_hold:
            dec[i] = best                             # hysteresis: keep it
        else:
            dec[i] = best
        prev_hold = best
    return pd.Series(dec)


def evaluate(cfg_id: str, panel, gold, sessions, dev, spec: dict) -> dict:
    proba_file = spec["proba"]
    df = pd.read_parquet(f"data/processed/{proba_file}")
    df["session_date"] = pd.to_datetime(df["session_date"])
    df = df[df["session_date"].isin(dev)].copy()
    df["year"] = df["session_date"].dt.year

    if spec.get("calibrate", True):
        df["score"] = eng.walk_forward_isotonic(df)
    else:
        df["score"] = df["proba"]

    allowed = None
    if spec.get("liquidity"):
        liq = (panel.assign(v=panel["value"].astype("float64"))
               .sort_values("session_date")
               .groupby("symbol")["v"]
               .transform(lambda s: s.rolling(20, min_periods=5).median()))
        panel = panel.assign(liq20=liq)
        ranks = (panel.dropna(subset=["liq20"])
                 .assign(r=lambda x: x.groupby("session_date")["liq20"]
                         .rank(ascending=False, method="first")))
        allowed = {d: set(g.loc[g["r"] <= 10, "symbol"])
                   for d, g in ranks.groupby("session_date")}

    dec = decisions_from_scores(df, sessions, dev, "score", spec.get("q", Q),
                                spec.get("mode", "topq"), spec.get("k"),
                                allowed)
    print(f"  {cfg_id}: {len(dec)} decisions, {int(dec.notna().sum())} with a pick")
    periods = eng.build_periods(dec, panel, sessions)
    sleeve = spec.get("sleeve", SLEEVE)

    eq = eng.simulate(periods, panel, gold, sessions, sleeve, COST_MAIN)
    eq_s = eng.simulate(periods, panel, gold, sessions, sleeve, COST_STRESS)
    eq = eq[eq["session_date"].isin(dev)].reset_index(drop=True)
    eq_s = eq_s[eq_s["session_date"].isin(dev)].reset_index(drop=True)

    # gross = same periods, zero cost
    eq_g = eng.simulate(periods, panel, gold, sessions, sleeve, 0.0)
    eq_g = eq_g[eq_g["session_date"].isin(dev)].reset_index(drop=True)

    def stats(e):
        w = e["wealth_gold"].to_numpy()
        r = e["ret_rel"].to_numpy()
        yrs = len(e) / TDY
        return {
            "cagr_rel": float(w[-1] ** (1 / yrs) - 1),
            "sharpe": float(r.mean() / r.std(ddof=1) * np.sqrt(TDY)) if r.std(ddof=1) else 0.0,
            "maxdd": float((w / np.maximum.accumulate(w) - 1).min()),
            "terminal": float(w[-1]),
        }

    net, net_s, gross = stats(eq), stats(eq_s), stats(eq_g)
    # bootstrap the mean daily relative return, then annualise so it is
    # directly comparable with the CAGR column
    lo, hi = eng.block_bootstrap_ci(eq["ret_rel"].to_numpy())
    lo, hi = float(lo) * TDY, float(hi) * TDY

    # rank IC against the realised forward excess over the same horizon
    fwd = forward_excess(panel, gold, sessions, spec.get("h", 3))
    m = df.merge(fwd.reset_index(), on=["symbol", "session_date"], how="inner")
    m = m.dropna(subset=["fwd_rel", "score"])
    ic = float(spearmanr(m["score"], m["fwd_rel"]).statistic) if len(m) > 100 else np.nan
    ic_year = {int(y): float(spearmanr(g["score"], g["fwd_rel"]).statistic)
               for y, g in m.groupby("year") if len(g) > 100}

    years = {}
    for y, g in eq.groupby(eq["session_date"].dt.year):
        w = g["wealth_gold"].to_numpy()
        years[int(y)] = float(w[-1] ** (TDY / len(g)) - 1)

    trades = len(periods)
    return {
        "config": cfg_id, "ic": ic, **{f"ic_{y}": v for y, v in ic_year.items()},
        "gross": gross["cagr_rel"], "net": net["cagr_rel"], "net_stress": net_s["cagr_rel"],
        "net_lo": float(lo), "net_hi": float(hi),
        "sharpe": net["sharpe"], "maxdd": net["maxdd"], "terminal": net["terminal"],
        "trades": trades, "turnover_yr": trades * 2 / (len(eq) / TDY),
        "blocked": eq.attrs.get("blocked", 0),
        **{f"y{y}": v for y, v in years.items()},
    }


CONFIGS = {
    "B":    {"proba": "oos_proba_h3.parquet", "mode": "topq", "q": Q, "h": 3},
    "L1a":  {"proba": "oos_proba_h3.parquet", "mode": "costgate", "k": 1.5, "h": 3},
    "L1b":  {"proba": "oos_proba_h3.parquet", "mode": "costgate", "k": 2.0, "h": 3},
    "L6":   {"proba": "oos_proba_h3.parquet", "mode": "topq", "q": Q, "h": 3,
             "liquidity": True},
    "L4":   {"proba": "oos_proba_h3ens.parquet", "mode": "topq", "q": Q, "h": 3},
    "L2a":  {"proba": "oos_proba_l2a.parquet", "mode": "topq", "q": Q, "h": 3,
             "calibrate": False},
    "L2b":  {"proba": "oos_proba_l2b.parquet", "mode": "topq", "q": Q, "h": 5,
             "calibrate": False},
    "L3":   {"proba": "oos_proba_l3.parquet", "mode": "topq", "q": Q, "h": 3},
    # L5 is a sizing sensitivity, not a separate selection config
    "B20":  {"proba": "oos_proba_h3.parquet", "mode": "topq", "q": Q, "h": 3, "sleeve": 0.20},
    "B50":  {"proba": "oos_proba_h3.parquet", "mode": "topq", "q": Q, "h": 3, "sleeve": 0.50},
}


def main() -> None:
    ids = sys.argv[1:] or ["B"]
    panel, gold, sessions, dev = load_all()
    rows = []
    for cid in ids:
        if cid not in CONFIGS:
            print(f"unknown config {cid}")
            continue
        if not Path(f"data/processed/{CONFIGS[cid]['proba']}").exists():
            print(f"skip {cid}: predictions missing")
            continue
        r = evaluate(cid, panel, gold, sessions, dev, CONFIGS[cid])
        rows.append(r)
        print(f"{cid:5s} IC={r['ic']:+.3f} gross={r['gross']:+.1%} net={r['net']:+.1%} "
              f"stress={r['net_stress']:+.1%} CI=[{r['net_lo']:+.1%},{r['net_hi']:+.1%}] "
              f"trades={r['trades']:3d} MaxDD={r['maxdd']:.1%} term={r['terminal']:.3f}")
    if rows:
        import os
        split = "holdout" if os.environ.get("M5_HOLDOUT") == "1" else "dev"
        out = Path(f"reports/m5_results_{split}.csv")
        prev = pd.read_csv(out) if out.exists() else pd.DataFrame()
        df = pd.concat([prev, pd.DataFrame(rows)], ignore_index=True)
        df = df.drop_duplicates(subset=["config"], keep="last")
        df.to_csv(out, index=False)
        print(f"wrote {out}")


if __name__ == "__main__":
    main()
