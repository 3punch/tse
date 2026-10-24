"""M5 trainers — L2 (rank target) and L3 (feature block).

L2: CatBoost YetiRank on the forward excess return over gold, grouped by
    session so the model learns a cross-sectional ordering, not a level.
L3: the same h3 binary target as the baseline, plus one block of features
    (cross-sectional ranks, index/gold/USD regime, 5m microstructure).

Both use the identical purged walk-forward (purge = horizon + 2) and write
`proba` (a score for L2) to data/processed/oos_proba_<tag>.parquet.

Usage: python scripts/m5_train.py l2a|l2b|l3
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from catboost import CatBoost, CatBoostClassifier, Pool

sys.path.insert(0, str(Path(__file__).parent))
import phase4_train as p4  # noqa: E402

CAL = ["j_month", "j_day", "days_to_j_month_end", "is_nowruz_window"]
NEWS = ["news_count", "news_views", "news_count_mkt", "news_views_mkt",
        "news_sentiment_weighted", "news_impact_mean", "news_impact_max",
        "news_sentiment_weighted_mkt", "news_impact_mean_mkt",
        "news_impact_max_mkt"]
MIN_TRAIN, TEST_LEN, EMBARGO = 250, 60, 2


def folds(n_days: int, h: int):
    out, start = [], MIN_TRAIN + h + EMBARGO
    while start + TEST_LEN <= n_days:
        out.append((np.arange(0, start - h - EMBARGO), np.arange(start, start + TEST_LEN)))
        start += TEST_LEN
    return out


def add_l3_block(df: pd.DataFrame, panel: pd.DataFrame, gold: pd.Series) -> tuple[pd.DataFrame, list[str]]:
    """Cross-sectional ranks + regime + 5m microstructure."""
    d = df.copy()
    base = ["ret_vs_gold", "mom_5d_vs_gold", "mom_20d_vs_gold", "vol_1d", "turnover_rial"]
    for c in base:
        d[f"xs_{c}"] = d.groupby("session_date")[c].rank(pct=True).astype("float32")

    g = gold.reindex(pd.DatetimeIndex(sorted(d["session_date"].unique()))).ffill()
    gd = pd.DataFrame({"session_date": g.index, "g": g.to_numpy()})
    gd["gold_t5"] = np.log(gd["g"] / gd["g"].shift(5)).astype("float32")
    gd["gold_t20"] = np.log(gd["g"] / gd["g"].shift(20)).astype("float32")
    gd["gold_v20"] = np.log(gd["g"]).diff().rolling(20).std().astype("float32")
    d = d.merge(gd[["session_date", "gold_t5", "gold_t20", "gold_v20"]],
                on="session_date", how="left")

    usd = pd.read_csv("data/raw/usd_daily.csv", parse_dates=["date"]) \
        .set_index("date")["usd_irr"].sort_index()
    u = usd.reindex(pd.DatetimeIndex(gd["session_date"])).ffill()
    ud = pd.DataFrame({"session_date": gd["session_date"].to_numpy(),
                       "usd_t5": np.log(u / u.shift(5)).to_numpy(),
                       "usd_t20": np.log(u / u.shift(20)).to_numpy()}).astype(
        {"usd_t5": "float32", "usd_t20": "float32"})
    d = d.merge(ud, on="session_date", how="left")

    # 5m-derived: trade-count surprise and volume surprise vs their 20d mean
    tc = d.groupby("symbol")["avg_trade_size"].transform(lambda s: s / s.rolling(20, min_periods=5).mean())
    d["tc_surprise"] = tc.astype("float32")
    d["vol_surprise"] = d["vol_ratio_20d"].astype("float32")
    new = [f"xs_{c}" for c in base] + ["gold_t5", "gold_t20", "gold_v20",
                                       "usd_t5", "usd_t20", "tc_surprise"]
    return d, new


def main() -> None:
    tag = sys.argv[1]
    df = p4.load()
    panel = pd.read_parquet("data/processed/panel_v2.parquet")
    gold = pd.read_csv("data/raw/gold_daily.csv", parse_dates=["date"]) \
        .set_index("date")["gold_irr"].sort_index()
    df["session_date"] = pd.to_datetime(df["session_date"])
    feats = [c for c in p4.features_of(df) if c not in CAL + NEWS]

    if tag == "l3":
        df, extra = add_l3_block(df, panel, gold)
        feats = feats + extra
        h = 3
        print(f"[l3] {len(feats)} features (+{len(extra)})")
    else:
        h = 3 if tag == "l2a" else 5
        print(f"[{tag}] {len(feats)} features, horizon {h}")

    dates = sorted(df["session_date"].unique())
    dmap = {d: i for i, d in enumerate(dates)}
    df["si"] = df["session_date"].map(dmap)
    split = folds(len(dates), h)

    X = df[feats].to_numpy(dtype=np.float32)
    si = df["si"].to_numpy()

    if tag == "l3":
        # BUG FIX (M6 item 4): df["label"] from p4.load() is the 5-day barrier,
        # while the purge used h=3 -> wrong target AND label overlap into the
        # test block.  Rebuild the 3-day label and purge for 5 sessions.
        from m3_train import build_labels
        df["label3"] = build_labels(df, 3, 0.03, -0.015)
        y = df["label3"].to_numpy()
        ok = ~np.isnan(y)
        h = 5
    else:
        # forward excess return over gold, h sessions
        g = gold.reindex(pd.DatetimeIndex(dates)).ffill()
        g_fwd = (g.shift(-h) / g - 1).to_numpy()
        wide = df.pivot(index="session_date", columns="symbol", values="close")
        s_fwd = (wide.shift(-h) / wide - 1)
        gs = pd.Series(g_fwd, index=wide.index)
        rel = (1 + s_fwd).div(1 + gs, axis=0) - 1
        fwd = rel.stack().rename("y").reset_index()
        fwd.columns = ["session_date", "symbol", "y"]
        df = df.merge(fwd, on=["session_date", "symbol"], how="left")
        y = df["y"].to_numpy()
        ok = ~np.isnan(y)
        print(f"[{tag}] target: forward {h}d excess, resolved {ok.mean():.1%}")

    proba = np.full(len(df), np.nan)
    for k, (tr, te) in enumerate(split):
        m_tr = ok & np.isin(si, tr)
        m_te = np.isin(si, te)
        if m_tr.sum() < 500 or m_te.sum() < 50:
            continue
        if tag == "l3":
            model = CatBoostClassifier(loss_function="Logloss", iterations=800,
                                       task_type="GPU", random_seed=p4.SEED,
                                       verbose=0, **p4.json.loads(
                                           Path("reports/phase4_params.json").read_text()))
            model.fit(X[m_tr], y[m_tr])
            proba[m_te] = model.predict_proba(X[m_te])[:, 1]
        else:
            # YetiRank: one group per session, ranking the cross-section
            gtr = si[m_tr]
            pool = Pool(X[m_tr], label=y[m_tr], group_id=gtr)
            model = CatBoost(params={"loss_function": "YetiRank", "iterations": 500,
                                     "learning_rate": 0.05, "depth": 6,
                                     "task_type": "GPU", "random_seed": p4.SEED,
                                     "verbose": 0})
            model.fit(pool)
            proba[m_te] = model.predict(X[m_te])
        if k % 5 == 0:
            print(f"  [{tag}] fold {k} done")

    out = df[["session_date", "symbol", "si"]].copy()
    out["proba"] = proba
    out["label"] = y if tag == "l3" else np.nan
    out.to_parquet(f"data/processed/oos_proba_{tag}.parquet", index=False)
    print(f"[{tag}] wrote oos_proba_{tag}.parquet, "
          f"{np.isfinite(proba).sum():,} predictions")


if __name__ == "__main__":
    main()
