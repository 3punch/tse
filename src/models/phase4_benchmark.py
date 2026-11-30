"""
phase4_benchmark.py
-------------------
Phase 4: model training, evaluation and benchmarking for 5-minute TSE candle
prediction on the Phase-3 merged stock + news dataset.

Dataset
    merged_stock_news_5m.parquet (173,738 rows) -> Prompt-1 technical
    indicators + news sentiment block; targets = next 5-minute return/direction.
    The feature frame and the STRICT chronological split come from
    train_hf_tabular.build_feature_frame / chronological_split, so the row
    counts match the Phase-3 pre-check exactly.

Models
    Tabular GBDT  : XGBoost, LightGBM, CatBoost (regression + direction head)
    Deep / TS     : LSTM, TCN, PatchTST-style transformer (torch, CUDA autocast)

Metrics (identical chronological TEST split for every model)
    Regression : MAE, RMSE, MAPE (guarded), WMAPE, R2, skill vs constant mean
    Direction  : directional accuracy of the regression sign + of a trained
                 direction head

Ablation
    The best model is re-trained with (a) technical+news and (b) technical-only
    features to quantify the value of the sentiment pipeline.

Outputs (under --outdir): metrics.json, comparison.csv,
    feature_importance.csv and per-model checkpoints in checkpoints/.
"""

import argparse
import json
import logging
import os
import platform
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

import train_hf_tabular as th  # noqa: E402

logger = logging.getLogger("phase4")

TECH = list(th.TECH_COLS)                 # 14 technical indicators
NEWS = list(th.NEWS_COLS)                 # 10 news sentiment features
FULL = list(th.COMBINED_COLS)             # 24 (technical + news)
STOCK_ONLY = list(th.STOCK_ONLY_COLS)     # 14 (technical only)

MAPE_FLOOR = 1e-4  # 5-min returns hover near zero; unguarded MAPE explodes


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, default=str, ensure_ascii=False)


def resolve_device(pref: str = "auto") -> str:
    import torch
    return ("cuda" if torch.cuda.is_available() else "cpu") if pref == "auto" else pref


def package_versions() -> Dict[str, str]:
    out: Dict[str, str] = {"python": platform.python_version()}
    for mod in ("numpy", "pandas", "torch", "sklearn", "xgboost", "lightgbm", "catboost"):
        try:
            out[mod] = __import__(mod).__version__
        except Exception:
            out[mod] = "not-installed"
    try:
        import torch
        if torch.cuda.is_available():
            out["gpu"] = torch.cuda.get_device_name(0)
    except Exception:
        pass
    return out


# ---------------------------------------------------------------------------
# Dataset
# ---------------------------------------------------------------------------
def load_dataset(merged: str, limit: Optional[int] = None
                 ) -> Tuple[pd.DataFrame, Dict[str, np.ndarray]]:
    t0 = time.time()
    feat = th.build_feature_frame(merged)
    tr, va, te = th.chronological_split(len(feat))
    if limit is not None and limit < len(feat):  # smoke-test path only
        k_tr, k_ev = int(limit * 0.7), int(limit * 0.15)
        tr, va, te = tr[:k_tr], va[:k_ev], te[:k_ev]
    logger.info("Feature frame %d rows (%.1fs); split train/valid/test = %d/%d/%d",
                len(feat), time.time() - t0, len(tr), len(va), len(te))
    return feat, {"train": tr, "valid": va, "test": te}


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
    # MAPE is only meaningful on candles that actually moved; a flat candle makes
    # the percentage error explode, so it is reported over |return| >= MAPE_FLOOR
    # together with the share of test rows that qualified.
    moved = np.abs(y_true) >= MAPE_FLOOR
    if moved.any():
        mape = float(100.0 * np.mean(ae[moved] / np.abs(y_true[moved])))
    else:  # pragma: no cover - degenerate split
        mape = float("nan")
    return {
        "mae": float(ae.mean()),
        "rmse": float(np.sqrt(mse)),
        "mape_pct": mape,
        "mape_coverage_pct": float(100.0 * moved.mean()),
        "wmape_pct": float(100.0 * ae.sum() / max(np.abs(y_true).sum(), 1e-12)),
        "r2": float(1.0 - float(np.sum(err ** 2)) / ss_tot) if ss_tot > 0 else float("nan"),
        "rmse_skill_vs_mean_pct": float(100.0 * (1.0 - np.sqrt(mse) / max(np.sqrt(mse_const), 1e-12))),
    }


def direction_accuracy(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    """Hit rate of the predicted sign against the true next-candle direction."""
    y_true = np.asarray(y_true, dtype=float).ravel()
    sign = np.where(np.asarray(y_pred, dtype=float).ravel() > 0, 1.0, 0.0)
    return float(100.0 * np.mean(sign == (y_true > 0).astype(float)))


def classification_accuracy(y_true: np.ndarray, y_prob: np.ndarray) -> float:
    return float(100.0 * np.mean((np.asarray(y_prob).ravel() >= 0.5).astype(int)
                                 == np.asarray(y_true).ravel().astype(int)))


def summarize(model: str, group: str, feature_set: str, n_features: int,
              y_test: np.ndarray, y_pred: np.ndarray,
              extra: Optional[Dict[str, Any]] = None,
              fit_seconds: float = 0.0) -> Dict[str, Any]:
    row: Dict[str, Any] = {
        "model": model, "group": group, "feature_set": feature_set,
        "n_features": n_features, "fit_seconds": round(fit_seconds, 1),
        "directional_accuracy_pct": round(direction_accuracy(y_test, y_pred), 3),
    }
    row.update({k: round(v, 6) for k, v in regression_metrics(y_test, y_pred).items()})
    if extra:
        row.update(extra)
    return row


# ---------------------------------------------------------------------------
# Gradient boosting models (regression head + direction head)
# ---------------------------------------------------------------------------
def _direction_prevalence(y: np.ndarray) -> Tuple[float, float]:
    pos = float(np.mean(y > 0.5))
    return pos, 1.0 / max(pos, 1e-6)


def _sample_weights(y: np.ndarray, pos_weight: float) -> np.ndarray:
    return np.where(y > 0.5, pos_weight, 1.0).astype(float)


def train_xgboost(Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, Xte,
                  params: Dict[str, Any], seed: int,
                  columns: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    import xgboost as xgb

    pos_rate, pos_weight = _direction_prevalence(ytr_c)
    t0 = time.time()
    reg = xgb.XGBRegressor(random_state=seed, tree_method="hist", n_jobs=os.cpu_count(),
                          **params)
    reg.fit(Xtr, ytr_r, eval_set=[(Xva, yva_r)], verbose=False)
    clf = xgb.XGBClassifier(random_state=seed, tree_method="hist", n_jobs=os.cpu_count(),
                            **params)
    clf.fit(Xtr, ytr_c, sample_weight=_sample_weights(ytr_c, pos_weight),
            eval_set=[(Xva, yva_c)], verbose=False)
    fit_s = time.time() - t0
    va_rmse = float(np.sqrt(np.mean((reg.predict(Xva) - yva_r) ** 2)))
    raw = reg.get_booster().get_score(importance_type="gain")
    # XGBoost names anonymous numpy columns f0..fN -> restore the real feature names
    names = list(columns) if columns is not None else [f"f{i}" for i in range(Xtr.shape[1])]
    imp = {names[int(k[1:])]: float(v) for k, v in raw.items()
           if k.startswith("f") and k[1:].isdigit() and int(k[1:]) < len(names)}
    imp.update({k: float(v) for k, v in raw.items() if not k.startswith("f")})
    return {"pred_reg": reg.predict(Xte), "pred_cls": clf.predict_proba(Xte)[:, 1],
            "pos_rate_train": pos_rate, "va_rmse": va_rmse, "importance": imp,
            "fit_seconds": fit_s, "objects": {"reg": reg, "clf": clf}}


def train_lightgbm(Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, Xte,
                   params: Dict[str, Any], seed: int,
                   columns: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    import lightgbm as lgb

    pos_rate, pos_weight = _direction_prevalence(ytr_c)
    es = [lgb.early_stopping(80, verbose=False), lgb.log_evaluation(0)]
    t0 = time.time()
    reg = lgb.LGBMRegressor(random_state=seed, n_jobs=os.cpu_count(), verbose=-1, **params)
    reg.fit(Xtr, ytr_r, eval_set=[(Xva, yva_r)], callbacks=es)
    clf = lgb.LGBMClassifier(random_state=seed, n_jobs=os.cpu_count(), verbose=-1, **params)
    clf.fit(Xtr, ytr_c, sample_weight=_sample_weights(ytr_c, pos_weight),
            eval_set=[(Xva, yva_c)], callbacks=es)
    fit_s = time.time() - t0
    va_rmse = float(np.sqrt(np.mean((reg.predict(Xva) - yva_r) ** 2)))
    feat_names = (list(columns) if columns is not None
                else list(reg.booster_.feature_name()))
    imp: Dict[str, float] = {}
    for k, v in zip(reg.booster_.feature_name(), reg.booster_.feature_importance("gain")):
        tail = k.split("_")[-1] if k.startswith("Column_") else None
        if tail is not None and tail.isdigit() and int(tail) < len(feat_names):
            imp[feat_names[int(tail)]] = float(v)
        else:
            imp[k] = float(v)
    return {"pred_reg": reg.predict(Xte), "pred_cls": clf.predict_proba(Xte)[:, 1],
            "pos_rate_train": pos_rate, "va_rmse": va_rmse, "importance": imp,
            "fit_seconds": fit_s, "objects": {"reg": reg, "clf": clf}}


def train_catboost(Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, Xte, columns: Sequence[str],
                   params: Dict[str, Any], seed: int) -> Dict[str, Any]:
    from catboost import CatBoostClassifier, CatBoostRegressor

    pos_rate, pos_weight = _direction_prevalence(ytr_c)
    t0 = time.time()
    reg = CatBoostRegressor(random_seed=seed, verbose=False, allow_writing_files=False,
                            **params)
    reg.fit(Xtr, ytr_r, eval_set=(Xva, yva_r), early_stopping_rounds=100, verbose=False)
    clf = CatBoostClassifier(random_seed=seed, verbose=False, allow_writing_files=False,
                             **params)
    clf.fit(Xtr, ytr_c, sample_weight=_sample_weights(ytr_c, pos_weight),
            eval_set=(Xva, yva_c), early_stopping_rounds=100, verbose=False)
    fit_s = time.time() - t0
    va_rmse = float(np.sqrt(np.mean((reg.predict(Xva) - yva_r) ** 2)))
    imp = dict(zip(columns, reg.get_feature_importance()))
    return {"pred_reg": reg.predict(Xte), "pred_cls": clf.predict_proba(Xte)[:, 1],
            "pos_rate_train": pos_rate, "va_rmse": va_rmse, "importance": imp,
            "fit_seconds": fit_s, "objects": {"reg": reg, "clf": clf}}


# ---------------------------------------------------------------------------
# Deep / time-series model architectures
# ---------------------------------------------------------------------------
def build_torch():
    import torch
    import torch.nn as nn

    class MultiTaskHead(nn.Module):
        """Shared trunk -> direction head + standardized-return head."""

        def __init__(self, trunk, n_out, hidden=64):
            super().__init__()
            self.trunk = trunk
            self.clf = nn.Sequential(nn.Linear(n_out, hidden), nn.GELU(), nn.Linear(hidden, 1))
            self.reg = nn.Sequential(nn.Linear(n_out, hidden), nn.GELU(), nn.Linear(hidden, 1))

        def forward(self, x):
            h = self.trunk(x)
            return self.clf(h).squeeze(-1), self.reg(h).squeeze(-1)

    class LSTMBranch(nn.Module):
        def __init__(self, n_feat, hidden, layers, dropout):
            super().__init__()
            self.lstm = nn.LSTM(n_feat, hidden, num_layers=layers, batch_first=True,
                                dropout=dropout if layers > 1 else 0.0)
            self.drop = nn.Dropout(dropout)

        def forward(self, x):                        # (B, T, F)
            out, _ = self.lstm(x)
            return self.drop(out[:, -1, :])

    class TCNBranch(nn.Module):
        """Dilated convolutions over the time axis."""

        def __init__(self, n_feat, hidden, levels, kernel, dropout):
            super().__init__()
            layers, in_ch = [], n_feat
            for i in range(levels):
                d = 2 ** i
                layers += [nn.Conv1d(in_ch, hidden, kernel,
                                     padding=d * (kernel - 1) // 2, dilation=d),
                           nn.GELU(), nn.Dropout(dropout)]
                in_ch = hidden
            self.net = nn.Sequential(*layers)
            self.out_dim = hidden

        def forward(self, x):                        # (B, T, F)
            return self.net(x.transpose(1, 2))[:, :, -1]

    class PatchTransformerBranch(nn.Module):
        """PatchTST-style: patch the time axis, encode with a small transformer."""

        def __init__(self, n_feat, d_model, n_head, n_layer, patch, stride, dropout):
            super().__init__()
            self.patch, self.stride = patch, stride
            self.embed = nn.Linear(patch * n_feat, d_model)
            self.pos = nn.Parameter(torch.zeros(1, 256, d_model))
            layer = nn.TransformerEncoderLayer(d_model, n_head, dim_feedforward=4 * d_model,
                                               dropout=dropout, batch_first=True,
                                               activation="gelu")
            self.enc = nn.TransformerEncoder(layer, n_layer)
            self.drop = nn.Dropout(dropout)
            self.out_dim = d_model * 2               # mean-pool + last patch

        def forward(self, x):
            b, t, f = x.shape
            p, s = self.patch, self.stride
            if t < p:
                x = torch.cat([x, x[:, -1:, :].expand(-1, p - t, -1)], dim=1)
                t = p
            patches = x.unfold(dimension=1, size=p, step=s)      # (B, n_patch, F, p)
            patches = patches.permute(0, 1, 3, 2).reshape(b, -1, p * f)
            h = self.embed(patches)
            h = h + self.pos[:, : h.size(1)]
            h = self.enc(self.drop(h))
            return torch.cat([h.mean(dim=1), h[:, -1, :]], dim=-1)

    return torch, nn, MultiTaskHead, LSTMBranch, TCNBranch, PatchTransformerBranch


def _window_index(feat: pd.DataFrame, seq_len: int) -> np.ndarray:
    """Row positions that have a full causal look-back window inside their symbol."""
    mask = np.zeros(len(feat), dtype=bool)
    for _, idx in feat.groupby("Symbol", sort=False).indices.items():
        idx = np.sort(np.asarray(idx))
        if len(idx) > seq_len:
            mask[idx[seq_len:]] = True
    return np.where(mask)[0]


def _window_matrix(feat: pd.DataFrame, pos: np.ndarray, cols: Sequence[str],
                   seq_len: int, mean: np.ndarray, std: np.ndarray) -> np.ndarray:
    """(N, seq_len, n_feat) causal windows, ordered exactly like `pos`.

    feat is chronologically sorted (build_feature_frame) but rows of different
    symbols interleave, so windows are gathered per symbol by rank and then
    re-expanded back into chronological order.
    """
    z = (feat[list(cols)].to_numpy(dtype=np.float32) - mean) / std
    sym = feat["Symbol"].to_numpy()
    order = np.lexsort((np.arange(len(feat)), sym))     # group by symbol, keep time order
    rank = np.empty(len(feat), dtype=np.int64)
    rank[order] = np.arange(len(feat))
    if len(pos) == 0:
        return np.zeros((0, seq_len, z.shape[1]), dtype=np.float32)
    seq = np.arange(seq_len)
    idx = rank[pos][:, None] - seq[None, ::-1]          # oldest .. newest per window
    return z[idx]
def train_deep(kind: str, feat: pd.DataFrame, cols: Sequence[str],
               splits: Dict[str, np.ndarray], device: str, epochs: int, seq_len: int,
               batch_size: int, seed: int, lr: float, hidden: int, dropout: float,
               amp: bool, reg_weight: float = 1.0, patience: int = 6) -> Dict[str, Any]:
    """Train one deep model; window targets follow the same chronological split."""
    torch, nn, MultiTaskHead, LSTMBranch, TCNBranch, PatchTransformerBranch = build_torch()
    torch.manual_seed(seed)
    np.random.seed(seed)

    tr_i, va_i, te_i = splits["train"], splits["valid"], splits["test"]
    X_all = feat[list(cols)].to_numpy(dtype=np.float32)
    mean, std = X_all[tr_i].mean(axis=0), X_all[tr_i].std(axis=0)
    std[std < 1e-8] = 1.0

    pos = _window_index(feat, seq_len)
    tr_end, va_end = int(tr_i[-1]), int(va_i[-1]) if len(va_i) else len(feat) - 1
    wtr = pos[pos <= tr_end]
    wva = pos[(pos > tr_end) & (pos <= va_end)]
    wte = pos[pos > va_end]
    logger.info("%s | window rows train/valid/test = %d/%d/%d", kind, len(wtr), len(wva), len(wte))

    W = _window_matrix(feat, pos, cols, seq_len, mean, std)
    slot = {int(p): i for i, p in enumerate(pos)}
    y_dir = feat["target_direction"].to_numpy(dtype=np.float32)
    y_ret = feat["target_return"].to_numpy(dtype=np.float32)
    i_tr = np.array([slot[int(p)] for p in wtr], dtype=np.int64)
    i_va = np.array([slot[int(p)] for p in wva], dtype=np.int64)
    i_te = np.array([slot[int(p)] for p in wte], dtype=np.int64)
    yte_dir, yte_ret = y_dir[wte], y_ret[wte]

    r_mean = float(y_ret[wtr].mean())
    r_std = float(y_ret[wtr].std(ddof=0)) or 1.0
    n_feat = len(cols)

    if kind == "lstm":
        trunk, out_dim = LSTMBranch(n_feat, hidden, 2, dropout), hidden
    elif kind == "tcn":
        trunk = TCNBranch(n_feat, hidden, 4, 3, dropout)
        out_dim = trunk.out_dim
    elif kind == "patchtst":
        trunk = PatchTransformerBranch(n_feat, hidden, 4, 2, 8, 4, dropout)
        out_dim = trunk.out_dim
    else:
        raise ValueError(f"unknown deep model {kind}")

    dev = torch.device(device)
    use_amp = bool(amp and device == "cuda")
    model = MultiTaskHead(trunk, out_dim).to(dev)
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.OneCycleLR(
        opt, max_lr=lr, total_steps=max(1, epochs * max(1, len(i_tr) // batch_size)),
        pct_start=0.3)
    loss_reg, loss_clf = nn.MSELoss(), nn.BCEWithLogitsLoss()
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    Xtr = torch.from_numpy(W[i_tr])
    dtr = torch.from_numpy(y_dir[wtr])
    rtr = torch.from_numpy(((y_ret[wtr] - r_mean) / r_std).astype(np.float32))
    vdir, vret = y_dir[wva], y_ret[wva]

    best: Dict[str, Any] = {"va_rmse": float("inf"), "epoch": -1}
    best_state = None
    history: List[Dict[str, float]] = []
    t0 = time.time()

    for epoch in range(epochs):
        model.train()
        perm = torch.randperm(len(Xtr))
        tot = 0.0
        for s in range(0, len(Xtr), batch_size):
            idx = perm[s: s + batch_size]
            xb, db, rb = Xtr[idx].to(dev), dtr[idx].to(dev), rtr[idx].to(dev)
            opt.zero_grad(set_to_none=True)
            with torch.amp.autocast("cuda", dtype=torch.float16, enabled=use_amp):
                logits, pred = model(xb)
                loss = loss_clf(logits, db) + reg_weight * loss_reg(pred, rb)
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            if sched.last_epoch < sched.total_steps - 1:
                sched.step()
            tot += float(loss.detach()) * len(idx)

        model.eval()
        with torch.no_grad():
            vl, vr = [], []
            for s in range(0, len(i_va), 8192):
                xb = torch.from_numpy(W[i_va[s: s + 8192]]).to(dev)
                with torch.amp.autocast("cuda", dtype=torch.float16, enabled=use_amp):
                    lg, pr = model(xb)
                vl.append(lg.float().cpu().numpy())
                vr.append(pr.float().cpu().numpy())
            va_pred = (np.concatenate(vr) * r_std + r_mean) if vr else np.zeros(0, np.float32)
            va_rmse = float(np.sqrt(np.mean((va_pred - vret) ** 2))) if len(vret) else float("inf")
            va_da = direction_accuracy(vdir, va_pred) if len(vret) else 0.0
        history.append({"epoch": epoch + 1, "train_loss": round(tot / max(len(Xtr), 1), 6),
                        "valid_rmse": round(va_rmse, 6), "valid_da_pct": round(va_da, 2)})
        logger.info("%s epoch %d/%d loss=%.5f valid_rmse=%.6f valid_da=%.2f%%",
                    kind, epoch + 1, epochs, tot / max(len(Xtr), 1), va_rmse, va_da)
        if va_rmse < best["va_rmse"]:
            best = {"va_rmse": va_rmse, "epoch": epoch}
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        if epoch - best["epoch"] >= patience:
            logger.info("%s early stop at epoch %d (best epoch %d, valid_rmse %.6f)",
                        kind, epoch + 1, best["epoch"] + 1, best["va_rmse"])
            break

    if best_state is not None:
        model.load_state_dict(best_state)
    model.eval()
    pl, pr_all = [], []
    with torch.no_grad():
        for s in range(0, len(i_te), 8192):
            xb = torch.from_numpy(W[i_te[s: s + 8192]]).to(dev)
            with torch.amp.autocast("cuda", dtype=torch.float16, enabled=use_amp):
                lg, pr = model(xb)
            pl.append(torch.sigmoid(lg.float()).cpu().numpy())
            pr_all.append(pr.float().cpu().numpy())
    p_cls = np.concatenate(pl) if pl else np.zeros(0, dtype=np.float32)
    p_reg = (np.concatenate(pr_all) * r_std + r_mean) if pr_all else np.zeros(0, np.float32)

    return {"pred_reg": p_reg, "pred_cls": p_cls, "y_true_reg": yte_ret,
            "y_true_dir": yte_dir, "fit_seconds": time.time() - t0, "history": history,
            "best_epoch": best["epoch"], "valid_rmse": best["va_rmse"],
            "n_test": int(len(yte_ret)),
            "state_dict": {k: v for k, v in model.state_dict().items()},
            "arch": {"kind": kind, "hidden": hidden, "dropout": dropout, "seq_len": seq_len,
                     "n_features": n_feat, "columns": list(cols),
                     "feature_mean": mean.tolist(), "feature_std": std.tolist(),
                     "target_mean": r_mean, "target_std": r_std}}


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------
GBDT_DEFAULTS = {
    "xgboost": {
        "n_estimators": 1500, "learning_rate": 0.05, "max_depth": 8, "min_child_weight": 5,
        "subsample": 0.8, "colsample_bytree": 0.8, "reg_lambda": 1.0,
        "early_stopping_rounds": 100,
    },
    "lightgbm": {
        "n_estimators": 3000, "learning_rate": 0.03, "num_leaves": 63, "max_depth": -1,
        "min_child_samples": 40, "subsample": 0.8, "subsample_freq": 1,
        "colsample_bytree": 0.8, "reg_lambda": 1.0,
    },
    "catboost": {
        "iterations": 4000, "learning_rate": 0.05, "depth": 8, "l2_leaf_reg": 3.0,
        "random_strength": 1.0, "bootstrap_type": "Bayesian", "bagging_temperature": 1.0,
    },
}

GBDT_FN = {"xgboost": train_xgboost, "lightgbm": train_lightgbm, "catboost": train_catboost}
def run(args: argparse.Namespace) -> Dict[str, Any]:
    t_start = time.time()
    device = resolve_device(args.device)
    versions = package_versions()
    logger.info("Device=%s | torch=%s | gpu=%s", device, versions.get("torch"),
                versions.get("gpu", "cpu-only"))

    outdir = Path(args.outdir)
    ckpt_dir = outdir / "checkpoints"
    ckpt_dir.mkdir(parents=True, exist_ok=True)

    feat, splits = load_dataset(args.merged, limit=args.limit)
    tr_i, va_i, te_i = splits["train"], splits["valid"], splits["test"]

    y_all_r = feat["target_return"].to_numpy(dtype=np.float32)
    y_all_d = feat["target_direction"].to_numpy(dtype=np.float32)
    yte_r, yte_d = y_all_r[te_i], y_all_d[te_i]
    pos_rate_test = float(np.mean(yte_d > 0.5)) * 100.0
    logger.info("Test rows %d | direction positive rate %.2f%%", len(te_i), pos_rate_test)

    wanted = [m.strip() for m in args.models.split(",") if m.strip()]
    results: List[Dict[str, Any]] = []
    importances: List[Dict[str, Any]] = []
    checkpoints: Dict[str, str] = {}

    # reference points: every model must beat "predict no move" and naive momentum
    momentum = feat["log_return"].to_numpy(dtype=np.float32)[te_i]
    results.append(summarize("baseline_no_move", "Baseline", "none", 0, yte_r,
                             np.zeros_like(yte_r),
                             extra={"status": "ok", "valid_rmse": None,
                                    "note": "predicts 0% return on every candle"}))
    results.append(summarize("baseline_momentum", "Baseline", "log_return only", 1, yte_r,
                             momentum,
                             extra={"status": "ok", "valid_rmse": None,
                                    "note": "predicts next return = current log return"}))

    def matrices(cols: Sequence[str]):
        X = feat[list(cols)].to_numpy(dtype=np.float32)
        return (X[tr_i], y_all_r[tr_i], y_all_d[tr_i],
                X[va_i], y_all_r[va_i], y_all_d[va_i], X[te_i])

    # ---- GBDTs on the full (technical + news) feature set ----
    for name in ("xgboost", "lightgbm", "catboost"):
        if name not in wanted:
            continue
        logger.info("=== %s | features=%d (technical+news) ===", name, len(FULL))
        Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, Xte = matrices(FULL)
        try:
            if name == "catboost":
                out = train_catboost(Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, Xte, FULL,
                                     GBDT_DEFAULTS[name], args.seed)
            else:
                out = GBDT_FN[name](Xtr, ytr_r, ytr_c, Xva, yva_r, yva_c, Xte,
                                    GBDT_DEFAULTS[name], args.seed, columns=FULL)
        except Exception as exc:
            logger.exception("%s failed", name)
            results.append({"model": name, "group": "GBDT", "status": "failed",
                            "error": f"{type(exc).__name__}: {exc}"})
            continue
        results.append(summarize(
            name, "GBDT", "technical+news", len(FULL), yte_r, out["pred_reg"],
            extra={"directional_accuracy_cls_pct":
                   round(classification_accuracy(yte_d, out["pred_cls"]), 3),
                   "status": "ok", "valid_rmse": round(out["va_rmse"], 6),
                   "train_positive_rate_pct": round(out["pos_rate_train"] * 100, 2)},
            fit_seconds=out["fit_seconds"]))
        total_gain = sum(out["importance"].values()) or 1.0
        for fname, gain in sorted(out["importance"].items(), key=lambda kv: -kv[1]):
            importances.append({"model": name, "feature": fname, "gain": float(gain),
                                "share_pct": round(100.0 * gain / total_gain, 3),
                                "is_news": fname in NEWS})
        _save_gbdt(name, out["objects"], ckpt_dir)
        checkpoints[name] = str(ckpt_dir)
# ---- deep / time-series models on the full feature set ----
    for kind in ("lstm", "tcn", "patchtst"):
        if kind not in wanted:
            continue
        logger.info("=== %s | features=%d (technical+news) | seq_len=%d ===",
                    kind, len(FULL), args.seq_len)
        try:
            d = train_deep(kind, feat, FULL, splits, device, args.epochs, args.seq_len,
                           args.batch_size, args.seed, args.lr, args.hidden, args.dropout,
                           not args.no_amp, args.reg_weight, args.patience)
        except Exception as exc:
            logger.exception("%s failed", kind)
            results.append({"model": kind, "group": "Deep", "status": "failed",
                            "error": f"{type(exc).__name__}: {exc}"})
            continue
        results.append(summarize(
            kind, "Deep", "technical+news", len(FULL), d["y_true_reg"], d["pred_reg"],
            extra={"directional_accuracy_cls_pct":
                   round(classification_accuracy(d["y_true_dir"], d["pred_cls"]), 3),
                   "status": "ok", "valid_rmse": round(d["valid_rmse"], 6),
                   "best_epoch": d["best_epoch"] + 1, "n_test_rows": d["n_test"],
                   "history": d["history"]},
            fit_seconds=d["fit_seconds"]))
        ck = ckpt_dir / f"{kind}_full.pt"
        import torch
        torch.save({"state_dict": d["state_dict"], "arch": d["arch"],
                    "history": d["history"]}, ck)
        checkpoints[kind] = str(ck)

    # ---- ablation: sentiment impact on the best model ----
    add_direction_skill(results, 100.0 - pos_rate_test)
    best_name = pick_best(results)
    ablation: Dict[str, Any] = {"status": "skipped", "reason": "no successful model"}
    if args.ablation and best_name:
        logger.info("=== ABLATION on best model: %s ===", best_name)
        ablation = run_ablation(args, feat, splits, best_name, yte_r, yte_d, outdir,
                                device, results)
    elif args.ablation:
        logger.warning("Ablation requested but no model trained successfully")

    add_direction_skill(results, 100.0 - pos_rate_test)

    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "runtime_seconds": round(time.time() - t_start, 1),
        "dataset": {
            "merged": str(args.merged),
            "rows": int(len(feat)),
            "split": {k: int(len(v)) for k, v in splits.items()},
            "train_span": [str(feat["DateTime"].iloc[tr_i[0]]),
                           str(feat["DateTime"].iloc[tr_i[-1]])],
            "valid_span": ([str(feat["DateTime"].iloc[va_i[0]]),
                            str(feat["DateTime"].iloc[va_i[-1]])] if len(va_i) else None),
            "test_span": [str(feat["DateTime"].iloc[te_i[0]]),
                          str(feat["DateTime"].iloc[te_i[-1]])],
            "n_symbols": int(feat["Symbol"].nunique()),
            "features_full": FULL,
            "features_stock_only": STOCK_ONLY,
        },
        "test_positive_rate_pct": round(pos_rate_test, 3),
        "mape_floor": MAPE_FLOOR,
        "versions": versions,
        "results": results,
        "ablation": ablation,
        "checkpoints": checkpoints,
        "best_model": best_name,
    }
    write_json(outdir / "metrics.json", payload)
    pd.DataFrame(results).to_csv(outdir / "comparison.csv", index=False)
    if importances:
        pd.DataFrame(importances).to_csv(outdir / "feature_importance.csv", index=False)
    print_report(payload, outdir)
    return payload
def _save_gbdt(name: str, objs: Dict[str, Any], ckpt_dir: Path) -> None:
    """Persist fitted boosters so the best model can be reloaded later."""
    reg, clf = objs["reg"], objs["clf"]
    if name == "xgboost":
        reg.save_model(str(ckpt_dir / "xgboost_reg.ubj"))
        clf.save_model(str(ckpt_dir / "xgboost_dir.ubj"))
    elif name == "lightgbm":
        reg.booster_.save_model(str(ckpt_dir / "lightgbm_reg.txt"))
        clf.booster_.save_model(str(ckpt_dir / "lightgbm_dir.txt"))
    else:
        reg.save_model(str(ckpt_dir / "catboost_reg.cbm"))
        clf.save_model(str(ckpt_dir / "catboost_dir.cbm"))


def add_direction_skill(results: List[Dict[str, Any]], majority_pct: float) -> None:
    """Attach hit-rate skill over the always-majority-class strategy.

    On this test split ~70% of candles are down, so an always-down predictor
    already scores that high. Raw directional accuracy is therefore only
    meaningful relative to that floor.
    """
    for row in results:
        if row.get("directional_accuracy_pct") is not None:
            row["majority_class_pct"] = round(majority_pct, 3)
            row["directional_skill_pp"] = round(row["directional_accuracy_pct"]
                                                - majority_pct, 3)
        if row.get("directional_accuracy_cls_pct") is not None:
            row["directional_skill_cls_pp"] = round(row["directional_accuracy_cls_pct"]
                                                    - majority_pct, 3)


def pick_best(results: List[Dict[str, Any]]) -> Optional[str]:
    """Top model by hit rate of the predicted return, MAE as the tie-break.

    The hit rate is taken from the regression sign because it measures the thing
    the model is actually asked to predict (next-candle move). Reference baselines
    are excluded - they are context, not candidates. Skill over the
    majority-class floor is reported alongside for context.
    """
    ok = [r for r in results
          if r.get("status") == "ok" and r.get("group") not in ("Ablation", "Baseline")]
    if not ok:
        return None
    return max(ok, key=lambda r: (r.get("directional_accuracy_pct", 0.0),
                                  -r.get("mae", 1e9)))["model"]
def run_ablation(args, feat, splits, best_name, yte_r, yte_d, outdir, device,
                 results) -> Dict[str, Any]:
    """Re-train the winning model with full vs technical-only features."""
    tr_i, va_i, te_i = splits["train"], splits["valid"], splits["test"]
    y_all_r = feat["target_return"].to_numpy(dtype=np.float32)
    y_all_d = feat["target_direction"].to_numpy(dtype=np.float32)
    ckpt_dir = Path(outdir) / "checkpoints"
    out: Dict[str, Any] = {"model": best_name, "variants": {}}

    for label, cols in (("technical+news", FULL), ("technical_only", STOCK_ONLY)):
        if best_name in GBDT_FN:
            X = feat[list(cols)].to_numpy(dtype=np.float32)
            pack = (X[tr_i], y_all_r[tr_i], y_all_d[tr_i],
                    X[va_i], y_all_r[va_i], y_all_d[va_i], X[te_i])
            if best_name == "catboost":
                r = train_catboost(*pack, columns=cols,
                                   params=GBDT_DEFAULTS[best_name], seed=args.seed)
            elif best_name == "xgboost":
                r = train_xgboost(*pack, params=GBDT_DEFAULTS[best_name],
                                  seed=args.seed, columns=cols)
            else:
                r = train_lightgbm(*pack, params=GBDT_DEFAULTS[best_name],
                                   seed=args.seed)
            row = summarize(best_name, "Ablation", label, len(cols), yte_r, r["pred_reg"],
                            extra={"directional_accuracy_cls_pct":
                                   round(classification_accuracy(yte_d, r["pred_cls"]), 3),
                                   "status": "ok", "valid_rmse": round(r["va_rmse"], 6)},
                            fit_seconds=r["fit_seconds"])
            if label == "technical+news":
                _save_gbdt(f"{best_name}_ablation", r["objects"], ckpt_dir)
        else:
            d = train_deep(best_name, feat, cols, splits, device, args.epochs,
                           args.seq_len, args.batch_size, args.seed, args.lr, args.hidden,
                           args.dropout, not args.no_amp, args.reg_weight, args.patience)
            row = summarize(best_name, "Ablation", label, len(cols), d["y_true_reg"],
                            d["pred_reg"],
                            extra={"directional_accuracy_cls_pct":
                                   round(classification_accuracy(d["y_true_dir"], d["pred_cls"]), 3),
                                   "status": "ok", "valid_rmse": round(d["valid_rmse"], 6),
                                   "best_epoch": d["best_epoch"] + 1},
                            fit_seconds=d["fit_seconds"])
            if label == "technical+news":
                import torch
                torch.save({"state_dict": d["state_dict"], "arch": d["arch"],
                            "history": d["history"]},
                           ckpt_dir / f"{best_name}_ablation_full.pt")
        out["variants"][label] = row
        results.append(row)
        logger.info("Ablation %s | %-14s DA=%.2f%% MAE=%.6f RMSE=%.6f", best_name, label,
                    row["directional_accuracy_pct"], row["mae"], row["rmse"])

    full = out["variants"].get("technical+news")
    tech = out["variants"].get("technical_only")
    if full and tech:
        out["delta"] = {
            "directional_accuracy_pp": round(full["directional_accuracy_pct"]
                                             - tech["directional_accuracy_pct"], 3),
            "mae": round(full["mae"] - tech["mae"], 8),
            "rmse": round(full["rmse"] - tech["rmse"], 8),
            "mape_pct": round(full["mape_pct"] - tech["mape_pct"], 4),
        }
    return out
def print_report(payload: Dict[str, Any], outdir: Path) -> None:
    ds = payload["dataset"]
    print("\n" + "=" * 118)
    print("  PHASE 4 - TRAINING / EVALUATION / BENCHMARKING SUMMARY")
    print("=" * 118)
    print(f"  Dataset      : {ds['rows']:,} rows | split {ds['split']}")
    print(f"  Train span   : {ds['train_span'][0]} .. {ds['train_span'][1]}")
    print(f"  Test  span   : {ds['test_span'][0]} .. {ds['test_span'][1]}")
    print(f"  Tickers      : {ds['n_symbols']} | test direction positive rate "
          f"{payload['test_positive_rate_pct']:.2f}%")
    print(f"  MAPE floor   : {payload['mape_floor']} (5-min returns near zero)")
    print(f"  GPU          : {payload['versions'].get('gpu', 'cpu')}")
    print("-" * 118)
    rows = [r for r in payload["results"] if r.get("status") == "ok"]
    if rows:
        df = pd.DataFrame(rows)
        keep = ["model", "group", "feature_set", "n_features", "directional_accuracy_pct",
                "directional_skill_pp", "directional_accuracy_cls_pct",
                "directional_skill_cls_pp", "mae", "rmse", "mape_pct", "r2",
                "valid_rmse", "fit_seconds"]
        keep = [c for c in keep if c in df.columns]
        print(df[keep].sort_values("directional_skill_cls_pp", ascending=False).to_string(index=False))
        print(f"  Majority-class floor (always predict the majority direction): "
              f"{100.0 - payload['test_positive_rate_pct']:.2f}%")
    abl = payload.get("ablation", {})
    if abl.get("variants"):
        print("-" * 118)
        print(f"  ABLATION - sentiment impact on best model ({abl['model']})")
        adf = pd.DataFrame(list(abl["variants"].values()))
        print(adf[["feature_set", "n_features", "directional_accuracy_pct", "mae",
                   "rmse", "mape_pct"]].to_string(index=False))
        d = abl.get("delta")
        if d:
            print(f"  DELTA (technical+news - technical_only): "
                  f"DA {d['directional_accuracy_pp']:+.2f} pp | MAE {d['mae']:+.6f} | "
                  f"RMSE {d['rmse']:+.6f} | MAPE {d['mape_pct']:+.3f} pp")
    fi = Path(outdir) / "feature_importance.csv"
    if fi.exists():
        fdf = pd.read_csv(fi)
        if len(fdf):
            print("-" * 118)
            print("  TOP FEATURE IMPORTANCE (gain share %, [NEWS] = sentiment features)")
            top = fdf.sort_values("share_pct", ascending=False).head(15).copy()
            top["feature"] = top.apply(
                lambda r: f"[NEWS] {r['feature']}" if r["is_news"] else r["feature"], axis=1)
            print(top[["model", "feature", "share_pct"]].to_string(index=False))
            share = fdf[fdf["is_news"]].groupby("model")["share_pct"].sum()
            print("  Sentiment share of total gain: " +
                  ", ".join(f"{m}={v:.1f}%" for m, v in share.items()))
    print("-" * 118)
    print(f"  TOP-PERFORMING MODEL: {payload.get('best_model')} "
          f"(highest directional accuracy, MAE tie-break)")
    for name, path in payload.get("checkpoints", {}).items():
        print(f"    {name:10s} -> {path}")
    print(f"  Artifacts: {outdir}/metrics.json, comparison.csv, feature_importance.csv")
    print("=" * 118 + "\n")


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Phase 4 benchmark: GBDT + deep models.")
    p.add_argument("--merged", default=str(th.DEFAULT_MERGED))
    p.add_argument("--outdir", default=str(REPO_ROOT / ".cache" / "phase4"))
    p.add_argument("--models", default="xgboost,lightgbm,catboost,lstm,tcn,patchtst")
    p.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    p.add_argument("--epochs", type=int, default=15)
    p.add_argument("--batch-size", type=int, default=1024)
    p.add_argument("--reg-weight", type=float, default=1.0)
    p.add_argument("--patience", type=int, default=6)
    p.add_argument("--seq-len", type=int, default=64)
    p.add_argument("--lr", type=float, default=1e-3)
    p.add_argument("--hidden", type=int, default=128)
    p.add_argument("--dropout", type=float, default=0.1)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--no-amp", action="store_true")
    p.add_argument("--ablation", action="store_true", help="Sentiment ablation study.")
    p.add_argument("--limit", type=int, default=None, help="Smoke-test row cap.")
    return p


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
