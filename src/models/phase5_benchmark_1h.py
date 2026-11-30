"""
phase5_benchmark_1h.py
----------------------
Phase 5: benchmark TabPFN against tuned XGBoost / LightGBM / CatBoost on the
1-hour resampled stock + news dataset (see resample_1h.py).

Protocol
    * strict chronological split 70/15/15 on the 1H frame (no random splits)
    * hyper-parameter search is scored on the VALIDATION split only; the test
      split is touched once, for the final report
    * metrics: directional accuracy (regression sign + direction head), MAE,
      RMSE, MAPE (guarded), WMAPE, R2, RMSE skill vs a constant predictor
    * feature importance: gain for the GBDTs, permutation importance for TabPFN
    * flat candles (|next-hour return| < threshold) are excluded upstream

Usage:
    python src/models/phase5_benchmark_1h.py
"""

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = REPO_ROOT / "src" / "models"
if str(MODELS_DIR) not in sys.path:
    sys.path.insert(0, str(MODELS_DIR))

import baseline_stock_only as base  # noqa: E402

logger = logging.getLogger("phase5")

DATA = REPO_ROOT / ".cache" / "phase5" / "merged_stock_news_1h.parquet"
OUTDIR = REPO_ROOT / ".cache" / "phase5"
MAPE_FLOOR = 1e-4

TECH = ["log_return", "dist_sma_12", "dist_sma_26", "dist_ema_12", "dist_ema_26", "rsi_14",
        "macd_line", "macd_signal", "macd_hist", "bb_pct_b", "bb_width",
        "volume_log_change", "volatility_20", "hl_spread"]
NEWS = ["news_sentiment_mean", "news_sentiment_std", "news_sentiment_views_weighted",
        "news_sentiment_min", "news_sentiment_max", "news_positive_ratio",
        "news_negative_ratio", "news_channel_count", "news_article_count",
        "minutes_since_news"]
FULL = TECH + NEWS
TECH_ONLY = TECH


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
def load_frame(path: Path) -> pd.DataFrame:
    df = pd.read_parquet(path)
    df["DateTime"] = pd.to_datetime(df["DateTime"])
    missing = [c for c in FULL if c not in df.columns]
    if missing:
        raise KeyError(f"1H frame is missing feature columns: {missing}")
    df = df.sort_values(["DateTime", "Symbol"]).reset_index(drop=True)
    logger.info("1H frame: %d rows | %d tickers | %s .. %s", len(df),
                df["Symbol"].nunique(), df["DateTime"].min(), df["DateTime"].max())
    return df


def chrono_split(n: int, train: float = 0.70, valid: float = 0.15):
    idx = np.arange(n, dtype=np.int64)
    c1, c2 = int(n * train), int(n * (train + valid))
    return idx[:c1], idx[c1:c2], idx[c2:]


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def regression_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> Dict[str, float]:
    y_true = np.asarray(y_true, dtype=float).ravel()
    y_pred = np.asarray(y_pred, dtype=float).ravel()
    err = y_pred - y_true
    ae = np.abs(err)
    mse = float(np.mean(err ** 2))
    ss_tot = float(np.sum((y_true - y_true.mean()) ** 2))
    mse_const = float(np.mean((y_true.mean() - y_true) ** 2))
    moved = np.abs(y_true) >= MAPE_FLOOR
    return {
        "mae": float(ae.mean()),
        "rmse": float(np.sqrt(mse)),
        "mape_pct": float(100.0 * np.mean(ae[moved] / np.abs(y_true[moved]))) if moved.any() else float("nan"),
        "wmape_pct": float(100.0 * ae.sum() / max(np.abs(y_true).sum(), 1e-12)),
        "r2": float(1.0 - float(np.sum(err ** 2)) / ss_tot) if ss_tot > 0 else float("nan"),
        "rmse_skill_vs_mean_pct": float(100.0 * (1.0 - np.sqrt(mse) / max(np.sqrt(mse_const), 1e-12))),
    }


def direction_accuracy(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    y_true = np.asarray(y_true, dtype=float).ravel()
    sign = np.where(np.asarray(y_pred, dtype=float).ravel() > 0, 1.0, 0.0)
    return float(100.0 * np.mean(sign == (y_true > 0).astype(float)))


def classification_accuracy(y_true: np.ndarray, y_prob: np.ndarray) -> float:
    return float(100.0 * np.mean((np.asarray(y_prob).ravel() >= 0.5).astype(int)
                                 == np.asarray(y_true).ravel().astype(int)))


def row(model: str, group: str, feature_set: str, n_feat: int, y_test, y_pred,
        fit_s: float = 0.0, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "model": model, "group": group, "feature_set": feature_set, "n_features": n_feat,
        "directional_accuracy_pct": round(direction_accuracy(y_test, y_pred), 3),
        "fit_seconds": round(fit_s, 1), "status": "ok",
    }
    out.update({k: round(v, 6) for k, v in regression_metrics(y_test, y_pred).items()})
    if extra:
        out.update(extra)
    return out


def add_skill(rows: List[Dict[str, Any]], majority_pct: float) -> None:
    for r in rows:
        if r.get("directional_accuracy_pct") is not None:
            r["majority_class_pct"] = round(majority_pct, 3)
            r["directional_skill_pp"] = round(r["directional_accuracy_pct"] - majority_pct, 3)
        if r.get("directional_accuracy_cls_pct") is not None:
            r["directional_skill_cls_pp"] = round(r["directional_accuracy_cls_pct"] - majority_pct, 3)
# ---------------------------------------------------------------------------
# Tuned GBDT (random search scored on the VALIDATION split only)
# ---------------------------------------------------------------------------
XGB_SPACE = {
    "n_estimators": [800, 1500, 2500],
    "learning_rate": [0.02, 0.05, 0.10],
    "max_depth": [4, 6, 8, 10],
    "min_child_weight": [1, 5, 20],
    "subsample": [0.7, 0.85, 1.0],
    "colsample_bytree": [0.6, 0.8, 1.0],
    "reg_lambda": [0.5, 2.0, 8.0],
    "reg_alpha": [0.0, 0.5, 2.0],
}
LGB_SPACE = {
    "n_estimators": [1000, 2000, 4000],
    "learning_rate": [0.01, 0.03, 0.07],
    "num_leaves": [31, 63, 127],
    "min_child_samples": [10, 30, 80],
    "subsample": [0.7, 0.85, 1.0],
    "subsample_freq": [1],
    "colsample_bytree": [0.6, 0.8, 1.0],
    "reg_lambda": [0.5, 2.0, 8.0],
}


def _score_valid(y_va: np.ndarray, pred: np.ndarray) -> Tuple[float, float]:
    rmse = float(np.sqrt(np.mean((pred - y_va) ** 2)))
    return (-rmse, direction_accuracy(y_va, pred))     # lower is better


def tune_xgboost(Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, n_trials: int, seed: int):
    import xgboost as xgb

    rng = np.random.default_rng(seed)
    best, best_score, trials = None, (1e18, 0.0), []
    pos = float(np.mean(ytr_c > 0.5))
    sw = np.where(ytr_c > 0.5, 1.0 / max(pos, 1e-6), 1.0)
    for t in range(n_trials):
        params = {k: v[rng.integers(len(v))] for k, v in XGB_SPACE.items()}
        params.update({"early_stopping_rounds": 100, "tree_method": "hist",
                       "random_state": seed, "n_jobs": os.cpu_count()})
        reg = xgb.XGBRegressor(**params)
        reg.fit(Xtr, ytr_r, eval_set=[(Xva, yva_r)], verbose=False)
        score = _score_valid(yva_r, reg.predict(Xva))
        trials.append({"trial": t, "params": {k: params[k] for k in XGB_SPACE},
                       "valid_rmse": -score[0], "valid_da_pct": score[1]})
        logger.info("xgb trial %2d/%d valid_rmse=%.6f valid_da=%.2f%%",
                    t + 1, n_trials, -score[0], score[1])
        if score < best_score:
            best_score, best = score, params
    clf_params = dict(best)
    clf_params.pop("early_stopping_rounds", None)
    clf_params.pop("n_estimators", None)
    reg = xgb.XGBRegressor(**{**best, "early_stopping_rounds": 100})
    reg.fit(Xtr, ytr_r, eval_set=[(Xva, yva_r)], verbose=False)
    clf = xgb.XGBClassifier(**{k: v for k, v in clf_params.items()})
    clf.fit(Xtr, ytr_c, sample_weight=sw, eval_set=[(Xva, yva_c)], verbose=False)
    return reg, clf, best, trials


def tune_lightgbm(Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, n_trials: int, seed: int):
    import lightgbm as lgb

    rng = np.random.default_rng(seed)
    best, best_score, trials = None, (1e18, 0.0), []
    pos = float(np.mean(ytr_c > 0.5))
    sw = np.where(ytr_c > 0.5, 1.0 / max(pos, 1e-6), 1.0)
    es = [lgb.early_stopping(80, verbose=False), lgb.log_evaluation(0)]
    for t in range(n_trials):
        params = {k: v[rng.integers(len(v))] for k, v in LGB_SPACE.items()}
        params.update({"random_state": seed, "n_jobs": os.cpu_count(), "verbose": -1})
        reg = lgb.LGBMRegressor(**params)
        reg.fit(Xtr, ytr_r, eval_set=[(Xva, yva_r)], callbacks=es)
        score = _score_valid(yva_r, reg.predict(Xva))
        trials.append({"trial": t, "params": {k: params[k] for k in LGB_SPACE},
                       "valid_rmse": -score[0], "valid_da_pct": score[1]})
        logger.info("lgb trial %2d/%d valid_rmse=%.6f valid_da=%.2f%%",
                    t + 1, n_trials, -score[0], score[1])
        if score < best_score:
            best_score, best = score, params
    reg = lgb.LGBMRegressor(**best)
    reg.fit(Xtr, ytr_r, eval_set=[(Xva, yva_r)], callbacks=es)
    clf = lgb.LGBMClassifier(**best)
    clf.fit(Xtr, ytr_c, sample_weight=sw, eval_set=[(Xva, yva_c)], callbacks=es)
    return reg, clf, best, trials
# ---------------------------------------------------------------------------
# TabPFN
# ---------------------------------------------------------------------------
def train_tabpfn(Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, Xte, y_te, columns, device: str,
                 n_estimators: int, train_cap: int, seed: int,
                 perm_rows: int) -> Dict[str, Any]:
    """TabPFN regressor + classifier, with permutation importance for the regressor."""
    from tabpfn import TabPFNClassifier, TabPFNRegressor

    rng = np.random.default_rng(seed)
    if train_cap and len(Xtr) > train_cap:      # TabPFN in-context set is bounded
        idx = np.sort(rng.choice(len(Xtr), size=train_cap, replace=False))
        logger.info("TabPFN: subsampled train %d -> %d rows (context cap)", len(Xtr), train_cap)
        Xtr, ytr_r, ytr_c = Xtr[idx], ytr_r[idx], ytr_c[idx]

    t0 = time.time()
    reg = TabPFNRegressor(device=device, n_estimators=n_estimators, random_state=seed)
    reg.fit(Xtr, ytr_r)
    p_reg = reg.predict(Xte)
    fit_s = time.time() - t0

    t1 = time.time()
    clf = TabPFNClassifier(device=device, n_estimators=n_estimators, random_state=seed)
    clf.fit(Xtr, ytr_c)
    p_cls = clf.predict_proba(Xte)[:, 1]
    clf_s = time.time() - t1

    importance: Dict[str, float] = {}
    if perm_rows:
        from sklearn.inspection import permutation_importance

        m = min(perm_rows, len(Xte))
        sub = np.sort(rng.choice(len(Xte), size=m, replace=False))
        r = permutation_importance(reg, Xte[sub], y_te[sub], n_repeats=2,
                                   random_state=seed, n_jobs=1)
        importance = dict(zip(columns, r.importances_mean))
        logger.info("TabPFN permutation importance computed on %d test rows", m)

    return {"pred_reg": p_reg, "pred_cls": p_cls, "importance": importance,
            "fit_seconds": fit_s, "clf_seconds": clf_s, "reg": reg, "clf": clf,
            "train_rows": int(len(Xtr))}
def _cuda() -> bool:
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:
        return False


def gbdt_importance(model, columns) -> Dict[str, float]:
    """Gain importance with real feature names restored for every library."""
    if hasattr(model, "get_booster"):
        out: Dict[str, float] = {}
        for k, v in model.get_booster().get_score(importance_type="gain").items():
            if k.startswith("f") and k[1:].isdigit() and int(k[1:]) < len(columns):
                out[columns[int(k[1:])]] = float(v)
            else:
                out[k] = float(v)
        return out
    if hasattr(model, "booster_"):
        out = {}
        for k, v in zip(model.booster_.feature_name(), model.booster_.feature_importance("gain")):
            tail = k.split("_")[-1] if k.startswith("Column_") else None
            if tail is not None and tail.isdigit() and int(tail) < len(columns):
                out[columns[int(tail)]] = float(v)
            else:
                out[k] = float(v)
        return out
    return {c: float(v) for c, v in zip(columns, model.feature_importances_)}


def record_importance(rows: List[Dict[str, Any]], model: str,
                      importance: Dict[str, float]) -> None:
    total = sum(importance.values()) or 1.0
    for f, g in sorted(importance.items(), key=lambda kv: -kv[1]):
        rows.append({"model": model, "feature": f, "importance": float(g),
                     "share_pct": round(100.0 * g / total, 3), "is_news": f in NEWS})


def train_catboost(Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, Xte, y_te, columns, seed: int):
    from catboost import CatBoostClassifier, CatBoostRegressor

    cat = {"iterations": 3000, "learning_rate": 0.05, "depth": 7, "l2_leaf_reg": 3.0,
           "random_seed": seed, "verbose": False, "allow_writing_files": False}
    t = time.time()
    reg = CatBoostRegressor(**cat)
    reg.fit(Xtr, ytr_r, eval_set=(Xva, yva_r), early_stopping_rounds=100, verbose=False)
    clf = CatBoostClassifier(**cat)
    clf.fit(Xtr, ytr_c, eval_set=(Xva, yva_c), early_stopping_rounds=100, verbose=False)
    return (reg, clf, reg.predict(Xte), clf.predict_proba(Xte)[:, 1],
            gbdt_importance(reg, columns), time.time() - t)


def run_ablation(args, df, tr_i, va_i, te_i, ytr_r, ytr_c, yva_r, yva_c, yte_r, yte_c,
                 best_name: str, device: str, results: List[Dict[str, Any]],
                 imp_rows: List[Dict[str, Any]], ablation: Dict[str, Any],
                 majority: float) -> None:
    """Re-train the winning model with technical+news vs technical-only features."""
    logger.info("Sentiment ablation on best model: %s", best_name)
    ablation["model"] = best_name
    ablation["variants"] = {}
    for fset, cols in (("technical+news", FULL), ("technical_only", TECH_ONLY)):
        Xa = df[cols].to_numpy(dtype=np.float32)
        t = time.time()
        if best_name == "xgboost":
            reg, clf, _, _ = tune_xgboost(Xa[tr_i], ytr_r, ytr_c, Xa[va_i], yva_r, yva_c,
                                          args.trials, args.seed)
            imp = gbdt_importance(reg, cols)
            pred, pcls = reg.predict(Xa[te_i]), clf.predict_proba(Xa[te_i])[:, 1]
        elif best_name == "lightgbm":
            reg, clf, _, _ = tune_lightgbm(Xa[tr_i], ytr_r, ytr_c, Xa[va_i], yva_r, yva_c,
                                           args.trials, args.seed)
            imp = gbdt_importance(reg, cols)
            pred, pcls = reg.predict(Xa[te_i]), clf.predict_proba(Xa[te_i])[:, 1]
        elif best_name == "catboost":
            _, _, pred, pcls, imp, _ = train_catboost(Xa[tr_i], ytr_r, ytr_c, Xa[va_i],
                                                      yva_r, yva_c, Xa[te_i], yte_r, cols,
                                                      args.seed)
        else:
            out = train_tabpfn(Xa[tr_i], ytr_r, ytr_c, Xa[va_i], yva_r, yva_c, Xa[te_i], yte_r,
                               cols, device, args.tabpfn_estimators, args.tabpfn_train_cap,
                               args.seed, 0)
            imp, pred, pcls = out["importance"], out["pred_reg"], out["pred_cls"]
        r = row(best_name, "Ablation", fset, len(cols), yte_r, pred, time.time() - t,
                extra={"directional_accuracy_cls_pct":
                       round(classification_accuracy(yte_c, pcls), 3)})
        add_skill([r], 100.0 - majority)
        results.append(r)
        ablation["variants"][fset] = r
        record_importance(imp_rows, f"{best_name}/ablation", imp)
        logger.info("Ablation %-14s DA=%.2f%% MAE=%.6f", fset,
                    r["directional_accuracy_pct"], r["mae"])
    full = ablation["variants"]["technical+news"]
    tech = ablation["variants"]["technical_only"]
    ablation["delta"] = {
        "directional_accuracy_pp": round(full["directional_accuracy_pct"]
                                         - tech["directional_accuracy_pct"], 3),
        "mae": round(full["mae"] - tech["mae"], 8),
        "rmse": round(full["rmse"] - tech["rmse"], 8)}


def run(args: argparse.Namespace) -> Dict[str, Any]:
    t0 = time.time()
    device = "cuda" if (args.device == "auto" and _cuda()) else ("cpu" if args.device == "auto" else args.device)
    logger.info("Device: %s", device)

    outdir = Path(args.outdir)
    (outdir / "checkpoints").mkdir(parents=True, exist_ok=True)

    df = load_frame(Path(args.data))
    tr_i, va_i, te_i = chrono_split(len(df))
    y_r = df["target_return"].to_numpy(dtype=np.float32)
    y_c = df["target_direction"].to_numpy(dtype=np.float32)
    X = df[FULL].to_numpy(dtype=np.float32)
    ytr_r, ytr_c = y_r[tr_i], y_c[tr_i]
    yva_r, yva_c = y_r[va_i], y_c[va_i]
    yte_r, yte_c = y_r[te_i], y_c[te_i]
    majority = float(np.mean(yte_c > 0.5)) * 100.0
    logger.info("split train/valid/test = %d/%d/%d | test up-share %.2f%%",
                len(tr_i), len(va_i), len(te_i), majority)

    results: List[Dict[str, Any]] = []
    imp_rows: List[Dict[str, Any]] = []

    def record(model: str, group: str, fset: str, n_feat: int, pred, pcls,
               fit_s: float, importance: Dict[str, float], extra=None):
        r = row(model, group, fset, n_feat, yte_r, pred, fit_s,
                extra={"directional_accuracy_cls_pct": round(classification_accuracy(yte_c, pcls), 3),
                       **(extra or {})})
        results.append(r)
        record_importance(imp_rows, model, importance)
        return r

    results.append(row("baseline_no_move", "Baseline", "none", 0, yte_r, np.zeros_like(yte_r),
                       extra={"directional_accuracy_cls_pct": None,
                              "note": "predicts 0% return on every 1H candle"}))
    results.append(row("baseline_momentum", "Baseline", "log_return only", 1, yte_r,
                       df["log_return"].to_numpy(dtype=np.float32)[te_i],
                       extra={"directional_accuracy_cls_pct": None,
                              "note": "predicts next-hour return = current return"}))

    tuned: Dict[str, Any] = {}
    for name in [m.strip() for m in args.models.split(",") if m.strip()]:
        if name == "xgboost":
            t = time.time()
            reg, clf, best, trials = tune_xgboost(X[tr_i], ytr_r, ytr_c, X[va_i], yva_r, yva_c,
                                                  args.trials, args.seed)
            tuned[name] = {"params": best, "trials": trials}
            record(name, "GBDT-tuned", "technical+news", len(FULL), reg.predict(X[te_i]),
                   clf.predict_proba(X[te_i])[:, 1], time.time() - t,
                   gbdt_importance(reg, FULL),
                   extra={"valid_rmse": round(float(np.sqrt(np.mean((reg.predict(X[va_i]) - yva_r) ** 2))), 6),
                          "tuning_trials": len(trials)})
            reg.save_model(str(outdir / "checkpoints" / "xgboost_reg.ubj"))
            clf.save_model(str(outdir / "checkpoints" / "xgboost_dir.ubj"))
        elif name == "lightgbm":
            t = time.time()
            reg, clf, best, trials = tune_lightgbm(X[tr_i], ytr_r, ytr_c, X[va_i], yva_r, yva_c,
                                                   args.trials, args.seed)
            tuned[name] = {"params": best, "trials": trials}
            record(name, "GBDT-tuned", "technical+news", len(FULL), reg.predict(X[te_i]),
                   clf.predict_proba(X[te_i])[:, 1], time.time() - t,
                   gbdt_importance(reg, FULL),
                   extra={"valid_rmse": round(float(np.sqrt(np.mean((reg.predict(X[va_i]) - yva_r) ** 2))), 6),
                          "tuning_trials": len(trials)})
            reg.booster_.save_model(str(outdir / "checkpoints" / "lightgbm_reg.txt"))
            clf.booster_.save_model(str(outdir / "checkpoints" / "lightgbm_dir.txt"))
        elif name == "catboost":
            _, _, pred, pcls, imp, fit_s = train_catboost(X[tr_i], ytr_r, ytr_c, X[va_i],
                                                           yva_r, yva_c, X[te_i], yte_r, FULL, args.seed)
            record(name, "GBDT-tuned", "technical+news", len(FULL), pred, pcls, fit_s, imp)
        elif name == "tabpfn":
            t = time.time()
            out = train_tabpfn(X[tr_i], ytr_r, ytr_c, X[va_i], yva_r, yva_c, X[te_i], yte_r,
                               FULL, device, args.tabpfn_estimators, args.tabpfn_train_cap,
                               args.seed, args.perm_rows)
            record(name, "TabPFN", "technical+news", len(FULL), out["pred_reg"], out["pred_cls"],
                   time.time() - t, out["importance"],
                   extra={"tabpfn_train_rows": out["train_rows"],
                          "tabpfn_estimators": args.tabpfn_estimators})
            logger.info("TabPFN finished in %.1fs (fit on %d rows)", time.time() - t, out["train_rows"])

    add_skill(results, 100.0 - majority)

    # ---- optional: fold in a sibling run (e.g. TabPFN trained in its own venv) ----
    if args.merge_from:
        other = Path(args.merge_from)
        if (other / "phase5_comparison.csv").exists():
            odf = pd.read_csv(other / "phase5_comparison.csv")
            odf = odf[~odf["model"].isin(["baseline_no_move", "baseline_momentum"])]
            merged = odf.to_dict("records")
            add_skill(merged, 100.0 - majority)
            results.extend(merged)
            logger.info("Merged %d result rows from %s", len(merged), other)
        if (other / "phase5_feature_importance.csv").exists():
            imp_rows.extend(pd.read_csv(other / "phase5_feature_importance.csv").to_dict("records"))
            logger.info("Merged feature importance from %s", other)
# ---- sentiment ablation on the best model ----
    candidates = [r for r in results if r["group"] in ("GBDT-tuned", "TabPFN")]
    best_name = max(candidates, key=lambda r: r["directional_accuracy_pct"])["model"] if candidates else None
    ablation: Dict[str, Any] = {"status": "skipped"}
    if args.no_ablation:
        logger.info("Ablation skipped by flag")
    elif not best_name:
        logger.warning("No model trained - ablation skipped")
    else:
        run_ablation(args, df, tr_i, va_i, te_i, ytr_r, ytr_c, yva_r, yva_c, yte_r, yte_c,
                     best_name, device, results, imp_rows, ablation, majority)

    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "runtime_seconds": round(time.time() - t0, 1),
        "bar": "1h", "data": {
            "path": str(args.data), "rows": int(len(df)),
            "split": {"train": int(len(tr_i)), "valid": int(len(va_i)), "test": int(len(te_i))},
            "tickers": int(df["Symbol"].nunique()),
            "train_span": [str(df["DateTime"].iloc[tr_i[0]]), str(df["DateTime"].iloc[tr_i[-1]])],
            "test_span": [str(df["DateTime"].iloc[te_i[0]]), str(df["DateTime"].iloc[te_i[-1]])],
            "flat_threshold": float(args.flat_threshold)},
        "test_majority_class_pct": round(100.0 - majority, 3),
        "features": FULL, "results": results, "ablation": ablation,
        "tuned_params": {k: v["params"] for k, v in tuned.items()},
        "best_model": best_name,
    }
    (outdir / "phase5_metrics.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    pd.DataFrame(results).to_csv(outdir / "phase5_comparison.csv", index=False)
    pd.DataFrame(imp_rows).to_csv(outdir / "phase5_feature_importance.csv", index=False)
    print_report(payload, outdir)
    return payload
def print_report(p: Dict[str, Any], outdir: Path) -> None:
    d = p["data"]
    print("\n" + "=" * 122)
    print("  PHASE 5 - 1-HOUR BENCHMARK: TabPFN vs tuned XGBoost / LightGBM / CatBoost")
    print("=" * 122)
    print(f"  Dataset      : {d['rows']:,} 1H bars | split {d['split']} | {d['tickers']} tickers")
    print(f"  Train span   : {d['train_span'][0]} .. {d['train_span'][1]}")
    print(f"  Test  span   : {d['test_span'][0]} .. {d['test_span'][1]}")
    print(f"  Flat filter  : |next-hour return| >= {d['flat_threshold']}")
    print(f"  Majority class (always predict the majority direction): "
          f"{p['test_majority_class_pct']:.2f}%")
    print("-" * 122)
    df = pd.DataFrame(p["results"])
    keep = ["model", "group", "feature_set", "n_features", "directional_accuracy_pct",
            "directional_skill_pp", "directional_accuracy_cls_pct",
            "directional_skill_cls_pp", "mae", "rmse", "mape_pct", "wmape_pct", "r2",
            "valid_rmse", "fit_seconds"]
    keep = [c for c in keep if c in df.columns]
    print(df[keep].sort_values("directional_accuracy_pct", ascending=False).to_string(index=False))
    abl = p.get("ablation", {})
    if abl.get("variants"):
        print("-" * 122)
        print(f"  SENTIMENT ABLATION on best model ({abl['model']})")
        adf = pd.DataFrame(list(abl["variants"].values()))
        print(adf[["feature_set", "n_features", "directional_accuracy_pct", "mae", "rmse",
                   "mape_pct"]].to_string(index=False))
        dl = abl["delta"]
        print(f"  DELTA (news - technical only): DA {dl['directional_accuracy_pp']:+.2f} pp | "
              f"MAE {dl['mae']:+.6f} | RMSE {dl['rmse']:+.6f}")
    print("-" * 122)
    print("  FEATURE IMPORTANCE (top 12 per model; [NEWS] = sentiment features)")
    fi = Path(outdir) / "phase5_feature_importance.csv"
    if fi.exists():
        fdf = pd.read_csv(fi)
        for m in fdf["model"].unique():
            top = fdf[fdf["model"] == m].sort_values("share_pct", ascending=False).head(12)
            if not len(top):
                continue
            top = top.copy()
            top["feature"] = top.apply(
                lambda r: f"[NEWS] {r['feature']}" if r["is_news"] else r["feature"], axis=1)
            news_share = fdf[(fdf["model"] == m) & fdf["is_news"]]["share_pct"].sum()
            print(f"\n  {m}  (sentiment share of total importance: {news_share:.1f}%)")
            print(top[["feature", "share_pct"]].to_string(index=False))
    print("-" * 122)
    print(f"  TOP MODEL: {p['best_model']} (highest 1H directional accuracy)")
    print(f"  Artifacts: {OUTDIR}/phase5_metrics.json, phase5_comparison.csv, "
          f"phase5_feature_importance.csv, checkpoints/")
    print("=" * 122 + "\n")


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Phase 5: 1H benchmark (TabPFN vs tuned GBDTs).")
    ap.add_argument("--data", default=str(DATA))
    ap.add_argument("--outdir", default=str(OUTDIR))
    ap.add_argument("--models", default="xgboost,lightgbm,catboost,tabpfn")
    ap.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    ap.add_argument("--trials", type=int, default=8, help="random-search trials per GBDT")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--tabpfn-estimators", type=int, default=4)
    ap.add_argument("--tabpfn-train-cap", type=int, default=10000)
    ap.add_argument("--perm-rows", type=int, default=400,
                    help="test rows used for TabPFN permutation importance (0 = skip)")
    ap.add_argument("--flat-threshold", type=float, default=0.0005,
                    help="documentation only: the data file is already filtered")
    ap.add_argument("--no-ablation", action="store_true",
                    help="skip the sentiment ablation (e.g. when merging a sibling run)")
    ap.add_argument("--merge-from", default=None,
                    help="another run dir whose results/importance are folded into this one")
    return ap


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    run(build_arg_parser().parse_args(argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
