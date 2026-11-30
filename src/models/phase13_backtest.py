"""phase13_backtest.py — walk-forward 2022->2026 litmus: TACTICAL vs BTC_BH vs GOLD_BH."""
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

import phase13_data as p13d
import phase13_features as p13f
import phase13_sentiment as p13s
from phase13_env import FEE, MultiAssetEnv
from phase13_agent import PPOTrader, RegimeMVPolicy

logger = logging.getLogger("phase13_bt")
OUTDIR = REPO_ROOT / ".cache" / "phase13"
LEG_OF = {"BTC/USDT": "BTCUSDT", "ETH/USDT": "ETHUSDT", "SOL/USDT": "SOLUSDT",
          "EURUSD=X": "EURUSD", "GC=F": "XAUUSD"}


def load_or_fetch(symbols, fx, timeframe, since, outdir) -> dict:
    legs = {}
    for s in symbols:
        tag = s.replace("/", "") + f"_{timeframe}"
        p = outdir / f"ohlcv_{tag}.parquet"
        if not p.exists():
            legs[LEG_OF[s]] = p13d.fetch_binance(s, timeframe, since)
            p13d.save(legs[LEG_OF[s]], tag, outdir)
        else:
            legs[LEG_OF[s]] = pd.read_parquet(p)
    for t in fx:
        name = p13d.FX_DEFAULTS.get(t, t)
        tag = name + "_1d"
        p = outdir / f"ohlcv_{tag}.parquet"
        if not p.exists():
            legs[name] = p13d.fetch_yf(t, since)
            p13d.save(legs[name], tag, outdir)
        else:
            legs[name] = pd.read_parquet(p)
    return legs


def perf_stats(eq: pd.Series) -> dict:
    r = eq.pct_change().dropna()
    n = len(eq)
    yrs = max(n / 365.0, 1e-9)
    cum = float(eq.iloc[-1] / eq.iloc[0] - 1) * 100
    ann = (float(eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1) * 100
    dd = float(((eq.cummax() - eq) / eq.cummax()).max()) * 100
    sh = float(r.mean() / (r.std() + 1e-12) * np.sqrt(365)) if len(r) > 5 else 0.0
    dn = r[r < 0].std()
    so = float(r.mean() / (dn + 1e-12) * np.sqrt(365)) if len(r) > 5 else 0.0
    win = float((r.resample("ME").apply(lambda x: (1 + x).prod() - 1) > 0).mean()
                * 100) if len(r) > 30 else 0.0
    return {"cum_pct": round(cum, 2), "ann_pct": round(ann, 2),
            "maxdd_pct": round(dd, 2), "sharpe": round(sh, 3),
            "sortino": round(so, 3), "win_rate_pct": round(win, 1),
            "months": int(n // 30)}

def run_policy_weights(policy, F, P, legs, fee=FEE):
    idx = F.index
    eq, w_prev, fees = [1.0], np.zeros(len(legs)), 0.0
    for k in range(len(idx) - 1):
        w = np.clip(policy.get_weights(k), -1.0, 1.0)
        turn = float(np.abs(w - w_prev).sum())
        cost = fee * turn
        fees += cost
        r = (P[legs].iloc[k + 1].values / P[legs].iloc[k].values - 1.0)
        eq.append(eq[-1] * (1 + float((w * r).sum()) - cost))
        w_prev = w
    return pd.Series(eq, index=idx), fees


def buy_hold(P, leg, fee=FEE):
    return P[leg] / P[leg].iloc[0], fee * 2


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
    p.add_argument("--agent", choices=["mv", "ppo"], default="mv")
    p.add_argument("--ppo-steps", type=int, default=60000)
    p.add_argument("--outdir", type=Path, default=OUTDIR)
    a = p.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    legs_d = load_or_fetch(a.symbols, a.fx, a.timeframe, a.since, a.outdir)
    legs = list(legs_d.keys())
    P = pd.concat({k: v["close"].rename(k) for k, v in legs_d.items()},
                  axis=1).sort_index()
    P = P.reindex(pd.date_range(P.index.min(), P.index.max(), freq="D"))
    P = P.bfill(limit=30).ffill().dropna()
    P = P[P.index.year.isin([2021] + a.years)]
    ref = P["BTCUSDT"].pct_change() if "BTCUSDT" in P.columns \
        else P.iloc[:, 0].pct_change()
    sent = p13s.build_index(P.index, ref)
    F, leg_cols = p13f.build_matrix(
        {k: pd.DataFrame({"close": P[k], "high": P[k], "low": P[k]}) for k in legs},
        sent)
    Ft = F[F.index.year.isin(a.years)]
    Pt = P.loc[Ft.index]
    if a.agent == "ppo":
        mk = lambda: MultiAssetEnv(Ft, Pt, leg_cols)  # noqa: E731
        tr = PPOTrader(mk, len(leg_cols)).train(a.ppo_steps)
        eq, _ = tr.rollout(MultiAssetEnv(Ft, Pt, leg_cols))
        fees, tag = FEE * 40, "PPO"
    else:
        eq, fees = run_policy_weights(RegimeMVPolicy(Ft, Pt, leg_cols),
                                      Ft, Pt, leg_cols)
        tag = "MV"
    gl = "XAUUSD" if "XAUUSD" in leg_cols else leg_cols[-1]
    btc_e, _ = buy_hold(Pt, "BTCUSDT")
    gld_e, _ = buy_hold(Pt, gl)
    rows = []
    for name, e, f in ((f"TACTICAL_{tag}", eq, fees), ("BTC_BH", btc_e, FEE * 2),
                       ("GOLD_BH", gld_e, FEE * 2)):
        s = perf_stats(e)
        s.update({"strategy": name, "total_fees": round(float(f), 2)})
        rows.append(s)
        for y in sorted(Pt.index.year.unique()):
            ey = e[e.index.year == y]
            if len(ey) > 5:
                sy = perf_stats(ey)
                sy.update({"strategy": name, "year": int(y)})
                rows.append(sy)
    res = {"params": {k: str(v) for k, v in vars(a).items()},
           "legs": legs, "summary": rows, "runtime_s": round(time.time() - t0, 1)}
    (a.outdir / "metrics.json").write_text(json.dumps(res, indent=2))
    eq.to_csv(a.outdir / "equity.csv")
    print("=" * 100)
    print("  PHASE 13 GLOBAL TACTICAL AGENT - LITMUS (long/short, 5bps)")
    print(pd.DataFrame([r for r in rows if "year" not in r]).to_string(index=False))
    print("-" * 100)
    print(pd.DataFrame([r for r in rows if "year" in r]).to_string(index=False))
    print(f"  legs={legs} agent={tag} runtime={res['runtime_s']}s")
    print("=" * 100)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
