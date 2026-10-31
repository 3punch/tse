"""M3 — retrain A2 with a different label horizon, optionally with news.

A2 = 22 price/volatility features, CatBoost GPU, purged walk-forward.
The purge is `horizon + 2` so a label resolved after the test opens can never
be in training.

Usage:
  python scripts/m3_train.py --tag h5  --h 5  --up 0.04 --dn -0.02
  python scripts/m3_train.py --tag h10 --h 10 --up 0.06 --dn -0.03
  python scripts/m3_train.py --tag h3  --h 3  --up 0.03 --dn -0.015
  python scripts/m3_train.py --tag news --h 5 --up 0.04 --dn -0.02 --news
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from catboost import CatBoostClassifier
from scipy.stats import spearmanr
from sklearn.metrics import f1_score, precision_score, roc_auc_score

sys.path.insert(0, str(Path(__file__).parent))
import phase4_train as p4  # noqa: E402

CAL = ["j_month", "j_day", "days_to_j_month_end", "is_nowruz_window"]
NEWS_ALL = ["news_count", "news_views", "news_count_mkt", "news_views_mkt",
            "news_sentiment_weighted", "news_impact_mean", "news_impact_max",
            "news_sentiment_weighted_mkt", "news_impact_mean_mkt",
            "news_impact_max_mkt"]
MIN_TRAIN, TEST_LEN, EMBARGO = 250, 60, 2


def build_labels(df: pd.DataFrame, h: int, up: float, dn: float) -> pd.Series:
    """Triple barrier on gold-relative returns, h sessions ahead."""
    lab = pd.Series(np.nan, index=df.index)
    for _, g in df.groupby("symbol", sort=True):
        r = g["ret_vs_gold"].to_numpy()
        n = len(g)
        first_up = np.full(n, np.inf)
        first_dn = np.full(n, np.inf)
        cum = np.zeros(n)
        for k in range(1, h + 1):
            cum = cum + np.roll(r, -k)
            cum[np.arange(n) >= n - k] = np.nan
            up_hit = (cum >= up) & np.isinf(first_up)
            dn_hit = (cum <= dn) & np.isinf(first_dn)
            first_up[up_hit] = k
            first_dn[dn_hit] = k
        v = np.where(np.isinf(first_up) & np.isinf(first_dn), np.nan,
                     np.where(first_up < first_dn, 1.0, 0.0))
        lab.loc[g.index] = v
    return lab


def folds(n_days: int, h: int):
    out = []
    start = MIN_TRAIN + h + EMBARGO
    while start + TEST_LEN <= n_days:
        out.append((np.arange(0, start - h - EMBARGO), np.arange(start, start + TEST_LEN)))
        start += TEST_LEN
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--h", type=int, default=5)
    ap.add_argument("--up", type=float, default=0.04)
    ap.add_argument("--dn", type=float, default=-0.02)
    ap.add_argument("--news", action="store_true")
    a = ap.parse_args()

    df = p4.load()                      # features + labels(5d) + old news
    feats = [c for c in p4.features_of(df) if c not in CAL + NEWS_ALL]
    print(f"[{a.tag}] base A2 features: {len(feats)}")

    if a.news:
        nd = pd.read_parquet("data/processed/news_daily_v2.parquet")
        mkt = nd[nd["symbol"] == "MARKET"].copy()
        mkt["session_date"] = pd.to_datetime(mkt["usable_on"])
        # several publication dates can share one usable session: collapse
        # them first, otherwise the merge duplicates feature rows (and labels)
        mkt["_x"] = (mkt["news_sentiment_weighted"] * mkt["news_impact_mean"] / 10.0
                     * mkt["news_count"])
        mkt = (mkt.groupby("session_date")
               .apply(lambda g: pd.Series({
                   "news_sent_x_impact_mkt":
                       g["_x"].sum() / max(g["news_count"].sum(), 1.0)}),
                      include_groups=False)
               .reset_index())
        mkt["news_sent_x_impact_mkt"] = mkt["news_sent_x_impact_mkt"].astype("float32")
        df["session_date"] = pd.to_datetime(df["session_date"])
        df = df.merge(mkt[["session_date", "news_sent_x_impact_mkt"]],
                      on="session_date", how="left")
        df["news_sent_x_impact_mkt"] = df["news_sent_x_impact_mkt"].fillna(0.0)
        feats = feats + ["news_sent_x_impact_mkt"]
        cov = float((df["news_sent_x_impact_mkt"] != 0).mean())
        print(f"[{a.tag}] +1 embargoed news feature, non-zero share {cov:.1%}")

    df["label"] = build_labels(df, a.h, a.up, a.dn)
    print(f"[{a.tag}] labels h={a.h} up={a.up:+.1%} dn={a.dn:+.1%}, "
          f"resolved {df['label'].notna().mean():.1%}, base {df['label'].mean():.3f}")

    dates = sorted(df["session_date"].unique())
    dmap = {d: i for i, d in enumerate(dates)}
    df["si"] = df["session_date"].map(dmap)
    split = folds(len(dates), a.h)

    X = df[feats].to_numpy(dtype=np.float32)
    y = df["label"].to_numpy()
    si = df["si"].to_numpy()
    ok = ~np.isnan(y)
    params = json.loads(Path("reports/phase4_params.json").read_text())

    proba = np.full(len(df), np.nan)
    rows = []
    for k, (tr, te) in enumerate(split):
        m_tr = ok & np.isin(si, tr)
        m_te = np.isin(si, te)
        m_te_ok = m_te & ok
        if m_tr.sum() < 500 or m_te_ok.sum() < 50:
            continue
        model = CatBoostClassifier(loss_function="Logloss", iterations=800,
                                   task_type="GPU", random_seed=p4.SEED,
                                   verbose=0, **params)
        model.fit(X[m_tr], y[m_tr])
        pr = model.predict_proba(X[m_te])[:, 1]
        proba[m_te] = pr
        rows.append({"fold": k, "f1": f1_score(y[m_te_ok], (pr[ok[m_te]] > 0.5).astype(int),
                                               zero_division=0),
                     "auc": roc_auc_score(y[m_te_ok], pr[ok[m_te]]),
                     "base": float(y[m_te_ok].mean())})
        if k % 4 == 0:
            print(f"  [{a.tag}] fold {k} F1={rows[-1]['f1']:.3f} AUC={rows[-1]['auc']:.3f}")

    valid = ok & ~np.isnan(proba)
    ic = float(spearmanr(proba[valid], y[valid]).statistic)
    vd = pd.to_datetime(df.loc[valid, "session_date"]).dt.year.to_numpy()
    ic_year = {int(yr): float(spearmanr(proba[valid][vd == yr], y[valid][vd == yr]).statistic)
               for yr in sorted(set(vd))}
    prec = float(precision_score(y[valid], (proba[valid] > 0.5).astype(int), zero_division=0))
    print(f"[{a.tag}] IC={ic:.4f} AUC={roc_auc_score(y[valid], proba[valid]):.3f} "
          f"P={prec:.3f} base={y[valid].mean():.3f}")
    print(f"[{a.tag}] IC by year: { {k: round(v,3) for k,v in ic_year.items()} }")

    out = df[["session_date", "symbol", "si"]].copy()
    out["proba"] = proba
    out["label"] = y
    out.to_parquet(f"data/processed/oos_proba_{a.tag}.parquet", index=False)
    Path(f"reports/m3_metrics_{a.tag}.json").write_text(json.dumps({
        "tag": a.tag, "h": a.h, "up": a.up, "dn": a.dn, "news": bool(a.news),
        "n_features": len(feats), "n_folds": len(rows),
        "ic": ic, "ic_by_year": ic_year, "auc": float(roc_auc_score(y[valid], proba[valid])),
        "precision": prec, "base_rate": float(y[valid].mean()),
    }, indent=2))
    pd.DataFrame(rows).to_csv(f"reports/m3_folds_{a.tag}.csv", index=False)
    print(f"[{a.tag}] wrote oos_proba_{a.tag}.parquet")

    # Deployable model. The walk-forward folds above are for EVALUATION — each
    # one is trained on a prefix and scored on data it never saw. The model that
    # ships must instead be fitted on every resolved row, otherwise it throws
    # away the most recent sessions. This was the missing step: the research
    # produced oos_proba_*.parquet for every tag but never a .cbm, which is why
    # live/scorer.py had nothing to load.
    Path("models").mkdir(exist_ok=True)
    m_full = CatBoostClassifier(loss_function="Logloss", iterations=800,
                                task_type="GPU", random_seed=p4.SEED,
                                verbose=0, **params)
    m_full.fit(X[ok], y[ok])
    model_path = Path(f"models/{a.tag}.cbm")
    m_full.save_model(str(model_path))
    Path(f"models/{a.tag}_features.json").write_text(json.dumps(feats, indent=2))
    print(f"[{a.tag}] saved {model_path} ({model_path.stat().st_size/1e6:.2f} MB, "
          f"{len(feats)} features, trained on {int(ok.sum()):,} resolved rows)")


if __name__ == "__main__":
    main()
