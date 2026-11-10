"""Regime-conditional allocation test — the experiment pre-registered in
`reports/REGIME_PREREG.md` (sha256 da672a85...).

The claim under test: conditioning the stock allocation on a detected market
regime beats the same allocation applied unconditionally, and beats gold.

Two arms, one difference:

    R0  control      gate on h3 probability, no regime filter
    R1  treatment    same gate, stock allowed only in a "stock_led" regime

Both hold 100% of the book in one asset, re-decide every 3 sessions, execute at
the next open, and pay 1.25% round trip plus the same slippage formula used by
`scripts/m5_engine.py`.

Usage:
    python scripts/regime_test.py
    python scripts/regime_test.py --cost 0.026     # stress
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "regime_test"

# ---------------------------------------------------------------------------
# Frozen constants — must match reports/REGIME_PREREG.md
# ---------------------------------------------------------------------------
WINDOW = 60
TREND_THR = 0.10
GATE_Q = 0.90
DECIDE_EVERY = 3
TDY = 240.0
COST_RT = 0.0125
SLIP_BASE = 5e-4
SLIP_RANGE = 0.25
PARTICIPATION = 0.20


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
def load_data() -> tuple[pd.DataFrame, pd.Series]:
    panel = pd.read_parquet(ROOT / "data/processed/panel_v2.parquet")
    proba = pd.read_parquet(ROOT / "data/processed/oos_proba_h3.parquet")

    gold = (pd.read_csv(ROOT / "data/raw/gold_daily.csv", parse_dates=["date"])
            .set_index("date")["gold_irr"].sort_index())

    panel["session_date"] = pd.to_datetime(panel["session_date"])
    proba["session_date"] = pd.to_datetime(proba["session_date"])

    panel = panel.merge(proba[["session_date", "symbol", "proba"]],
                        on=["session_date", "symbol"], how="left")
    return panel, gold


def build_index(panel: pd.DataFrame, sessions: pd.DatetimeIndex) -> pd.Series:
    """Equal-weight 20-stock basket as a PRICE LEVEL (starts at 1.0).

    Returns a level, not a return series, because the detector takes
    `diff(log(level))`. Feeding it returns would take the log of a negative
    number and silently produce NaN — which is exactly the bug that made every
    session label as `flat` on the first run.

    Disclosed limitation: this is the same universe the strategy trades, so the
    detector and the strategy share a universe. That biases toward finding a
    regime effect, not against it.
    """
    wide = panel.pivot(index="session_date", columns="symbol", values="close")
    wide = wide.reindex(sessions)
    rets = wide.pct_change()
    ew = rets.mean(axis=1).fillna(0.0)
    return (1.0 + ew).cumprod()


# ---------------------------------------------------------------------------
# Regime detector — verbatim from reports/AFML_TSE_PLAYBOOK.md §5.2
# ---------------------------------------------------------------------------
def detect_regimes(gold: pd.Series, idx: pd.Series,
                   window: int = WINDOW, thr: float = TREND_THR) -> pd.DataFrame:
    lr_gold = np.log(gold).diff()
    lr_idx = np.log(idx).diff()

    ret_gold = lr_gold.rolling(window).sum()
    ret_idx = lr_idx.rolling(window).sum()
    gold_vol = lr_gold.rolling(window).std()

    regime = np.where(
        (ret_gold > thr) & (ret_gold > ret_idx), "gold_led",
        np.where((ret_idx > thr) & (ret_idx > ret_gold), "stock_led", "flat"))

    return pd.DataFrame({"regime": regime, "ret_gold": ret_gold,
                         "ret_idx": ret_idx, "gold_vol": gold_vol})


# ---------------------------------------------------------------------------
# One arm
# ---------------------------------------------------------------------------
def run_arm(panel: pd.DataFrame, gold: pd.Series, sessions: pd.DatetimeIndex,
            regimes: pd.Series, regime_filter: bool,
            cost_rt: float = COST_RT) -> tuple[pd.DataFrame, list[dict]]:
    """Simulate one arm. Returns (daily equity, trade log)."""

    g = gold.reindex(sessions).ffill()
    r_gold = g.pct_change().fillna(0.0).to_numpy()

    px = panel.set_index(["symbol", "session_date"]).sort_index()
    proba_wide = panel.pivot(index="session_date", columns="symbol",
                             values="proba").reindex(sessions)
    range_wide = panel.pivot(index="session_date", columns="symbol",
                             values="range_pct").reindex(sessions)

    # Expanding 90th percentile of all strictly prior probabilities
    stacked = proba_wide.stack()
    gate = {}
    for i, d in enumerate(sessions):
        prior = stacked[stacked.index.get_level_values(0) < d].dropna()
        gate[d] = float(np.quantile(prior, GATE_Q)) if len(prior) >= 200 else np.inf

    # ---- decisions at every DECIDE_EVERY-th session ----
    decisions: dict[int, tuple[str, str | None]] = {}
    for i in range(0, len(sessions), DECIDE_EVERY):
        d = sessions[i]
        if regime_filter and regimes.get(d) != "stock_led":
            decisions[i] = ("gold", None)
            continue
        row = proba_wide.loc[d].dropna()
        if row.empty:
            decisions[i] = ("gold", None)
            continue
        top_sym = row.idxmax()
        if float(row.max()) >= gate[d]:
            decisions[i] = ("stock", top_sym)
        else:
            decisions[i] = ("gold", None)

    # ---- walk forward ----
    ret = np.zeros(len(sessions))
    pos = ("gold", None)
    trades: list[dict] = []

    order = sorted(decisions)
    for k, dec_idx in enumerate(order):
        kind, sym = decisions[dec_idx]
        # effective from the NEXT session's open
        e = dec_idx + 1
        if e >= len(sessions):
            break
        x = order[k + 1] + 1 if k + 1 < len(order) else len(sessions)

        if kind == "stock" and sym is not None:
            rows = px.loc[sym] if sym in px.index.get_level_values(0) else None
            if rows is None:
                continue
            d_e = sessions[e]
            if d_e not in rows.index:
                continue
            row_e = rows.loc[d_e]
            if bool(row_e["open_locked_up"]):
                continue

            entry = float(row_e["open"])
            slip_in = SLIP_BASE + SLIP_RANGE * PARTICIPATION * float(row_e["range_pct"] or 0.0)

            for i in range(e, min(x, len(sessions))):
                d_i = sessions[i]
                if d_i not in rows.index:
                    continue
                r_ = rows.loc[d_i]
                if i == e:
                    r_s = float(r_["close"]) / (entry * (1 + slip_in)) - 1
                elif i == x - 1 and x < len(sessions) and sessions[x] in rows.index:
                    # exit at the next session's open
                    r_next = rows.loc[sessions[x]]
                    slip_out = SLIP_BASE + SLIP_RANGE * PARTICIPATION * float(r_next["range_pct"] or 0.0)
                    r_s = float(r_next["open"]) * (1 - slip_out) / float(r_["close"]) - 1
                else:
                    r_s = float(r_["ret_cc"]) if pd.notna(r_["ret_cc"]) else 0.0

                ret[i] += (1 + r_s) / (1 + r_gold[i]) - 1

            # half the round trip at entry, half at exit
            ret[e] -= cost_rt / 2
            if x < len(sessions):
                ret[x] -= cost_rt / 2

            trades.append({"entry": str(sessions[e].date()),
                           "exit": str(sessions[min(x, len(sessions) - 1)].date()),
                           "symbol": sym, "kind": "stock"})

        pos = (kind, sym)

    eq = pd.DataFrame({"session_date": sessions, "ret_rel": ret})
    eq["wealth_gold"] = (1 + eq["ret_rel"]).cumprod()
    return eq, trades


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def drawdown(wealth: np.ndarray) -> float:
    peak = np.maximum.accumulate(wealth)
    return float((wealth / peak - 1).min())


def metrics(eq: pd.DataFrame, sessions: pd.DatetimeIndex, label: str) -> dict:
    w = eq["wealth_gold"].to_numpy()
    n = len(w)
    ann = float(w[-1] ** (TDY / n) - 1) if w[-1] > 0 else -1.0
    return {
        "arm": label,
        "sessions": n,
        "terminal_gold_wealth": float(w[-1]),
        "cagr_vs_gold": ann,
        "max_drawdown": drawdown(w),
        "hit_rate": float((eq["ret_rel"] > 0).mean()),
        "mean_daily_excess": float(eq["ret_rel"].mean()),
    }


def bootstrap_ci(eq: pd.DataFrame, block: int = 20, n_boot: int = 1000,
                 seed: int = 7) -> tuple[float, float]:
    r = eq["ret_rel"].to_numpy()
    rng = np.random.default_rng(seed)
    n = len(r)
    n_blocks = n // block
    out = []
    for _ in range(n_boot):
        starts = rng.integers(0, n - block, n_blocks)
        sample = np.concatenate([r[s:s + block] for s in starts])
        w = np.prod(1 + sample)
        out.append(w ** (TDY / len(sample)) - 1)
    return float(np.quantile(out, 0.05)), float(np.quantile(out, 0.95))


def per_year(eq: pd.DataFrame) -> pd.DataFrame:
    df = eq.copy()
    df["year"] = df["session_date"].dt.year
    rows = []
    for y, g in df.groupby("year"):
        w = (1 + g["ret_rel"]).prod()
        rows.append({"year": int(y), "sessions": len(g),
                     "excess": float(w - 1)})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cost", type=float, default=COST_RT)
    args = ap.parse_args()

    panel, gold = load_data()

    # evaluation window = sessions with an h3 score AND gold available
    scored = panel.dropna(subset=["proba"])["session_date"]
    all_sessions = pd.DatetimeIndex(sorted(panel["session_date"].unique()))
    gold_ok = set(gold.dropna().index)
    eval_sessions = pd.DatetimeIndex(
        [d for d in all_sessions if d in set(scored) and d in gold_ok])

    print(f"eval window: {eval_sessions[0].date()} .. {eval_sessions[-1].date()} "
          f"({len(eval_sessions)} sessions)")

    # regime needs 60 sessions of history -> compute on the full panel history
    idx_full = build_index(panel, all_sessions)
    gold_full = gold.reindex(all_sessions).ffill()
    reg_full = detect_regimes(gold_full, idx_full)
    regimes = reg_full["regime"]

    counts = regimes.reindex(eval_sessions).value_counts()
    print("\nregime label counts over the eval window:")
    for k, v in counts.items():
        print(f"  {k:<10} {v:>5}  ({v / len(eval_sessions):.1%})")

    # restrict everything to the eval window
    sub = panel[panel["session_date"].isin(eval_sessions)]
    eq0, tr0 = run_arm(sub, gold, eval_sessions, regimes, regime_filter=False,
                       cost_rt=args.cost)
    eq1, tr1 = run_arm(sub, gold, eval_sessions, regimes, regime_filter=True,
                       cost_rt=args.cost)

    m0 = metrics(eq0, eval_sessions, "R0 control")
    m1 = metrics(eq1, eval_sessions, "R1 regime")
    lo, hi = bootstrap_ci(eq1)
    m1["ci90_low"], m1["ci90_high"] = lo, hi

    years = len(eval_sessions) / TDY
    m0["switches_per_year"] = len(tr0) / years
    m1["switches_per_year"] = len(tr1) / years

    print("\n" + "=" * 74)
    print(f"{'metric':<26}{'R0 control':>16}{'R1 regime':>16}{'gold':>16}")
    print("=" * 74)
    print(f"{'terminal wealth (gold)':<26}{m0['terminal_gold_wealth']:>16.4f}"
          f"{m1['terminal_gold_wealth']:>16.4f}{1.0:>16.4f}")
    print(f"{'CAGR vs gold':<26}{m0['cagr_vs_gold']:>15.2%}"
          f"{m1['cagr_vs_gold']:>16.2%}{0.0:>16.2%}")
    print(f"{'max drawdown':<26}{m0['max_drawdown']:>15.1%}"
          f"{m1['max_drawdown']:>16.1%}{0.0:>16.1%}")
    print(f"{'hit rate':<26}{m0['hit_rate']:>15.1%}"
          f"{m1['hit_rate']:>16.1%}{'--':>16}")
    print(f"{'switches / year':<26}{m0['switches_per_year']:>15.1f}"
          f"{m1['switches_per_year']:>16.1f}{'--':>16}")
    print(f"{'R1 90% CI on CAGR':<26}{'':>16}[{lo:.2%}, {hi:.2%}]")
    print("=" * 74)

    py0, py1 = per_year(eq0), per_year(eq1)
    comp = py0.merge(py1, on="year", suffixes=("_r0", "_r1"))
    print("\nper calendar year, excess vs gold:")
    print(f"{'year':<8}{'R0':>10}{'R1':>10}")
    for _, r in comp.iterrows():
        print(f"{int(r['year']):<8}{r['excess_r0']:>9.2%}{r['excess_r1']:>10.2%}")

    # ---- verdict against the pre-registered criteria ----
    delta = m1["cagr_vs_gold"] - m0["cagr_vs_gold"]
    pos_years = int((comp["excess_r1"] > 0).sum())
    crit = {
        "1_cagr_gt_3pct": m1["cagr_vs_gold"] > 0.03,
        "2_beats_control_gt_2pct": delta > 0.02,
        "3_positive_years_ge_4": pos_years >= 4,
        "4_maxdd_lt_35": m1["max_drawdown"] > -0.35,
        "5_switches_lt_25": m1["switches_per_year"] < 25,
    }
    confirmed = all(crit.values())

    print("\npre-registered criteria:")
    for k, v in crit.items():
        print(f"  [{'PASS' if v else 'FAIL'}] {k}")
    print(f"\nVERDICT: {'CONFIRMED' if confirmed else 'NOT CONFIRMED'}")

    OUT.mkdir(parents=True, exist_ok=True)
    eq0.to_csv(OUT / "equity_r0.csv", index=False)
    eq1.to_csv(OUT / "equity_r1.csv", index=False)
    comp.to_csv(OUT / "per_year.csv", index=False)
    reg_full.reindex(all_sessions).to_csv(OUT / "regimes.csv")
    pd.DataFrame(tr1).to_csv(OUT / "trades_r1.csv", index=False)
    (OUT / "verdict.json").write_text(json.dumps({
        "confirmed": confirmed,
        "criteria": crit,
        "r0": m0, "r1": m1,
        "delta_cagr_r1_minus_r0": delta,
        "positive_years_r1": pos_years,
        "regime_counts": {k: int(v) for k, v in counts.items()},
        "eval_sessions": len(eval_sessions),
        "eval_start": str(eval_sessions[0].date()),
        "eval_end": str(eval_sessions[-1].date()),
        "cost_rt": args.cost,
    }, indent=2, default=float))
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
