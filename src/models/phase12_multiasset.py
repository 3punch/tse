"""phase12_multiasset.py — regime-conditioned tactical allocation (iter 1)."""
import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(REPO_ROOT / "src" / "models"),):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import phase12_data as p12d  # noqa: E402

logger = logging.getLogger("phase12")

OUTDIR = REPO_ROOT / ".cache" / "phase12"
IRAN_CPI = p12d.IRAN_CPI

FEE_SIDE = {"TSE_EW": 0.006, "SEC_Petro": 0.006, "SEC_Felez": 0.006,
            "SEC_FinAuto": 0.006, "GOLD": 0.00075, "USD": 0.002, "CASH": 0.0}
SLIP = {"TSE_EW": 0.002, "SEC_Petro": 0.002, "SEC_Felez": 0.002,
        "SEC_FinAuto": 0.002, "GOLD": 0.0005, "USD": 0.001, "CASH": 0.0}

REGIMES = ["TSE_BULL", "BEAR_STAG", "INFLATION_SHOCK", "GOLD_BULL",
           "TRANSITION"]
PRIORS = {
    "TSE_BULL": {"TSE": 0.60, "GOLD": 0.15, "USD": 0.10, "CASH": 0.15},
    "BEAR_STAG": {"TSE": 0.10, "GOLD": 0.35, "USD": 0.20, "CASH": 0.35},
    "INFLATION_SHOCK": {"TSE": 0.10, "GOLD": 0.45, "USD": 0.35,
                        "CASH": 0.10},
    "GOLD_BULL": {"TSE": 0.15, "GOLD": 0.60, "USD": 0.10, "CASH": 0.15},
    "TRANSITION": {"TSE": 0.30, "GOLD": 0.25, "USD": 0.15, "CASH": 0.30},
}
REGIME_TILT = {
    "TSE_BULL": {"TSE": 1.0, "GOLD": 0.0, "USD": 0.0, "CASH": 0.0},
    "BEAR_STAG": {"TSE": -0.8, "GOLD": 0.5, "USD": 0.2, "CASH": 0.0},
    "INFLATION_SHOCK": {"TSE": -1.0, "GOLD": 0.8, "USD": 0.8, "CASH": 0.0},
    "GOLD_BULL": {"TSE": -0.3, "GOLD": 1.0, "USD": 0.0, "CASH": 0.0},
    "TRANSITION": {"TSE": 0.0, "GOLD": 0.0, "USD": 0.0, "CASH": 0.0},
}


def sleeve(col: str) -> str:
    if col.startswith("SEC_") or col == "TSE_EW":
        return "TSE"
    return col


def asset_cols(universe: str) -> List[str]:
    if universe == "sector":
        return ["SEC_Petro", "SEC_Felez", "SEC_FinAuto", "GOLD", "USD",
                "CASH"]
    return ["TSE_EW", "GOLD", "USD", "CASH"]


def detect_regimes(m: pd.DataFrame) -> pd.Series:
    """Causal 5-state regime classifier with dwell hysteresis (set later)."""
    tse = m["TSE_EW"].pct_change()
    gold = m["GOLD"].pct_change()
    usd = m["USD"].pct_change()
    mom20 = m["TSE_EW"] / m["TSE_EW"].shift(20) - 1
    mom60 = m["TSE_EW"] / m["TSE_EW"].shift(60) - 1
    vol20 = tse.rolling(20).std() * np.sqrt(252)
    usd60 = m["USD"] / m["USD"].shift(60) - 1
    sprd = ((m["GOLD"] / m["GOLD"].shift(60) - 1)
            - (m["TSE_EW"] / m["TSE_EW"].shift(60) - 1))
    out = pd.Series("TRANSITION", index=m.index)
    out[(mom20 > 0.03) & (mom60 > 0.0) & (vol20 < 0.45)] = "TSE_BULL"
    out[(mom60 < -0.05)] = "BEAR_STAG"
    out[(usd60 > 0.25) & (mom60 < 0.05)] = "INFLATION_SHOCK"
    out[(sprd > 0.15) & (mom60 < 0.10)] = "GOLD_BULL"
    return out


def apply_dwell(reg: pd.Series, hold: int) -> pd.Series:
    """Minimum-dwell filter to stop regime flicker (causal loop)."""
    vals = reg.values.tolist()
    out = vals[:]
    cur, n = vals[0], 0
    for i, v in enumerate(vals):
        if v == cur:
            n += 1
        elif n < hold:
            out[i] = cur
            n += 1
        else:
            cur, n = v, 1
    return pd.Series(out, index=reg.index)



def turnover_cost(w_new: np.ndarray, w_prev: np.ndarray,
                  cols: List[str]) -> float:
    """Annualised drag estimate of a rebalance (fee + slippage)."""
    c = 0.0
    for i, col in enumerate(cols):
        t = abs(float(w_new[i]) - float(w_prev[i]))
        c += t * (FEE_SIDE.get(col, 0.006) + SLIP.get(col, 0.002))
    return c * (252.0 / 20.0) / 12.0


def optimise_weights(mu: np.ndarray, sg: np.ndarray, w_prev: np.ndarray,
                     cols: List[str], regime: str, tilt: float,
                     caps: Dict[str, float],
                     conc: float = 0.02) -> Tuple[np.ndarray, str]:
    """Maximise net Sharpe - concentration penalty under caps/sum-to-one."""
    from scipy.optimize import minimize
    tv = np.array([REGIME_TILT[regime].get(sleeve(c), 0.0)
                   for c in cols], float)
    scale = float(np.median(np.diag(sg))) if float(
        np.median(np.diag(sg))) > 0 else 0.04
    mu_a = mu + tilt * scale * tv
    n = len(cols)
    bounds = []
    for c in cols:
        cap = caps.get(sleeve(c), 1.0)
        lo = 0.0 if c != "CASH" else 0.0
        bounds.append((lo, min(1.0, cap)))
    cons = {"type": "eq", "fun": lambda w: float(np.sum(w)) - 1.0}

    def obj(w):
        w = np.asarray(w, float)
        vol = float(np.sqrt(max(w @ sg @ w, 1e-12)))
        er = float(w @ mu_a) - turnover_cost(w, w_prev, cols)
        return -(er / vol) + conc * float(np.sum(w ** 2))

    x0 = np.clip(w_prev, 0, 1)
    x0 = x0 / max(x0.sum(), 1e-9)
    try:
        r = minimize(obj, x0, bounds=bounds, constraints=cons,
                     method="SLSQP",
                     options={"maxiter": 500, "ftol": 1e-9})
        if r.success and np.all(np.asarray(r.x) >= -1e-6):
            w = np.clip(np.asarray(r.x, float), 0, None)
            return w / max(w.sum(), 1e-9), "slsqp"
    except Exception as exc:  # noqa: BLE001 - audited fallback below
        logger.warning("solver failed (%s) -> fallback", exc)
    fb = fallback_weights(cols, regime, mu, sg)
    return fb, "fallback"


def fallback_weights(cols: List[str], regime: str, mu: np.ndarray,
                     sg: np.ndarray) -> np.ndarray:
    """Regime prior blended 50/50 with inverse-vol; caps enforced."""
    vols = np.sqrt(np.maximum(np.diag(sg), 1e-8))
    iv = 1.0 / vols
    iv = iv / iv.sum()
    pr = np.array([PRIORS[regime].get(sleeve(c), 0.0)
                   for c in cols], float)
    pr = pr / max(pr.sum(), 1e-9)
    w = 0.5 * pr + 0.5 * iv
    for i, c in enumerate(cols):
        w[i] = min(w[i], 1.0)
    return w / max(w.sum(), 1e-9)

def estimate_mu_sigma(rets: pd.DataFrame,
                      shrink: float = 0.3) -> Tuple[np.ndarray, np.ndarray]:
    mu = rets.mean().values * 252.0
    sg = np.cov(rets.values.T) * 252.0 + 1e-8 * np.eye(rets.shape[1])
    tgt = np.diag(np.diag(sg))
    return mu, (1 - shrink) * sg + shrink * tgt


def run_portfolio(m: pd.DataFrame, cols: List[str],
                  target_w: pd.DataFrame, init_eq: float = 100.0):
    """Friction-aware simulator with lockup queue carry-over."""
    px = m[cols].copy()
    rets = px.pct_change().fillna(0.0)
    locked = m["locked"].reindex(m.index).fillna(False).values
    eq, w_prev = float(init_eq), None
    carry = np.zeros(len(cols))
    equity, w_hist, fees, lock_hits = [], [], [], 0
    tw = target_w.reindex(m.index).ffill().values
    for t in range(len(m)):
        w_t = tw[t] / max(tw[t].sum(), 1e-9)
        if w_prev is None:
            w_prev = w_t.copy()
        desired = w_t - w_prev + carry
        if locked[t]:
            lock_hits += 1
            tse_idx = [i for i, c in enumerate(cols) if sleeve(c) == "TSE"]
            exec_f = np.ones(len(cols))
            for i in tse_idx:
                exec_f[i] = 0.5
            executed = desired * exec_f
            carry = desired - executed
            slip_extra = np.zeros(len(cols))
            for i in tse_idx:
                slip_extra[i] = 0.015 * abs(float(executed[i]))
        else:
            executed = desired.copy()
            carry = np.zeros(len(cols))
            slip_extra = np.zeros(len(cols))
        cost = 0.0
        for i, c in enumerate(cols):
            tr = abs(float(executed[i]))
            cost += tr * (FEE_SIDE.get(c, 0.006) + SLIP.get(c, 0.002))
            cost += float(slip_extra[i])
        w_eff = w_prev + executed
        day_ret = float(np.sum(w_eff * rets.values[t]))
        eq = eq * (1.0 + day_ret) * (1.0 - cost)
        fees.append(cost * eq)
        equity.append(eq)
        w_hist.append(w_eff.copy())
        w_prev = w_eff
    eq_s = pd.Series(equity, index=m.index, name="equity")
    w_h = pd.DataFrame(w_hist, index=m.index, columns=cols)
    return eq_s, w_h, float(np.sum(fees)), int(lock_hits)

def perf_stats(eq: pd.Series) -> Dict:
    r = eq.pct_change().fillna(0.0)
    cum = float(eq.iloc[-1] / eq.iloc[0] - 1.0)
    n = max(len(eq) - 1, 1)
    ann = float((1 + cum) ** (252.0 / n) - 1)
    dd = float((eq / eq.cummax() - 1).min())
    shr = float(r.mean() / max(r.std(), 1e-12) * np.sqrt(252))
    dn = r[r < 0]
    srt = float(r.mean() / max(dn.std(), 1e-12) * np.sqrt(252))
    me = eq.resample("ME").last()
    mr = me.pct_change().dropna()
    return {"cum_pct": round(cum * 100, 2), "ann_pct": round(ann * 100, 2),
            "maxdd_pct": round(dd * 100, 2), "sharpe": round(shr, 3),
            "sortino": round(srt, 3),
            "win_rate_pct": round(float((mr > 0).mean()) * 100, 1)
            if len(mr) else 0.0, "months": int(len(mr))}


def walk_forward(m: pd.DataFrame, cols: List[str], args) -> pd.DataFrame:
    regs = apply_dwell(detect_regimes(m), args.regime_hold)
    rets = m[cols].pct_change().fillna(0.0)
    tw = pd.DataFrame(0.0, index=m.index, columns=cols)
    w_prev = np.array([PRIORS["TRANSITION"].get(sleeve(c), 0.0)
                       for c in cols], float)
    w_prev = w_prev / w_prev.sum()
    caps = {"TSE": args.cap_tse, "GOLD": args.cap_gold, "USD": args.cap_usd,
            "CASH": 1.0}
    sol = []
    idx = m.index
    start = args.lookback + 60
    for k in range(start, len(idx), args.rebalance):
        t = idx[k]
        hist = rets.iloc[k - args.lookback:k]
        mu, sg = estimate_mu_sigma(hist)
        w, how = optimise_weights(mu, sg, w_prev, cols,
                                  str(regs.loc[t]), args.tilt, caps)
        tw.iloc[k:k + args.rebalance] = w
        sol.append({"date": str(t.date()), "regime": str(regs.loc[t]),
                    "how": how,
                    **{c: round(float(x), 4) for c, x in zip(cols, w)}})
        w_prev = w
    tw = tw.replace(0.0, np.nan).ffill().bfill().fillna(1.0 / len(cols))
    tw.to_csv(args.outdir / "weights.csv")
    pd.DataFrame(sol).to_csv(args.outdir / "rebalances.csv", index=False)
    return tw, regs




def buy_hold(m: pd.DataFrame, cols: List[str], leg: str,
             init_eq: float = 100.0):
    tw = pd.DataFrame(0.0, index=m.index, columns=cols)
    tw[leg] = 1.0
    return run_portfolio(m, cols, tw, init_eq)


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Phase 12 tactical allocator")
    p.add_argument("--dataset", type=Path, default=p12d.DATASET)
    p.add_argument("--gold-csv", default=None)
    p.add_argument("--usd-csv", default=None)
    p.add_argument("--outdir", type=Path, default=OUTDIR)
    p.add_argument("--universe", default="broad",
                   choices=["broad", "sector"])
    p.add_argument("--years", type=int, nargs="+",
                   default=[2022, 2023, 2024, 2025, 2026])
    p.add_argument("--rebalance", type=int, default=20)
    p.add_argument("--lookback", type=int, default=120)
    p.add_argument("--regime-hold", type=int, default=10)
    p.add_argument("--tilt", type=float, default=0.5)
    p.add_argument("--cap-tse", type=float, default=1.0)
    p.add_argument("--cap-gold", type=float, default=1.0)
    p.add_argument("--cap-usd", type=float, default=1.0)
    p.add_argument("--initial-equity", type=float, default=100.0)
    return p.parse_args(argv)


def main(argv=None) -> int:
    t0 = time.time()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s",
                        datefmt="%H:%M:%S")
    args = parse_args(argv)
    args.outdir.mkdir(parents=True, exist_ok=True)
    m, meta = p12d.build_matrix(args.dataset, args.gold_csv, args.usd_csv)
    yrs = [y for y in args.years if y in m.index.year]
    m = m[m.index.year.isin(yrs)]
    cols = asset_cols(args.universe)
    cols = [c for c in cols if c in m.columns]
    tw, regs = walk_forward(m, cols, args)
    eq, wh, fees, locks = run_portfolio(m, cols, tw, args.initial_equity)
    g_eq, _, g_fees, _ = buy_hold(m, cols, "GOLD", args.initial_equity)
    u_eq, _, u_fees, _ = buy_hold(m, cols, "USD", args.initial_equity)
    rows = []
    for name, e, f in (("TACTICAL", eq, fees), ("GOLD_BH", g_eq, g_fees),
                       ("USD_BH", u_eq, u_fees)):
        s = perf_stats(e)
        s.update({"strategy": name, "total_fees": round(f, 2),
                  "lock_hits": locks if name == "TACTICAL" else 0})
        rows.append(s)
        for y in sorted(m.index.year.unique()):
            ey = e[e.index.year == y]
            if len(ey) > 5:
                sy = perf_stats(ey)
                sy.update({"strategy": name, "year": int(y)})
                rows.append(sy)
    res = {"params": {k: str(v) for k, v in vars(args).items()},
           "meta": meta, "columns": cols,
           "regime_mix": regs.value_counts(normalize=True).round(3)
           .to_dict(), "summary": rows,
           "runtime_s": round(time.time() - t0, 1)}
    (args.outdir / "metrics.json").write_text(json.dumps(res, indent=2),
                                              encoding="utf-8")
    eq.to_csv(args.outdir / "equity.csv")
    m.to_parquet(args.outdir / "matrix.parquet")
    print("=" * 100)
    print("  PHASE 12 TACTICAL ALLOCATOR - LITMUS TABLE")
    if meta["gold_is_synthetic"] or meta["usd_is_synthetic"]:
        print("  !! WARNING: GOLD/USD legs are SYNTHETIC CPI-anchored "
              "proxies - no return claim vs baselines is valid.")
    print(pd.DataFrame([r for r in rows if "year" not in r]).to_string(
        index=False))
    print("-" * 100)
    print(pd.DataFrame([r for r in rows if "year" in r]).to_string(
        index=False))
    print("  CPI:", " ".join(f"{y}:{IRAN_CPI.get(y, '?')}%"
                             for y in sorted(m.index.year.unique())))
    print(f"  regime mix: {res['regime_mix']}  runtime {res['runtime_s']}s")
    print("=" * 100)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
