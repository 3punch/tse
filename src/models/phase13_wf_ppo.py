"""phase13_wf_ppo.py — TRUE walk-forward PPO audit (Phase 13). Part 1."""
import argparse
import json
import logging
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(REPO_ROOT / "src" / "models"),):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import phase13_features as p13f
import phase13_sentiment as p13s
from phase13_env import FEE, MultiAssetEnv
from phase13_agent import PPOTrader
from phase13_backtest import buy_hold, load_or_fetch, perf_stats

logger = logging.getLogger("phase13_wf")
OUTDIR = REPO_ROOT / ".cache" / "phase13"


def audit_weights(W: pd.DataFrame, legs, fee) -> dict:
    wcols = [f"w_{l}" for l in legs]
    Wv = W[wcols]
    long_frac = float((Wv > 0.05).sum().sum() / Wv.size * 100)
    short_frac = float((Wv < -0.05).sum().sum() / Wv.size * 100)
    trades, holds = 0, []
    for c in wcols:
        s = np.sign(Wv[c].values)
        pos = (np.abs(Wv[c].values) > 0.05).astype(int)
        flips = int(((np.diff(s) != 0) & (pos[1:] == 1)).sum())
        trades += flips
        run, runs = 0, []
        for x in pos:
            if x:
                run += 1
            elif run:
                runs.append(run)
                run = 0
        if run:
            runs.append(run)
        holds.extend(runs)
    turnover = float(W["turnover"].sum())
    return {"long_pct": round(long_frac, 1), "short_pct": round(short_frac, 1),
            "flat_pct": round(100 - long_frac - short_frac, 1),
            "est_trades": int(trades),
            "avg_hold_days": round(float(np.mean(holds)), 1) if holds else 0.0,
            "median_hold_days": round(float(np.median(holds)), 1) if holds else 0.0,
            "total_turnover": round(turnover, 1),
            "total_fees": round(turnover * fee, 3),
            "avg_gross": round(float(Wv.abs().sum(axis=1).mean()), 2)}
def main(argv=None) -> int:
    t0 = time.time()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(message)s",
                        datefmt="%H:%M:%S")
    p = argparse.ArgumentParser()
    p.add_argument("--symbols", nargs="+",
                   default=["BTC/USDT", "ETH/USDT", "SOL/USDT"])
    p.add_argument("--fx", nargs="+", default=["EURUSD=X", "GC=F"])
    p.add_argument("--timeframe", default="1d")
    p.add_argument("--since", default="2021-01-01")
    p.add_argument("--years", type=int, nargs="+", default=[2022, 2023, 2024, 2025])
    p.add_argument("--ppo-steps", type=int, default=60000)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--outdir", type=Path, default=OUTDIR / "wf_ppo")
    a = p.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    legs_d = load_or_fetch(a.symbols, a.fx, a.timeframe, a.since, OUTDIR)
    P = pd.concat({k: v["close"].rename(k) for k, v in legs_d.items()},
                  axis=1).sort_index()
    P = P.reindex(pd.date_range(P.index.min(), P.index.max(), freq="D"))
    P = P.bfill(limit=30).ffill().dropna()
    P = P[P.index.year.isin([2021] + a.years)]
    ref = P["BTCUSDT"].pct_change()
    sent = p13s.build_index(P.index, ref)
    F, legs = p13f.build_matrix(
        {k: pd.DataFrame({"close": P[k], "high": P[k], "low": P[k]}) for k in P},
        sent)
    oos_eq, oos_W, per_year = [], [], []
    for Y in a.years:
        tr_yrs = [2021] if Y == 2022 else [Y - 2, Y - 1]
        Ftr = F[F.index.year.isin(tr_yrs)]
        Ptr = P.loc[Ftr.index]
        Fte = F[F.index.year == Y]
        Pte = P.loc[Fte.index]
        tr = PPOTrader(lambda: MultiAssetEnv(Ftr, Ptr, legs, seed=a.seed),
                       len(legs), seed=a.seed).train(a.ppo_steps)
        env_te = MultiAssetEnv(Fte, Pte, legs, seed=a.seed)
        W = tr.rollout_weights(env_te, start=env_te.window)
        eq = pd.Series([1.0] + W["equity"].tolist(),
                       index=[Fte.index[0]] + W.index.tolist())
        eq = eq / eq.iloc[0]
        oos_eq.append(eq)
        oos_W.append(W)
        s = perf_stats(eq)
        s.update({"strategy": "PPO_OOS", "year": Y})
        per_year.append(s)
        logger.info("OOS %d: cum=%s dd=%s sh=%s fees=%s", Y, s["cum_pct"],
                    s["maxdd_pct"], s["sharpe"],
                    round(float(W["turnover"].sum() * FEE), 3))
    curve = [1.0]
    for eq in oos_eq:
        r = eq.pct_change().dropna()
        for x in r:
            curve.append(curve[-1] * (1 + x))
    idx = pd.concat(oos_W).index
    ppo_eq = pd.Series(curve, index=pd.DatetimeIndex([idx[0]] + idx.tolist()))
    ppo_eq = ppo_eq[~ppo_eq.index.duplicated(keep="first")].sort_index()
    W = pd.concat(oos_W).sort_index()
    W.to_csv(a.outdir / "weights_oos.csv")
    ppo_eq.to_csv(a.outdir / "equity_oos.csv")
    Ft = F[F.index.year.isin(a.years)]
    Pt = P.loc[Ft.index]
    btc_e, _ = buy_hold(Pt, "BTCUSDT")
    gl = "XAUUSD" if "XAUUSD" in legs else legs[-1]
    gld_e, _ = buy_hold(Pt, gl)
    btc_e = btc_e / btc_e.iloc[0]
    gld_e = gld_e / gld_e.iloc[0]
    beh = audit_weights(W, legs, FEE)
    sa = sent.reindex(W.index).ffill().bfill()
    s_corr = {}
    for l in legs:
        c = float(pd.Series(W[f"w_{l}"].values, index=W.index).corr(sa))
        s_corr[l] = round(c, 3)
    rows = []
    for name, e, f in (("PPO_WF", ppo_eq, beh["total_fees"]),
                       ("BTC_BH", btc_e, FEE * 2), ("GOLD_BH", gld_e, FEE * 2)):
        s = perf_stats(e)
        s.update({"strategy": name, "total_fees": round(float(f), 3)})
        if name == "PPO_WF":
            s.update({"total_trades": beh["est_trades"]})
        rows.append(s)
    rows.extend(per_year)
    for name, e in (("BTC_BH", btc_e), ("GOLD_BH", gld_e)):
        for y in a.years:
            ey = e[e.index.year == y]
            if len(ey) > 5:
                sy = perf_stats(ey)
                sy.update({"strategy": name, "year": int(y)})
                rows.append(sy)
    res = {"params": {k: str(v) for k, v in vars(a).items()}, "legs": legs,
           "behavior": beh, "sent_corr": s_corr, "summary": rows,
           "runtime_s": round(time.time() - t0, 1)}
    (a.outdir / "metrics.json").write_text(json.dumps(res, indent=2))
    print("=" * 100)
    print("  PHASE 13 PPO WALK-FORWARD AUDIT")
    print(pd.DataFrame([r for r in rows if "year" not in r]).to_string(index=False))
    print("-" * 100)
    print(pd.DataFrame([r for r in rows if "year" in r]).sort_values(
        ["strategy", "year"]).to_string(index=False))
    print(f"  behavior={beh}")
    print(f"  sent_corr={s_corr} runtime={res['runtime_s']}s")
    print("=" * 100)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


