"""Ablation training — same folds, same seed, leakage features removed.

Two variants, because the brief contains a contradiction: it says drop every
`news_*` column that is zero in 2021-2024, and also says keep the sentiment
columns zero-filled.  Every news column is zero before 2025, so keeping them
still leaves a "this is 2025" flag.  Both are trained so the table shows what
each choice costs.

  A1 "literal" : drop calendar + news count/volume, keep sentiment zero-filled
  A2 "clean"   : drop calendar + every news column

Usage: python scripts/ablation_train.py A1|A2
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from catboost import CatBoostClassifier
from sklearn.metrics import f1_score, precision_score, roc_auc_score

sys.path.insert(0, str(Path(__file__).parent))
import phase4_train as p4  # noqa: E402  (reuse load/folds so the split is identical)

CAL = ["j_month", "j_day", "days_to_j_month_end", "is_nowruz_window"]
NEWS_COUNT = ["news_count", "news_views", "news_count_mkt", "news_views_mkt"]
NEWS_ALL = [c for c in ["news_count", "news_views", "news_count_mkt", "news_views_mkt",
                        "news_sentiment_weighted", "news_impact_mean", "news_impact_max",
                        "news_sentiment_weighted_mkt", "news_impact_mean_mkt",
                        "news_impact_max_mkt"]]

TAG = sys.argv[1] if len(sys.argv) > 1 else "A1"
DROP = CAL + (NEWS_COUNT if TAG == "A1" else NEWS_ALL)


def main() -> None:
    df = p4.load()
    feats = [c for c in p4.features_of(df) if c not in DROP]
    print(f"[{TAG}] {len(df):,} rows, {len(feats)} features (dropped {len(DROP)})")
    print(f"[{TAG}] dropped: {DROP}")

    dates = sorted(df["session_date"].unique())
    dmap = {d: i for i, d in enumerate(dates)}
    df["si"] = df["session_date"].map(dmap)
    split = p4.folds(dates, len(dates))

    X = df[feats].to_numpy(dtype=np.float32)
    y = df["label"].to_numpy()
    si = df["si"].to_numpy()
    ok = ~np.isnan(y)

    # ---- Optuna, 25 trials, identical seed and search space ---------------
    tr, te = split[0]
    m_tr = ok & np.isin(si, tr)
    m_te = ok & np.isin(si, te)
    import optuna
    optuna.logging.set_verbosity(optuna.logging.WARNING)

    def objective(trial):
        p = dict(iterations=600,
                 learning_rate=trial.suggest_float("lr", 0.02, 0.15, log=True),
                 depth=trial.suggest_int("depth", 4, 8),
                 l2_leaf_reg=trial.suggest_float("l2", 1.0, 30.0, log=True),
                 random_strength=trial.suggest_float("rs", 0.5, 5.0),
                 bagging_temperature=trial.suggest_float("bt", 0.0, 1.0))
        m = CatBoostClassifier(loss_function="Logloss", eval_metric="F1",
                               task_type="GPU", random_seed=p4.SEED, verbose=0, **p)
        m.fit(X[m_tr], y[m_tr], eval_set=(X[m_te], y[m_te]), early_stopping_rounds=50)
        pr = m.predict_proba(X[m_te])[:, 1]
        return f1_score(y[m_te], (pr > 0.5).astype(int))

    study = optuna.create_study(direction="maximize",
                                sampler=optuna.samplers.TPESampler(seed=p4.SEED))
    study.optimize(objective, n_trials=25, show_progress_bar=False)
    b = study.best_params
    best = {"learning_rate": b["lr"], "depth": b["depth"], "l2_leaf_reg": b["l2"],
            "random_strength": b["rs"], "bagging_temperature": b["bt"]}
    print(f"[{TAG}] optuna 25 trials, best F1 {study.best_value:.3f}: {best}")

    # ---- walk-forward ----------------------------------------------------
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
                                   verbose=0, **best)
        model.fit(X[m_tr], y[m_tr])
        pr = model.predict_proba(X[m_te])[:, 1]
        proba[m_te] = pr
        rows.append({"fold": k, "f1": f1_score(y[m_te_ok], (pr[ok[m_te]] > 0.5).astype(int),
                                               zero_division=0),
                     "precision": precision_score(y[m_te_ok], (pr[ok[m_te]] > 0.5).astype(int),
                                                  zero_division=0),
                     "auc": roc_auc_score(y[m_te_ok], pr[ok[m_te]]),
                     "base_rate": float(y[m_te_ok].mean())})
        print(f"  fold {k} F1={rows[-1]['f1']:.3f} AUC={rows[-1]['auc']:.3f}")

    valid = ok & ~np.isnan(proba)
    from scipy.stats import spearmanr
    ic_all = spearmanr(proba[valid], y[valid]).statistic
    per_year = {}
    vy = pd.Series(y[valid])
    vp = pd.Series(proba[valid])
    vd = pd.to_datetime(df.loc[valid, "session_date"]).dt.year.to_numpy()
    for yr in sorted(set(vd)):
        mm = vd == yr
        per_year[int(yr)] = float(spearmanr(vp[mm], vy[mm]).statistic)

    fm = pd.DataFrame(rows)
    print(f"[{TAG}] POOLED F1={f1_score(y[valid], (proba[valid] > 0.5).astype(int)):.3f} "
          f"P={precision_score(y[valid], (proba[valid] > 0.5).astype(int)):.3f} "
          f"AUC={roc_auc_score(y[valid], proba[valid]):.3f} IC={ic_all:.4f}")
    print(f"[{TAG}] IC by year: {per_year}")

    final = CatBoostClassifier(loss_function="Logloss", iterations=800, task_type="GPU",
                               random_seed=p4.SEED, verbose=0, **best)
    final.fit(X[ok], y[ok])
    final.save_model(f"models/catboost_{TAG}.cbm")
    imp = pd.DataFrame({"feature": feats,
                        "importance": final.get_feature_importance()}) \
        .sort_values("importance", ascending=False)
    imp.to_csv(f"reports/ablation_importance_{TAG}.csv", index=False)

    out = df[["session_date", "symbol", "si"]].copy()
    out["proba"] = proba
    out["label"] = y
    out.to_parquet(f"data/processed/oos_proba_{TAG}.parquet", index=False)
    Path(f"reports/ablation_metrics_{TAG}.json").write_text(json.dumps({
        "tag": TAG, "n_features": len(feats), "dropped": DROP,
        "pooled_f1": float(f1_score(y[valid], (proba[valid] > 0.5).astype(int))),
        "pooled_precision": float(precision_score(y[valid], (proba[valid] > 0.5).astype(int))),
        "pooled_auc": float(roc_auc_score(y[valid], proba[valid])),
        "ic": float(ic_all), "ic_by_year": per_year,
        "best_params": best, "n_folds": len(rows),
    }, indent=2))
    print(f"[{TAG}] top 10 features:")
    print(imp.head(10).to_string(index=False))
    print(f"[{TAG}] wrote models/catboost_{TAG}.cbm, oos_proba_{TAG}.parquet")


if __name__ == "__main__":
    main()
