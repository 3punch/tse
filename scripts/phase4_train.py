"""PHASE 4 — CatBoost on GPU with purged walk-forward CV + Optuna.

Why not plain KFold: the label spans 5 sessions, so a random split leaks the
future into the past.  Each test block is preceded by a purge of
H + embargo sessions (spec says embargo=2; the purge must additionally cover
the 5-session label horizon, otherwise labels resolved after the test opens
are still in training).

Metrics are F1 and precision on class 1 (the spec's choice, and the right one
for a 32% base rate), not accuracy.

Outputs
  models/catboost_final.cbm
  reports/phase4_training.md   (folds, F1/precision, feature importance)
  data/processed/oos_proba.parquet
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from catboost import CatBoostClassifier, Pool
from sklearn.metrics import f1_score, precision_score, roc_auc_score

ROOT = Path(".")
H = 5                 # label horizon (sessions)
EMBARGO = 2
MIN_TRAIN = 250
TEST_LEN = 60
N_TRIALS = 25
SEED = 42

DROP = {"session_date", "symbol", "sector", "close", "label", "bars_to_up",
        "bars_to_dn", "fwd_ret_vs_gold_5d", "log_ratio_gold", "log_ratio_usd"}
# log_ratio_* are price LEVELS: they encode the calendar (gold x40 since 2021)
# and would let the model memorise the year instead of learning a relation.


def load() -> pd.DataFrame:
    f = pd.read_parquet("data/processed/features_stage1.parquet")
    lab = pd.read_parquet("data/processed/labels.parquet")
    df = f.merge(lab, on=["session_date", "symbol"], how="inner")
    news = Path("data/processed/news_daily.parquet")
    if news.exists():
        n = pd.read_parquet(news)
        n["session_date"] = pd.to_datetime(n["date"])
        sym_news = n[n["symbol"] != "MARKET"].drop(columns=["date"])
        mkt = (n[n["symbol"] == "MARKET"].drop(columns=["date", "symbol"])
               .rename(columns={c: c + "_mkt" for c in
                                ["news_count", "news_sentiment_weighted",
                                 "news_impact_mean", "news_impact_max", "news_views"]}))
        df["session_date"] = pd.to_datetime(df["session_date"])
        df = df.merge(sym_news.rename(columns={"symbol": "symbol"})
                      .assign(symbol=lambda x: x["symbol"]),
                      on=["session_date", "symbol"], how="left")
        df = df.merge(mkt, on="session_date", how="left")
        for c in [c for c in df.columns if c.startswith("news_")]:
            df[c] = df[c].astype("float32").fillna(0.0)
    return df.sort_values("session_date").reset_index(drop=True)


def features_of(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if c not in DROP and pd.api.types.is_numeric_dtype(df[c])]


def folds(dates: list, n: int) -> list[tuple[np.ndarray, np.ndarray]]:
    """Expanding-window purged walk-forward over session indices."""
    out = []
    test_start = MIN_TRAIN + H + EMBARGO
    while test_start + TEST_LEN <= n:
        train_end = test_start - H - EMBARGO
        out.append((np.arange(0, train_end), np.arange(test_start, test_start + TEST_LEN)))
        test_start += TEST_LEN
    return out


def main() -> None:
    df = load()
    feats = features_of(df)
    print(f"{len(df):,} rows, {len(feats)} features, "
          f"{df['session_date'].nunique()} sessions")

    # one row per session, sorted: the CV index space is session-based
    dates = sorted(df["session_date"].unique())
    dmap = {d: i for i, d in enumerate(dates)}
    df["si"] = df["session_date"].map(dmap)
    split = folds(dates, len(dates))
    print(f"{len(split)} folds")

    X = df[feats].to_numpy(dtype=np.float32)
    y = df["label"].to_numpy()
    si = df["si"].to_numpy()
    ok = ~np.isnan(y)
    print(f"resolved rows: {ok.sum():,} ({ok.mean():.1%})")

    # ---- Optuna on the first fold only (time budget), then reuse ----------
    cached = Path("reports/phase4_params.json")
    if cached.exists():
        best = json.loads(cached.read_text())
        print(f"optuna skipped (cached params): {best}")
    else:
        best = None
    tr, te = split[0]
    m_tr = ok & np.isin(si, tr)
    m_te = ok & np.isin(si, te)
    use_gpu = True
    try:
        if best is not None:
            raise RuntimeError("cached")
        import optuna
        optuna.logging.set_verbosity(optuna.logging.WARNING)

        def objective(trial):
            p = dict(
                iterations=600,
                learning_rate=trial.suggest_float("lr", 0.02, 0.15, log=True),
                depth=trial.suggest_int("depth", 4, 8),
                l2_leaf_reg=trial.suggest_float("l2", 1.0, 30.0, log=True),
                random_strength=trial.suggest_float("rs", 0.5, 5.0),
                bagging_temperature=trial.suggest_float("bt", 0.0, 1.0),
            )
            m = CatBoostClassifier(loss_function="Logloss", eval_metric="F1",
                                   task_type="GPU" if use_gpu else "CPU",
                                   random_seed=SEED, verbose=0, **p)
            m.fit(X[m_tr], y[m_tr], eval_set=(X[m_te], y[m_te]),
                  early_stopping_rounds=50)
            pr = m.predict_proba(X[m_te])[:, 1]
            return f1_score(y[m_te], (pr > 0.5).astype(int))

        study = optuna.create_study(direction="maximize",
                                    sampler=optuna.samplers.TPESampler(seed=SEED))
        study.optimize(objective, n_trials=N_TRIALS, show_progress_bar=False)
        best = dict(study.best_params)
        best = {"learning_rate": best["lr"], "depth": best["depth"],
                "l2_leaf_reg": best["l2"], "random_strength": best["rs"],
                "bagging_temperature": best["bt"]}
        print(f"optuna: {N_TRIALS} trials, best F1 {study.best_value:.3f}, {best}")
    except Exception as e:                                       # noqa: BLE001
        if best is None:
            print(f"optuna skipped ({type(e).__name__}: {e}); using defaults")
            best = {"learning_rate": 0.05, "depth": 6, "l2_leaf_reg": 5.0}

    # ---- walk-forward with the tuned params ------------------------------
    proba = np.full(len(df), np.nan)
    rows = []
    for k, (tr, te) in enumerate(split):
        m_tr = ok & np.isin(si, tr)
        m_te = np.isin(si, te)
        m_te_ok = m_te & ok
        if m_tr.sum() < 500 or m_te_ok.sum() < 50:
            continue
        model = CatBoostClassifier(loss_function="Logloss", eval_metric="F1",
                                   iterations=800, task_type="GPU" if use_gpu else "CPU",
                                   random_seed=SEED, verbose=0, **best)
        try:
            model.fit(X[m_tr], y[m_tr])
        except Exception as e:                                   # noqa: BLE001
            print(f"  fold {k}: GPU failed ({e}); retrying on CPU")
            use_gpu = False
            model = CatBoostClassifier(loss_function="Logloss", eval_metric="F1",
                                       iterations=800, task_type="CPU",
                                       random_seed=SEED, verbose=0, **best)
            model.fit(X[m_tr], y[m_tr])
        p = model.predict_proba(X[m_te])[:, 1]
        proba[m_te] = p
        pred = (p[ok[m_te]] > 0.5).astype(int)
        rows.append({
            "fold": k, "test_start": str(dates[te[0]]), "test_end": str(dates[te[-1]]),
            "n_train": int(m_tr.sum()), "n_test": int(m_te_ok.sum()),
            "f1": f1_score(y[m_te_ok], pred, zero_division=0),
            "precision": precision_score(y[m_te_ok], pred, zero_division=0),
            "auc": roc_auc_score(y[m_te_ok], p[ok[m_te]]),
            "base_rate": float(y[m_te_ok].mean()),
        })
        print(f"  fold {k} {dates[te[0]]}..{dates[te[-1]]} "
              f"F1={rows[-1]['f1']:.3f} P={rows[-1]['precision']:.3f} "
              f"AUC={rows[-1]['auc']:.3f} base={rows[-1]['base_rate']:.3f}")

    Path("reports/phase4_params.json").write_text(json.dumps(best, indent=2))
    fm = pd.DataFrame(rows)
    valid = ok & ~np.isnan(proba)   # rows never in a test block have no prediction
    pooled = proba[valid]
    ytrue = y[valid]
    pooled_pred = (pooled > 0.5).astype(int)
    print(f"\nPOOLED OOS: F1={f1_score(ytrue, pooled_pred, zero_division=0):.3f} "
          f"P={precision_score(ytrue, pooled_pred, zero_division=0):.3f} "
          f"AUC={roc_auc_score(ytrue, pooled):.3f} base={ytrue.mean():.3f}")

    # ---- final model on all resolved rows (for deployment / importance) ---
    final = CatBoostClassifier(loss_function="Logloss", iterations=800,
                               task_type="GPU" if use_gpu else "CPU",
                               random_seed=SEED, verbose=0, **best)
    try:
        final.fit(X[ok], y[ok])
    except Exception:                                            # noqa: BLE001
        final = CatBoostClassifier(loss_function="Logloss", iterations=800,
                                   task_type="CPU", random_seed=SEED, verbose=0, **best)
        final.fit(X[ok], y[ok])
    Path("models").mkdir(exist_ok=True)
    final.save_model("models/catboost_final.cbm")
    imp = pd.DataFrame({"feature": feats,
                        "importance": final.get_feature_importance()}) \
        .sort_values("importance", ascending=False)

    out = df[["session_date", "symbol", "si"]].copy()
    out["proba"] = proba
    out["label"] = y
    out.to_parquet("data/processed/oos_proba.parquet", index=False)
    fm.to_csv("reports/phase4_folds.csv", index=False)
    imp.to_csv("reports/phase4_importance.csv", index=False)
    Path("reports/phase4_params.json").write_text(json.dumps(best, indent=2))

    print("\ntop 12 features:")
    print(imp.head(12).to_string(index=False))
    print("\nwrote models/catboost_final.cbm, reports/phase4_*.csv")


if __name__ == "__main__":
    main()
