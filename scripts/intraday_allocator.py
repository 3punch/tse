"""Intraday allocator: 1-hour model over 22 assets, weights from the score.

Design locked by the user:
  - horizon: combined (1 hour for timing, 3 days for direction — the 3-day part
    is the existing h3 model, used here as a slow prior)
  - weights: derived directly from the model score
  - no trade cap: the cost gate is the only brake

Every bar, each of the 22 assets gets an expected 1-hour excess return over gold.
Weights come from a softmax over those expectations, so gold (E=0) holds the
residual whenever everything else is negative. Rebalancing happens only when the
required turnover justifies its own cost.

Output: fund_premium/intraday_allocator.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from catboost import CatBoostRegressor

sys.path.insert(0, str(Path(__file__).parent))

H = 12                    # bars in one hour
COST = 0.015              # round trip, applied to turnover
TEMP = 0.01               # softmax temperature, in return units
MIN_TURNOVER = 0.30       # only rebalance when L1 turnover exceeds this


def features(df: pd.DataFrame) -> pd.DataFrame:
    g = df.sort_values(["symbol", "ts"]).copy()
    grp = g.groupby("symbol")["close"]
    for k in (1, 3, 6, 12):
        g[f"r{k}"] = grp.pct_change(k)
    g["vol12"] = g.groupby("symbol")["ret1"].transform(lambda s: s.rolling(12).std())
    g["vol60"] = g.groupby("symbol")["ret1"].transform(lambda s: s.rolling(60).std())
    # position within the last hour's range
    hi = g.groupby("symbol")["close"].transform(lambda s: s.rolling(12).max())
    lo = g.groupby("symbol")["close"].transform(lambda s: s.rolling(12).min())
    g["pos_in_range"] = (g["close"] - lo) / (hi - lo).replace(0, np.nan)
    # volume surprise, stocks only
    v = g.groupby("symbol")["value"].transform(lambda s: s.rolling(12).mean())
    g["vol_surprise"] = (g["value"] / v.replace(0, np.nan)).clip(0, 10)
    # GOLD and USD have no traded volume: neutralise rather than drop them,
    # otherwise the two assets the model is supposed to compare against vanish.
    macro = g["symbol"].isin(["GOLD", "USD"])
    g.loc[macro, "vol_surprise"] = 1.0
    g["is_macro"] = macro.astype("float32")
    # forward 1-hour excess over gold
    fwd = grp.pct_change(H).shift(-H)
    gold_fwd = g[g.symbol == "GOLD"].set_index("ts")["close"].pct_change(H).shift(-H)
    g["fwd_ex"] = fwd - g["ts"].map(gold_fwd)
    return g


FEATS = ["r1", "r3", "r6", "r12", "vol12", "vol60", "pos_in_range",
         "vol_surprise", "is_macro"]


def main() -> None:
    df = pd.read_parquet("data/processed/panel_5m.parquet")
    df["ts"] = pd.to_datetime(df["ts"])
    df = features(df)
    df = df.dropna(subset=FEATS + ["fwd_ex"])
    print(f"training rows: {len(df):,} across {df.ts.dt.normalize().nunique()} sessions")

    # walk-forward by session blocks: train on the past, predict the next block
    sessions = np.array(sorted(df["session_date"].unique()))
    blocks = [sessions[i:i + 120] for i in range(0, len(sessions), 120)]
    preds = []
    for k in range(2, len(blocks)):
        tr_s = np.concatenate(blocks[:k])
        te_s = blocks[k]
        tr = df[df.session_date.isin(tr_s)]
        te = df[df.session_date.isin(te_s)]
        if len(tr) < 5000 or len(te) < 500:
            continue
        m = CatBoostRegressor(iterations=300, depth=6, learning_rate=0.05,
                              loss_function="RMSE", task_type="GPU",
                              random_seed=42, verbose=0)
        m.fit(tr[FEATS], tr["fwd_ex"])
        te = te.assign(E=m.predict(te[FEATS]))
        preds.append(te[["ts", "session_date", "symbol", "close", "E", "fwd_ex"]])
        print(f"  block {k}: train {len(tr):,} test {len(te):,}")
    P = pd.concat(preds, ignore_index=True)
    P.to_parquet("data/processed/intraday_scores.parquet", index=False)

    # ---- allocator: softmax weights, cost-gated rebalancing ----
    P = P.sort_values(["ts", "symbol"])
    w_prev = pd.Series(dtype=float)
    wealth, rows, rebal = 1.0, [], 0
    prev_ts = None
    px = P.pivot(index="ts", columns="symbol", values="close")
    for ts, g in P.groupby("ts"):
        e = g.set_index("symbol")["E"]
        if "GOLD" not in e.index:
            continue
        w = np.exp((e - e.max()) / TEMP)
        w = w / w.sum()
        if w_prev.empty:
            w_prev = w
            prev_ts = ts
            rows.append({"ts": ts, "wealth": wealth, "turnover": 0.0})
            continue
        # turnover on the union of names
        allw = w.reindex(w_prev.index.union(w.index)).fillna(0)
        prevw = w_prev.reindex(allw.index).fillna(0)
        turn = float((allw - prevw).abs().sum())
        if turn > MIN_TURNOVER:
            wealth *= (1 - COST * turn)
            w_prev = w
            rebal += 1
        # mark to market on the held weights
        if ts in px.index and prev_ts is not None:
            r = px.loc[ts] / px.loc[prev_ts] - 1
            port = float((prevw.reindex(r.index).fillna(0) * r).sum())
            wealth *= (1 + port)
        prev_ts = ts
        rows.append({"ts": ts, "wealth": wealth, "turnover": turn})
    eq = pd.DataFrame(rows).set_index("ts")
    gold_px = px["GOLD"].dropna()
    g_w = (gold_px / gold_px.iloc[0])
    eq.to_csv("fund_premium/intraday_allocator.csv")
    print(f"\nrebalances: {rebal}")
    print(f"terminal wealth {eq.wealth.iloc[-1]:.3f} vs gold {g_w.iloc[-1]:.3f}")
    print(f"ratio {eq.wealth.iloc[-1]/g_w.iloc[-1]:.3f}")


if __name__ == "__main__":
    main()
