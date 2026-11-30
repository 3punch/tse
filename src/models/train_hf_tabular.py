"""
train_hf_tabular.py
-------------------
Memory-safe training/evaluation of Hugging Face tabular foundation models on the
merged 5-minute TSE stock + Telegram news dataset, compared against the Prompt-1
stock-only baseline re-run on the SAME rows and chronological split.

Dataset
  ~/Desktop/TSE_Project/merged_stock_news_5m.parquet (646 rows x 24 cols,
  16 symbols, one session: 2025-07-16 09:00 -> 15:50 Tehran time).

Models
  1. stock-only MLP baseline (from prompt 1: src/models/baseline_stock_only.py),
     re-trained on the SAME feature matrix/split, WITHOUT news columns.
  2. Mitra classifier  (autogluon/mitra-classifier,  downloaded from HF Hub).
  3. Mitra regressor   (autogluon/mitra-regressor,   downloaded from HF Hub).
  4. TabFM             (google/tabfm-1.0.0-pytorch,  downloaded from HF Hub)
     - skipped automatically when weights are absent unless --require-tabfm.
     - classification + regression configs are cached separately.

Memory safety
  * A spawn-safe lazy Parquet dataset (PyArrow metadata + column projection).
  * DataLoader batch_size=16/32, num_workers=2, pin_memory=False.
  * TabFM inference runs in chunks of `--tabfm-chunk` test rows so the train
    context and attention buffers never materialise over the whole split.
  * AutoGluon Mitra runs via subprocesses with a RAM watchdog + retry-once.

Mixed precision
  * CUDA fp16 autocast when a GPU is present; CPU bfloat16 autocast probe
    (mirrors the approved pattern from news_integration.py).
  * TabFM exposes use_amp itself; Mitra/MLP run under torch autocast where valid.

Comparison
  * Directional accuracy, F1, RMSE and MAE on the SAME chronological test split
    for every row of the final comparison table.
"""

"""Shared constants, lazy dataset, feature engineering, split and metrics."""

import argparse
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import duckdb
import numpy as np
import pandas as pd

logger = logging.getLogger("train_hf_tabular")

REPO_ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = REPO_ROOT / "src" / "models"
DEFAULT_MERGED = str(REPO_ROOT / "merged_stock_news_5m.parquet")
DEFAULT_OUTDIR = str(REPO_ROOT / ".cache" / "hf_tabular")

if str(MODELS_DIR) not in sys.path:
    sys.path.insert(0, str(MODELS_DIR))

# ---------------------------------------------------------------------------
# Feature specification (Prompt-1 technical features + sector news sentiment)
# ---------------------------------------------------------------------------
TECH_COLS = [
    "log_return",
    "dist_sma_12",
    "dist_sma_26",
    "dist_ema_12",
    "dist_ema_26",
    "rsi_14",
    "macd_line",
    "macd_signal",
    "macd_hist",
    "bb_pct_b",
    "bb_width",
    "volume_log_change",
    "volatility_20",
    "hl_spread",
]
NEWS_COLS = [
    "news_sentiment_mean",
    "news_sentiment_std",
    "news_sentiment_views_weighted",
    "news_sentiment_min",
    "news_sentiment_max",
    "news_positive_ratio",
    "news_negative_ratio",
    "news_channel_count",
    "news_article_count",
    "minutes_since_news",
]
STOCK_ONLY_COLS = TECH_COLS
COMBINED_COLS = TECH_COLS + NEWS_COLS

TABFM_CLS_REPO = "google/tabfm-1.0.0-pytorch"
MITRA_CLS_REPO = "autogluon/mitra-classifier"
MITRA_REG_REPO = "autogluon/mitra-regressor"

TABFM_TIMEOUT_S = 900
MITRA_TIMEOUT_S = 1200
MLP_TIMEOUT_S = 600
TABFM_DOWNLOAD_TIMEOUT_S = 1800
# Kill a worker whose RSS tree exceeds this (runaway guard; Mitra's static
# estimate is ~7 GB so the limit must sit above it).
WORKER_RAM_LIMIT_GB = 9.0


def build_arg_parser() -> "argparse.ArgumentParser":
    p = argparse.ArgumentParser(description="Train/evaluate HF tabular FMs on merged stock+news data.")
    p.add_argument("--merged", default=DEFAULT_MERGED)
    p.add_argument("--outdir", default=DEFAULT_OUTDIR)
    p.add_argument("--batch-size", type=int, default=16)
    p.add_argument("--num-workers", type=int, default=2)
    p.add_argument("--epochs", type=int, default=5)
    p.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    p.add_argument("--no-amp", action="store_true", help="Disable autocast mixed precision.")
    p.add_argument("--mitra-fine-tune", action="store_true",
                   help="Fine-tune Mitra instead of zero-shot (CPU is 12-63x slower).")
    p.add_argument("--mitra-time-limit", type=int, default=900, help="Seconds budget per Mitra fit.")
    p.add_argument("--mitra-finetune-steps", type=int, default=10)
    p.add_argument("--mitra-max-mem-ratio", type=float, default=5.0,
                   help="ag.max_memory_usage_ratio for Mitra; AutoGluon's guard otherwise "
                        "skips Mitra when its static ~7 GB estimate exceeds free RAM "
                        "(threshold fluctuates with free memory, so overshoot; the worker "
                        "RAM watchdog is the real backstop).")
    p.add_argument("--tabfm-estimators", type=int, default=4, help="TabFM n_estimators (72-row test).")
    p.add_argument("--tabfm-batch-size", type=int, default=16)
    p.add_argument("--tabfm-chunk", type=int, default=32, help="Max test rows per TabFM forward pass.")
    p.add_argument("--tabfm-context", type=int, default=300, help="Max train rows passed as ICL context.")
    p.add_argument("--require-tabfm", action="store_true",
                   help="Fail if TabFM weights are missing instead of marking it skipped.")
    p.add_argument("--worker", default=None,
                   choices=["mlp", "mitra-clf", "mitra-reg", "tabfm", "tabfm-download"],
                   help="Internal: run one model worker subprocess and exit.")
    return p


def resolve_device(pref: str = "auto"):
    import torch

    if pref == "cpu":
        return torch.device("cpu")
    if pref == "cuda":
        return torch.device("cuda" if torch.cuda.is_available() else "cpu")
    return torch.device("cuda" if torch.cuda.is_available() else "cpu")


def resolve_device_best(pref: str = "auto") -> str:
    try:
        return str(resolve_device(pref))
    except Exception:
        return "cpu"


def resolve_amp(device_str: str, no_amp: bool) -> Tuple[bool, str, str]:
    """Return (amp_active, amp_device_type, amp_dtype). CUDA fp16 / CPU bf16 probe."""
    import torch

    if no_amp:
        return False, "cpu", "float32"
    if device_str == "cuda" and torch.cuda.is_available():
        return True, "cuda", "float16"
    try:
        with torch.inference_mode(), torch.autocast(device_type="cpu", dtype=torch.bfloat16):
            x = torch.randn(1, 4)
            _ = (x @ x.T).sum()
        return True, "cpu", "bfloat16"
    except Exception as exc:
        logger.info("CPU autocast unavailable (%s) -> fp32.", type(exc).__name__)
        return False, "cpu", "float32"


def amp_context(device_type: str):
    import torch

    if device_type == "cuda":
        return torch.autocast(device_type="cuda", dtype=torch.float16)
    return torch.autocast(device_type="cpu", dtype=torch.bfloat16)


# ---------------------------------------------------------------------------
# Spawn-safe lazy Parquet dataset (no shared handles cross the spawn boundary)
# ---------------------------------------------------------------------------
def torch_dataset_base():
    from torch.utils.data import Dataset as TorchDataset

    return TorchDataset


class MergedLazyDataset(torch_dataset_base()):
    """Lazily read the feature bundle with zero shared state across workers.

    The parent only asks for metadata (row count). Each worker opens its own
    PyArrow handle on first access and caches the requested column projection
    (a few MB), so no open handle crosses the spawn boundary. Logical rows map
    through an optional `order` permutation (chronological split slices).

    Optional `target_cols` switches the return contract from
    ``(features, phys_idx)`` to ``(features, y_clf, y_reg)`` — the Prompt-1
    StockMultiTaskMLP contract, with each target shaped ``(1,)`` so BCE/MSE
    see ``(B, 1)`` after collation. Optional train-fitted ``mean``/``std``
    standardize features lazily inside each worker.
    """

    def __init__(self, parquet_path: str, feature_cols: Sequence[str],
                 order: Optional[np.ndarray] = None,
                 target_cols: Optional[Sequence[str]] = None,
                 mean: Optional[np.ndarray] = None,
                 std: Optional[np.ndarray] = None,
                 target_center: Optional[float] = None,
                 target_scale: Optional[float] = None):
        import pyarrow.parquet as pq

        self.path = str(parquet_path)
        self.feature_cols = list(feature_cols)
        self.target_cols = list(target_cols) if target_cols else []
        self.order = None if order is None else np.asarray(order, dtype=np.int64)
        self.mean = None if mean is None else np.asarray(mean, dtype=np.float32)
        self.std = None if std is None else np.asarray(std, dtype=np.float32)
        self.target_center = (0.0 if target_center is None else float(target_center))
        self.target_scale = (1.0 if not target_scale else float(target_scale))
        self.n_rows = int(pq.ParquetFile(self.path).metadata.num_rows)
        self._cache = None

    def _table(self):
        if self._cache is None:
            import pyarrow.parquet as pq

            cols = self.feature_cols + [c for c in self.target_cols
                                        if c not in self.feature_cols]
            self._cache = pq.read_table(self.path, columns=cols).to_pandas()
        return self._cache

    def __len__(self) -> int:
        return int(len(self.order) if self.order is not None else self.n_rows)

    def __getitem__(self, idx: int):
        import torch

        phys = int(self.order[idx]) if self.order is not None else int(idx)
        tbl = self._table().iloc[phys]
        row = tbl[self.feature_cols].to_numpy(dtype=np.float32, copy=True)
        if self.mean is not None and self.std is not None:
            row = (row - self.mean) / self.std
        x = torch.from_numpy(np.ascontiguousarray(row, dtype=np.float32))
        if not self.target_cols:
            return x, torch.tensor(phys, dtype=torch.long)
        y = tbl[self.target_cols].to_numpy(dtype=np.float32, copy=True)
        y_clf = torch.from_numpy(np.ascontiguousarray(y[0:1], dtype=np.float32))
        # y_reg is served in standardized space (see build_mlp_loaders).
        y_reg = torch.from_numpy(
            np.ascontiguousarray((y[1:2] - self.target_center) / self.target_scale,
                                 dtype=np.float32))
        return x, y_clf, y_reg


# ---------------------------------------------------------------------------
# Feature matrix, chronological split, and shared metrics
# ---------------------------------------------------------------------------
def build_feature_frame(merged_path: str) -> pd.DataFrame:
    """Load the merged parquet, engineer Prompt-1 technical features plus the
    already-present news sentiment block, and build forward-looking targets.

    The news columns in the merged file are contemporaneous with each candle, so
    target construction from `Close` is the only operation that looks ahead, and
    predictions for row *t* never see row *t+1* (next-candle returns/direction).
    """
    import baseline_stock_only as base

    con = duckdb.connect()
    df = con.execute(
        "SELECT * FROM read_parquet('" + str(merged_path).replace("\\", "/") + "')"
    ).df()
    con.close()
    logger.info("Loaded merged frame: %d rows x %d cols", len(df), len(df.columns))
    df = df.rename(columns={"ts": "DateTime", "symbol": "Symbol"})
    df["DateTime"] = pd.to_datetime(df["DateTime"])
    df = df.sort_values(["Symbol", "DateTime"]).reset_index(drop=True)
    # compute_technical_indicators_per_symbol() runs a per-symbol `group.dropna()`,
    # so auxiliary columns carrying nulls (last_news_ts: 57, *_raw: 403) must not
    # reach it or ~60% of the rows silently vanish. They are not model features;
    # the forward-filled NEWS_COLS block is the canonical sentiment representation.
    drop_cols = [c for c in ("last_news_ts", "news_is_fresh",
                             "news_sentiment_mean_raw",
                             "news_sentiment_views_weighted_raw",
                             "news_article_count_raw") if c in df.columns]
    if drop_cols:
        df = df.drop(columns=drop_cols)
    # "no news ever" sentinel; must be filled BEFORE feature engineering (dropna).
    if "minutes_since_news" in df.columns:
        df["minutes_since_news"] = pd.to_numeric(
            df["minutes_since_news"], errors="coerce").fillna(10 ** 6)
    for col in NEWS_COLS:
        if col in df.columns and col != "minutes_since_news":
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)
    feat = base.compute_technical_indicators_per_symbol(df)
    feat = feat.dropna(subset=TECH_COLS).reset_index(drop=True)
    feat = feat.sort_values("DateTime").reset_index(drop=True)
    logger.info("Feature frame: %d rows (span %s -> %s)", len(feat),
                feat["DateTime"].min(), feat["DateTime"].max())
    return feat


def chronological_split(n: int, train: float = 0.70, valid: float = 0.15) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    idx = np.arange(n, dtype=np.int64)
    cut1, cut2 = int(n * train), int(n * (train + valid))
    return idx[:cut1], idx[cut1:cut2], idx[cut2:]


def compute_metrics(y_true_clf: np.ndarray, y_pred_clf: Optional[np.ndarray],
                    y_true_reg: np.ndarray, y_pred_reg: Optional[np.ndarray]) -> Dict[str, Any]:
    """Shared metrics on the SAME chronological test split.

    Either prediction side may be None (failed/skipped worker) — the metric is
    then reported as None while the other side still gets computed. Length
    mismatches are treated as missing (reported None) instead of crashing.
    """
    from sklearn.metrics import accuracy_score, f1_score, mean_absolute_error, mean_squared_error

    yt = np.asarray(y_true_clf).astype(int).ravel()
    tr = np.asarray(y_true_reg, dtype=float).ravel()
    out: Dict[str, Any] = {
        "directional_accuracy": None,
        "f1": None,
        "rmse": None,
        "mae": None,
        "n_test": int(len(yt)),
        "test_positive_rate": float(np.mean(yt)) if len(yt) else 0.0,
    }
    if y_pred_clf is not None:
        yp = np.asarray(y_pred_clf).astype(int).ravel()
        if len(yp) == len(yt) and len(yt):
            out["directional_accuracy"] = float(accuracy_score(yt, yp))
            out["f1"] = float(f1_score(yt, yp, zero_division=0))
    if y_pred_reg is not None:
        pr = np.asarray(y_pred_reg, dtype=float).ravel()
        if len(pr) == len(tr) and len(tr):
            out["rmse"] = float(np.sqrt(mean_squared_error(tr, pr)))
            out["mae"] = float(mean_absolute_error(tr, pr))
    return out


# ---------------------------------------------------------------------------
# Prompt-1 MLP baseline, re-trained on the same rows/split (stock-only cols)
# ---------------------------------------------------------------------------
def train_mlp_block(loaders: Dict[str, Any], feature_cols: Sequence[str],
                    epochs: int, device: str, amp_active: bool, amp_dtype: str,
                    seed: int = 0) -> Dict[str, Any]:
    """Prompt-1 multi-task MLP over lazy-bundle DataLoaders.

    Mirrors `baseline_stock_only.train_eval_pipeline` (AdamW lr=1e-3 wd=1e-4,
    loss = BCE + 100*MSE, grad clip 1.0, early stop on valid loss) but streams
    features through MergedLazyDataset + DataLoader instead of materializing
    the matrix. Loaders must yield ``(x, y_clf, y_reg)``; the "train" loader
    should use ``drop_last=True`` so BatchNorm never sees a batch of 1.
    """
    import torch
    from torch.utils.data import DataLoader  # noqa: F401  (loaders built by caller)

    import baseline_stock_only as base

    torch.manual_seed(seed)
    np.random.seed(seed)
    dev = torch.device(device)
    model = base.StockMultiTaskMLP(input_dim=len(feature_cols)).to(dev)
    opt = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
    bce = torch.nn.BCEWithLogitsLoss()
    mse = torch.nn.MSELoss()

    best, best_state, wait = float("inf"), None, 0
    for epoch in range(epochs):
        model.train()
        for xb, cb, rb in loaders["train"]:
            xb, cb, rb = xb.to(dev), cb.to(dev), rb.to(dev)
            opt.zero_grad()
            if amp_active:
                with amp_context("cuda" if dev.type == "cuda" else "cpu"):
                    logits, preds = model(xb)
                    loss = bce(logits, cb) + 100.0 * mse(preds, rb)
            else:
                logits, preds = model(xb)
                loss = bce(logits, cb) + 100.0 * mse(preds, rb)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
        model.eval()
        tot, n = 0.0, 0
        with torch.no_grad():
            for xb, cb, rb in loaders["valid"]:
                xb, cb, rb = xb.to(dev), cb.to(dev), rb.to(dev)
                logits, preds = model(xb)
                tot += float((bce(logits, cb) + 100.0 * mse(preds, rb)).item())
                n += 1
        val = tot / max(n, 1)
        logger.info("MLP epoch %d/%d: valid_loss=%.5f", epoch + 1, epochs, val)
        if val < best:
            best, best_state, wait = val, {k: v.cpu().clone()
                                           for k, v in model.state_dict().items()}, 0
        else:
            wait += 1
            if wait >= 3:
                break
    if best_state is not None:
        model.load_state_dict({k: v.to(dev) for k, v in best_state.items()})
    model.eval()
    pc, pr = [], []
    with torch.no_grad():
        for xb, _, _ in loaders["test"]:
            logits, preds = model(xb.to(dev))
            pc.append(torch.sigmoid(logits).cpu().numpy().ravel())
            pr.append(preds.cpu().numpy().ravel())
    pred_clf = (np.concatenate(pc) >= 0.5).astype(int) if pc else np.zeros(0, dtype=int)
    pred_reg = np.concatenate(pr) if pr else np.zeros(0, dtype=float)
    return {
        "pred_clf": pred_clf,
        "pred_reg": pred_reg,
        "val_loss": best,
    }


def build_mlp_loaders(bundle: Path, meta: Dict[str, Any], feature_cols: Sequence[str],
                      args: argparse.Namespace):
    """Fit a StandardScaler on the train slice, then build spawn-safe lazy
    DataLoaders for each split (train shuffles with drop_last=True; valid/test
    keep chronological order). pin_memory stays False per spec."""
    from torch.utils.data import DataLoader

    tr, va, te = load_bundle_splits(bundle, meta)
    mean = tr[list(feature_cols)].mean().to_numpy(dtype=np.float32)
    std = tr[list(feature_cols)].std(ddof=0).to_numpy(dtype=np.float32)
    std[std < 1e-8] = 1.0

    # target_return has std ~0.003 while features are standardized to std=1, so an
    # unconstrained reg head settles ~8x too large: measured RMSE 0.0488 vs 0.0030
    # for a constant predictor. Standardizing the regression TARGET fixes it
    # (RMSE 0.0030); worker_mlp inverts the transform before reporting.
    r_mean = float(tr["target_return"].mean())
    r_std = float(tr["target_return"].std(ddof=0)) or 1.0
    if r_std < 1e-12:
        r_std = 1.0

    n_tr, n_va, n_te = int(meta["train_n"]), int(meta["valid_n"]), int(meta["test_n"])
    tgt = ["target_direction", "target_return"]  # (clf, reg) order for the dataset
    orders = {
        "train": np.arange(0, n_tr, dtype=np.int64),
        "valid": np.arange(n_tr, n_tr + n_va, dtype=np.int64),
        "test": np.arange(n_tr + n_va, n_tr + n_va + n_te, dtype=np.int64),
    }
    datasets = {k: MergedLazyDataset(str(bundle), feature_cols, order=o,
                                     target_cols=tgt, mean=mean, std=std,
                                     target_center=r_mean, target_scale=r_std)
                for k, o in orders.items()}
    nw = max(0, int(getattr(args, "num_workers", 0)))
    bs = int(getattr(args, "batch_size", 16))
    # BatchNorm1d dies on a train batch of 1 (161 rows % 16 == 1) -> drop it.
    drop_last = len(datasets["train"]) % bs == 1
    loaders = {
        "train": DataLoader(datasets["train"], batch_size=bs, shuffle=True,
                            num_workers=nw, pin_memory=False, drop_last=drop_last,
                            persistent_workers=(nw > 0)),
        "valid": DataLoader(datasets["valid"], batch_size=bs, shuffle=False,
                            num_workers=0, pin_memory=False),
        "test": DataLoader(datasets["test"], batch_size=bs, shuffle=False,
                           num_workers=0, pin_memory=False),
    }
    return loaders, {"feature_mean": mean.tolist(), "feature_std": std.tolist(),
                     "target_mean": r_mean, "target_std": r_std}


# ---------------------------------------------------------------------------
# HF weight preflight: resolve Hub cache state before spawning any worker
# ---------------------------------------------------------------------------
def hf_file_state(repo_id: str, filename: str) -> Dict[str, Any]:
    try:
        from huggingface_hub import HfApi

        info = HfApi().model_info(repo_id)
        for sib in info.siblings or []:
            if sib.rfilename == filename:
                return {"repo": repo_id, "file": filename,
                        "expected_bytes": getattr(sib, "size", None)}
    except Exception as exc:
        return {"repo": repo_id, "file": filename, "error": f"{type(exc).__name__}: {exc}"}
    return {"repo": repo_id, "file": filename, "error": "file not listed"}


def hf_cached_path(repo_id: str, filename: str) -> Optional[str]:
    try:
        from huggingface_hub import try_to_load_from_cache

        return try_to_load_from_cache(repo_id, filename)
    except Exception:
        return None


def hf_repo_size(repo_id: str, filenames: Sequence[str]) -> Optional[float]:
    total = 0.0
    for name in filenames:
        st = hf_file_state(repo_id, name)
        if st.get("expected_bytes"):
            total += float(st["expected_bytes"])
        else:
            return None
    return total


def download_with_retries(repo_id: str, filename: str, timeout: int,
                          retries: int = 2) -> Optional[str]:
    from huggingface_hub import hf_hub_download

    last: Optional[Exception] = None
    for _ in range(max(1, retries + 1)):
        try:
            return hf_hub_download(repo_id=repo_id, filename=filename, timeout=timeout)
        except Exception as exc:
            last = exc
            logger.warning("HF download retry %s/%s: %s", filename, type(exc).__name__, str(exc)[:120])
            time.sleep(5)
    logger.warning("HF download failed for %s/%s: %s", repo_id, filename, last)
    return None


def tabfm_preflight() -> Dict[str, Any]:
    info = {"repo": TABFM_CLS_REPO,
            "classification_weights": hf_file_state(TABFM_CLS_REPO, "classification/model.safetensors"),
            "regression_weights": hf_file_state(TABFM_CLS_REPO, "regression/model.safetensors")}
    info["classification_cached"] = hf_cached_path(TABFM_CLS_REPO, "classification/model.safetensors")
    info["regression_cached"] = hf_cached_path(TABFM_CLS_REPO, "regression/model.safetensors")
    info["total_bytes"] = hf_repo_size(TABFM_CLS_REPO,
                                       ["classification/model.safetensors", "regression/model.safetensors"])
    info["ready"] = bool(info["classification_cached"] and info["regression_cached"])
    if info["total_bytes"]:
        logger.info("TabFM total weights: %.1f GB (this link measured ~15 KB/s).",
                    info["total_bytes"] / 1e9)
    return info


def mitra_preflight() -> Dict[str, Any]:
    out = {}
    for task, repo in (("classifier", MITRA_CLS_REPO), ("regressor", MITRA_REG_REPO)):
        entry = hf_file_state(repo, "model.safetensors")
        entry["cached"] = hf_cached_path(repo, "model.safetensors")
        out[task] = entry
    out["ready"] = bool(out["classifier"].get("cached") and out["regressor"].get("cached"))
    return out


# ---------------------------------------------------------------------------
# Subprocess orchestration with a RAM watchdog + one retry
# ---------------------------------------------------------------------------
def _tree_rss_gb(pid: int) -> float:
    """Total RSS of pid + descendants in GB (0.0 when psutil cannot see them)."""
    try:
        import psutil

        proc = psutil.Process(pid)
        total = proc.memory_info().rss
        for child in proc.children(recursive=True):
            try:
                total += child.memory_info().rss
            except Exception:
                continue
        return total / 1e9
    except Exception:
        return 0.0


def _kill_tree(proc: "subprocess.Popen") -> None:
    """Kill a worker and its children (DataLoader spawns) on Windows/POSIX."""
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, timeout=30)
            return
        except Exception:
            pass
    try:
        proc.kill()
    except Exception:
        pass


def run_guarded(cmd: Sequence[str], timeout_s: int, retry_once: bool = True,
                ram_limit_gb: Optional[float] = None,
                log_name: str = "worker") -> Tuple[int, str]:
    """Run a worker with OMP thread caps, a wall-clock timeout, an optional
    RSS watchdog and one retry. Output goes to a log file (never a pipe, so a
    chatty child cannot deadlock us) and only its tail is returned."""
    env = dict(os.environ)
    env.setdefault("OMP_NUM_THREADS", "4")
    env.setdefault("MKL_NUM_THREADS", "4")
    env.setdefault("OPENBLAS_NUM_THREADS", "4")
    log_dir = REPO_ROOT / ".cache" / "hf_tabular_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    attempts = 2 if retry_once else 1
    last = (-1, "")
    for attempt in range(attempts):
        log_path = log_dir / f"{log_name}_a{attempt}_{int(time.time())}.log"
        killed_reason: Optional[str] = None
        try:
            with open(log_path, "w", encoding="utf-8", errors="replace") as logf:
                proc = subprocess.Popen([str(c) for c in cmd], stdout=logf,
                                        stderr=subprocess.STDOUT, env=env,
                                        cwd=str(REPO_ROOT))
                t0 = time.time()
                while proc.poll() is None:
                    if time.time() - t0 > timeout_s:
                        killed_reason = f"timeout after {timeout_s}s"
                        _kill_tree(proc)
                        break
                    if ram_limit_gb:
                        rss = _tree_rss_gb(proc.pid)
                        if rss > ram_limit_gb:
                            killed_reason = f"RAM watchdog: {rss:.1f} GB > {ram_limit_gb} GB"
                            _kill_tree(proc)
                            break
                    time.sleep(2)
                try:
                    proc.wait(timeout=30)
                except Exception:
                    pass
            try:
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
            except Exception:
                tail = ""
            if killed_reason:
                rc = 124 if killed_reason.startswith("timeout") else 137
                tail = f"[{killed_reason}]\n" + tail
                logger.warning("worker %s killed: %s", log_name, killed_reason)
            else:
                rc = int(proc.returncode or 0)
            last = (rc, tail)
            if rc == 0:
                try:
                    log_path.unlink()
                except Exception:
                    pass
                return last
            logger.warning("worker %s failed (attempt %d/%d, rc=%d).",
                           log_name, attempt + 1, attempts, rc)
        except Exception as exc:
            last = (-1, f"{type(exc).__name__}: {exc}")
            logger.warning("worker %s launch error: %s", log_name, exc)
        time.sleep(3)
    return last


def write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, default=str)


def read_json(path: Path) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------------------
# Feature bundle on disk: one source of truth consumed by every worker
# ---------------------------------------------------------------------------
def dump_bundle(outdir: Path, feat: pd.DataFrame, cols: Sequence[str],
                tr: np.ndarray, va: np.ndarray, te: np.ndarray) -> Path:
    bundle = REPO_ROOT / ".cache" / "hf_tabular_bundle.parquet"
    keep = ["DateTime", "target_return", "target_direction"] + [c for c in cols if c in feat.columns]
    for c in ("DateTime",):
        feat[c] = pd.to_datetime(feat[c])
    feat[keep].to_parquet(bundle, index=False)
    meta = {
        "columns": list(keep),
        "n": int(len(feat)),
        "train": [int(tr[0]), int(tr[-1])] if len(tr) else [],
        "valid": [int(va[0]), int(va[-1])] if len(va) else [],
        "test": [int(te[0]), int(te[-1])] if len(te) else [],
        "train_n": int(len(tr)),
        "valid_n": int(len(va)),
        "test_n": int(len(te)),
    }
    write_json(outdir / "bundle.json", meta)
    logger.info("Wrote feature bundle %s (%d rows).", bundle, len(feat))
    return bundle


def load_bundle_splits(bundle: Path, meta: Dict[str, Any]):
    import pyarrow.parquet as pq

    table = pq.read_table(str(bundle)).to_pandas()
    n = meta["train_n"]
    cut2 = n + meta["valid_n"]
    tr = table.iloc[:n].reset_index(drop=True)
    va = table.iloc[n:cut2].reset_index(drop=True)
    te = table.iloc[cut2:cut2 + meta["test_n"]].reset_index(drop=True)
    return tr, va, te


# ---------------------------------------------------------------------------
# Worker: Mitra classifier / regressor (runs inside train_hf_tabular.py --worker)
# ---------------------------------------------------------------------------
def worker_mitra(args: argparse.Namespace, task: str) -> Dict[str, Any]:
    """Fit one Mitra head (zero-shot by default) and score the shared test split."""
    import shutil

    from autogluon.tabular import TabularPredictor

    outdir = Path(args.outdir)
    meta = read_json(outdir / "bundle.json")
    bundle = REPO_ROOT / ".cache" / "hf_tabular_bundle.parquet"
    tr, _va, te = load_bundle_splits(bundle, meta)
    t0 = time.time()

    if task == "classifier":
        label, problem, repo = "target_direction", "binary", MITRA_CLS_REPO
    else:
        label, problem, repo = "target_return", "regression", MITRA_REG_REPO

    keep = [c for c in meta["columns"] if c not in ("DateTime", "target_return", "target_direction")]
    tr_fit = tr[keep + [label]].copy()
    te_x = te[keep]
    if task == "classifier":
        tr_fit[label] = tr_fit[label].astype(int)

    hyp: Dict[str, Any] = {"fine_tune": bool(args.mitra_fine_tune), "hf_model": repo,
                           # AutoGluon's memory guard estimated ~7 GB for Mitra on a
                           # machine with ~5 GB free and skipped the model outright
                           # (NotEnoughMemoryError). Zero-shot inference on a 161-row
                           # support set uses far less; raise the guard threshold.
                           "ag.max_memory_usage_ratio": float(args.mitra_max_mem_ratio)}
    if args.mitra_fine_tune:
        hyp["fine_tune_steps"] = int(args.mitra_finetune_steps)
    logger.info("Mitra %s: fit on %d rows (fine_tune=%s).", task, len(tr_fit), bool(args.mitra_fine_tune))

    path = outdir / f"mitra_{task}"
    shutil.rmtree(path, ignore_errors=True)  # stale predictors upset fit() on retry
    predictor = TabularPredictor(label=label, problem_type=problem,
                                 path=str(path), verbosity=2)
    predictor.fit(tr_fit, hyperparameters={"MITRA": hyp},
                  time_limit=int(args.mitra_time_limit))

    pred_clf: Optional[List[int]] = None
    pred_reg: Optional[List[float]] = None
    if task == "classifier":
        proba = predictor.predict_proba(te_x)
        if isinstance(proba, pd.DataFrame):
            cols = list(proba.columns)
            pos = 1 if 1 in cols else cols[-1]
            p = proba[pos].to_numpy(dtype=float)
        else:
            p = np.asarray(proba, dtype=float)
            if p.ndim == 2:
                p = p[:, -1]
        pred_clf = (p >= 0.5).astype(int).tolist()
    else:
        pred_reg = np.asarray(predictor.predict(te_x), dtype=float).ravel().tolist()

    result = {
        "status": "ok",
        "model": f"Mitra {task} ({repo})",
        "pred_clf": pred_clf,
        "pred_reg": pred_reg,
        "fit_seconds": round(time.time() - t0, 1),
        "fine_tuned": bool(args.mitra_fine_tune),
        "n_train": int(len(tr_fit)),
        "n_test": int(len(te)),
        "note": ("fine-tuned" if args.mitra_fine_tune else "zero-shot"),
    }
    write_json(outdir / f"mitra_{task}.json", result)
    logger.info("Mitra %s done in %.1fs.", task, result["fit_seconds"])
    return result
# ---------------------------------------------------------------------------
# Worker: stock-only MLP baseline (lazy bundle -> DataLoader -> StockMultiTaskMLP)
# ---------------------------------------------------------------------------
def worker_mlp(args: argparse.Namespace) -> Dict[str, Any]:
    """Prompt-1 stock-only MLP on the shared chronological split.

    Features stream through MergedLazyDataset + DataLoader (batch_size per CLI,
    num_workers per CLI, pin_memory=False) rather than being materialized.
    """
    outdir = Path(args.outdir)
    meta = read_json(outdir / "bundle.json")
    bundle = REPO_ROOT / ".cache" / "hf_tabular_bundle.parquet"
    feature_cols = [c for c in STOCK_ONLY_COLS if c in meta["columns"]]
    if not feature_cols:
        raise RuntimeError("No stock-only feature columns in bundle.")

    device = resolve_device_best(args.device)
    amp_on, amp_type, amp_dtype = resolve_amp(device, args.no_amp)
    logger.info("MLP worker: %d stock features, device=%s, amp=%s(%s).",
                len(feature_cols), device, amp_on, amp_dtype)

    t0 = time.time()
    loaders, scaler = build_mlp_loaders(bundle, meta, feature_cols, args)
    res = train_mlp_block(loaders, feature_cols, int(args.epochs), device,
                          amp_on, amp_dtype)
    # train_mlp_block predicts in standardized-target space; report real returns.
    pred_reg = (np.asarray(res["pred_reg"], dtype=np.float64) * float(scaler["target_std"])
                + float(scaler["target_mean"]))
    result = {
        "status": "ok",
        "model": f"MLP baseline (stock-only, {len(feature_cols)} tech features)",
        "pred_clf": np.asarray(res["pred_clf"]).astype(int).tolist(),
        "pred_reg": pred_reg.tolist(),
        "fit_seconds": round(time.time() - t0, 1),
        "val_loss": float(res["val_loss"]) if np.isfinite(res["val_loss"]) else None,
        "n_test": int(meta["test_n"]),
        "note": f"bs={args.batch_size}, workers={args.num_workers}, amp={amp_dtype}",
        "amp": {"active": bool(amp_on), "device_type": amp_type, "dtype": amp_dtype},
        "device": device,
        "scaler": scaler,
    }
    write_json(outdir / "mlp.json", result)
    logger.info("MLP worker done in %.1fs.", result["fit_seconds"])
    return result



# ---------------------------------------------------------------------------
# Worker: TabFM (chunked ICL inference; skipped when weights are absent)
# ---------------------------------------------------------------------------
def worker_tabfm(args: argparse.Namespace) -> Dict[str, Any]:
    """Fit TabFM's in-context support set once per task, then predict the test
    split in chunks of `--tabfm-chunk` rows so attention buffers stay bounded.
    Classification and regression weights are loaded sequentially (never both
    resident) and freed between tasks.
    """
    import gc

    import torch

    outdir = Path(args.outdir)
    pre = tabfm_preflight()
    if not pre.get("ready"):
        status = "failed" if args.require_tabfm else "skipped"
        reason = (f"TabFM weights absent in HF cache "
                  f"({_bytes_gb(pre)} expected; link measured ~15 KB/s)")
        result = {"status": status, "model": "TabFM", "pred_clf": None,
                  "pred_reg": None, "note": reason}
        write_json(outdir / "tabfm.json", result)
        logger.warning("TabFM %s: %s", status, reason)
        return result

    from tabfm import TabFMClassifier, TabFMRegressor, tabfm_v1_0_0_pytorch as v1

    meta = read_json(outdir / "bundle.json")
    bundle = REPO_ROOT / ".cache" / "hf_tabular_bundle.parquet"
    tr, _va, te = load_bundle_splits(bundle, meta)
    keep = [c for c in meta["columns"] if c not in ("DateTime", "target_return", "target_direction")]
    # Most-recent rows as ICL context (chronological; capped by --tabfm-context).
    ctx = max(1, min(int(args.tabfm_context), len(tr)))
    X_ctx = tr[keep].iloc[-ctx:].to_numpy(np.float32)
    X_te = te[keep].to_numpy(np.float32)
    y_clf = tr["target_direction"].to_numpy(np.int64)[-ctx:]
    y_reg = tr["target_return"].to_numpy(np.float32)[-ctx:]

    dev = resolve_device_best(args.device)
    dtype = torch.bfloat16 if dev == "cpu" else torch.float16
    amp_on = (not args.no_amp)
    chunk = max(1, int(args.tabfm_chunk))
    t0 = time.time()

    def _chunked_predict(est) -> np.ndarray:
        parts = []
        for s in range(0, len(X_te), chunk):
            parts.append(np.asarray(est.predict(X_te[s:s + chunk])))
            logger.info("TabFM predict rows %d..%d", s, min(s + chunk, len(X_te)))
        return np.concatenate(parts) if parts else np.zeros(0)

    pred_clf: Optional[List[int]] = None
    pred_reg: Optional[List[float]] = None
    notes = []
    try:
        clf_model = v1.load(model_type="classification", device=dev, dtype=dtype)
        est_clf = TabFMClassifier(model=clf_model,
                                  n_estimators=int(args.tabfm_estimators),
                                  use_amp=amp_on,
                                  batch_size=int(args.tabfm_batch_size),
                                  random_state=0)
        est_clf.fit(X_ctx, y_clf)
        pred_clf = np.rint(_chunked_predict(est_clf)).astype(int).tolist()
        notes.append(f"clf ctx={ctx} est={args.tabfm_estimators}")
        del est_clf, clf_model
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        reg_model = v1.load(model_type="regression", device=dev, dtype=dtype)
        est_reg = TabFMRegressor(model=reg_model,
                                 n_estimators=int(args.tabfm_estimators),
                                 use_amp=amp_on,
                                 batch_size=int(args.tabfm_batch_size),
                                 random_state=0)
        est_reg.fit(X_ctx, y_reg)
        pred_reg = np.asarray(_chunked_predict(est_reg), dtype=float).tolist()
        notes.append(f"reg ctx={ctx}")
        del est_reg, reg_model
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        status = "ok"
    except Exception:
        logger.exception("TabFM worker failed")
        status = "failed"
        notes.append("exception; see log")

    result = {
        "status": status,
        "model": f"TabFM ({TABFM_CLS_REPO})",
        "pred_clf": pred_clf,
        "pred_reg": pred_reg,
        "fit_seconds": round(time.time() - t0, 1),
        "n_test": int(len(X_te)),
        "note": "; ".join(notes),
        "amp": {"active": bool(amp_on), "dtype": str(dtype)},
        "device": dev,
    }
    write_json(outdir / "tabfm.json", result)
    logger.info("TabFM worker %s in %.1fs.", status, result["fit_seconds"])
    return result



def worker_tabfm_download(args: argparse.Namespace) -> Dict[str, Any]:
    """Best-effort TabFM weight download (only spawned with --require-tabfm)."""
    outdir = Path(args.outdir)
    t0 = time.time()
    files = ["classification/model.safetensors", "regression/model.safetensors"]
    statuses = {}
    for fn in files:
        if hf_cached_path(TABFM_CLS_REPO, fn):
            statuses[fn] = "cached"
            continue
        path = download_with_retries(TABFM_CLS_REPO, fn, timeout=300, retries=1)
        statuses[fn] = "downloaded" if path else "failed"
    ok = bool(tabfm_preflight().get("ready"))
    result = {"status": "ok" if ok else "failed", "model": "TabFM download",
              "pred_clf": None, "pred_reg": None,
              "fit_seconds": round(time.time() - t0, 1),
              "files": statuses, "ready": ok,
              "note": "weights download attempt"}
    write_json(outdir / "tabfm_download.json", result)
    return result


def run_worker(args: argparse.Namespace) -> int:
    """Dispatch `--worker <name>`; every failure path is logged and returns 1."""
    try:
        if args.worker == "mlp":
            worker_mlp(args)
        elif args.worker == "mitra-clf":
            worker_mitra(args, "classifier")
        elif args.worker == "mitra-reg":
            worker_mitra(args, "regressor")
        elif args.worker == "tabfm":
            worker_tabfm(args)
        elif args.worker == "tabfm-download":
            worker_tabfm_download(args)
        else:
            raise ValueError(f"unknown worker {args.worker}")
        return 0
    except Exception:
        logger.exception("worker %s crashed", args.worker)
        return 1



# ---------------------------------------------------------------------------
# Orchestration: bundle -> guarded workers -> comparison table
# ---------------------------------------------------------------------------
def _bytes_gb(info: Dict[str, Any]) -> str:
    """Human size for HF weight totals; '?' when the Hub doesn't list sizes."""
    total = info.get("total_bytes")
    if total:
        return f"~{float(total) / 1e9:.1f} GB"
    return "size unknown"


def _clean_cli(cli: Sequence[str]) -> List[str]:
    """Strip a stale --worker pair so respawns never double it."""
    out: List[str] = []
    skip = False
    for tok in cli:
        if skip:
            skip = False
            continue
        if tok == "--worker":
            skip = True
            continue
        if tok.startswith("--worker="):
            continue
        out.append(tok)
    return out


def _load_or_fail(outdir: Path, json_name: str, rc: int, tail: str,
                  model: str) -> Dict[str, Any]:
    path = outdir / json_name
    if rc == 0 and path.exists():
        try:
            return read_json(path)
        except Exception as exc:
            return {"status": "failed", "model": model, "note": f"unreadable {json_name}: {exc}"}
    return {"status": "failed", "model": model, "note": f"worker rc={rc}",
            "log_tail": tail[-2000:]}


def _first_pred(results: Dict[str, Any], keys: Sequence[str], field: str):
    for k in keys:
        res = results.get(k) or {}
        v = res.get(field)
        if v is not None:
            return v
    return None


def _combined_status(results: Dict[str, Any], keys: Sequence[str]) -> str:
    sts = [(results.get(k) or {}).get("status", "missing") for k in keys]
    if all(s == "ok" for s in sts):
        return "ok"
    if any(s == "ok" for s in sts):
        return "partial"
    if any(s == "skipped" for s in sts):
        return "skipped"
    return "failed"


def build_comparison(results: Dict[str, Any], y_true_clf: np.ndarray,
                     y_true_reg: np.ndarray, mitra_label: str,
                     train_mean_return: float) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
    """One row per model family on the SAME test split; clf+reg halves are
    merged (Mitra/TabFM produce one head per task).

    Two reference rows come first. Without them the numbers are unreadable: a
    model that predicts the majority class every time scores the same
    `directional_accuracy` as one with real signal, and an over-scaled
    regressor looks "close" to a constant predictor in relative terms.
    """
    maj = int(np.bincount(np.asarray(y_true_clf).astype(int)).max())
    majority_acc = float(maj / len(y_true_clf)) if len(y_true_clf) else 0.0
    const_rmse = float(np.sqrt(np.mean((np.asarray(y_true_reg) -
                                        float(train_mean_return)) ** 2)))

    specs = [
        ("[ref] majority class / const mean", ["mlp"]),
        ("[ref] zero return", ["mlp"]),
        ("MLP baseline (stock-only)", ["mlp"]),
        (mitra_label, ["mitra-clf", "mitra-reg"]),
        ("TabFM (stock+news)", ["tabfm"]),
    ]
    rows: List[Dict[str, Any]] = []
    for name, keys in specs:
        if name.startswith("[ref]"):
            if "majority" in name:
                rows.append({
                    "model": name, "status": "reference",
                    "directional_accuracy": majority_acc, "f1": None,
                    "rmse": const_rmse, "mae": float(np.mean(np.abs(
                        np.asarray(y_true_reg) - float(train_mean_return)))),
                    "n_test": int(len(y_true_clf)),
                    "test_positive_rate": float(np.mean(y_true_clf)) if len(y_true_clf) else 0.0,
                    "fit_seconds": 0.0,
                    "note": f"always predict class 0 ({maj}/{len(y_true_clf)}); "
                            f"always predict train mean {float(train_mean_return):+.6f}"})
            else:
                rows.append({
                    "model": name, "status": "reference",
                    "directional_accuracy": None, "f1": None,
                    "rmse": float(np.sqrt(np.mean(np.asarray(y_true_reg) ** 2))),
                    "mae": float(np.mean(np.abs(np.asarray(y_true_reg)))),
                    "n_test": int(len(y_true_clf)),
                    "test_positive_rate": float(np.mean(y_true_clf)) if len(y_true_clf) else 0.0,
                    "fit_seconds": 0.0,
                    "note": "always predict 0.0% return"})
            continue
        pred_clf = _first_pred(results, keys, "pred_clf")
        pred_reg = _first_pred(results, keys, "pred_reg")
        metrics = compute_metrics(y_true_clf, pred_clf, y_true_reg, pred_reg)
        seconds = round(sum(float((results.get(k) or {}).get("fit_seconds") or 0.0)
                            for k in keys), 1)
        notes = "; ".join(dict.fromkeys(
            str((results.get(k) or {}).get("note"))
            for k in keys if (results.get(k) or {}).get("note")))
        row = {"model": name,
               "status": _combined_status(results, keys),
               **metrics,
               "fit_seconds": seconds,
               "note": notes}
        if metrics["rmse"] is not None:
            row["rmse_vs_const"] = round(1 - metrics["rmse"] / const_rmse, 4) \
                if const_rmse > 0 else None
        if metrics["directional_accuracy"] is not None:
            row["acc_vs_majority"] = round(
                metrics["directional_accuracy"] - majority_acc, 4)
        rows.append(row)
    return pd.DataFrame(rows), rows


def _fmt(value: Any, spec: str = ".4f") -> str:
    if value is None:
        return "-"
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not np.isfinite(num):
        return "-"
    return format(num, spec)


def print_comparison(df: pd.DataFrame) -> None:
    show = pd.DataFrame({
        "model": df["model"],
        "status": df["status"],
        "dir_acc": [_fmt(v) for v in df["directional_accuracy"]],
        "vs_maj": [_fmt(v, "+.4f") for v in df.get("acc_vs_majority", [])],
        "f1": [_fmt(v) for v in df["f1"]],
        "rmse": [_fmt(v, ".6g") for v in df["rmse"]],
        "vs_const": [_fmt(v, "+.1%") for v in df.get("rmse_vs_const", [])],
        "n_test": df["n_test"],
        "fit_s": [_fmt(v, ".1f") for v in df["fit_seconds"]],
    })
    print()
    print("=" * 104)
    print("COMPARISON - identical chronological test split. vs_maj = accuracy minus the")
    print("majority-class rate; vs_const = RMSE skill over a constant predictor.")
    print("=" * 104)
    print(show.to_string(index=False))
    print("=" * 104, flush=True)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parent orchestration: features -> bundle -> guarded workers -> comparison.

    Parent holds no model; every model runs as `train_hf_tabular.py --worker
    <name>` subprocess (RAM isolation, timeout, retry-once, RSS watchdog) and
    reports via a JSON result file in `--outdir`.
    """
    cli = list(sys.argv[1:] if argv is None else argv)
    args = build_arg_parser().parse_args(cli)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                        datefmt="%H:%M:%S")

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    if args.worker:
        return run_worker(args)

    t_start = time.time()
    logger.info("Building feature frame from %s", args.merged)
    feat = build_feature_frame(args.merged)
    tr_i, va_i, te_i = chronological_split(len(feat))
    dump_bundle(outdir, feat, COMBINED_COLS, tr_i, va_i, te_i)
    meta = read_json(outdir / "bundle.json")
    y_true_clf = feat["target_direction"].to_numpy(dtype=float)[te_i].astype(int)
    y_true_reg = feat["target_return"].to_numpy(dtype=float)[te_i]
    logger.info("Chronological split train/valid/test = %d/%d/%d (test positive rate %.3f)",
                meta["train_n"], meta["valid_n"], meta["test_n"],
                float(np.mean(y_true_clf)) if len(y_true_clf) else 0.0)

    mitra_pre = mitra_preflight()
    tabfm_pre = tabfm_preflight()
    logger.info("Weight preflight - Mitra cached=%s, TabFM cached=%s",
                bool(mitra_pre.get("ready")), bool(tabfm_pre.get("ready")))

    cmd_core = _clean_cli(cli)

    def spawn(worker: str, json_names: Sequence[str], timeout_s: int,
              ram_gb: Optional[float] = None) -> Tuple[int, str]:
        for name in json_names:  # never trust a stale result from a previous run
            p = outdir / name
            if p.exists():
                p.unlink()
        cmd = [sys.executable, str(Path(__file__).resolve()), *cmd_core,
               "--worker", worker]
        return run_guarded(cmd, timeout_s, ram_limit_gb=ram_gb, log_name=worker)

    results: Dict[str, Any] = {}

    # (1) Prompt-1 stock-only MLP baseline
    rc, tail = spawn("mlp", ["mlp.json"], MLP_TIMEOUT_S)
    results["mlp"] = _load_or_fail(outdir, "mlp.json", rc, tail, "MLP baseline")

    # (2) Mitra: one head per subprocess (separate ~300 MB weight sets)
    rc, tail = spawn("mitra-clf", ["mitra_classifier.json"], MITRA_TIMEOUT_S,
                     WORKER_RAM_LIMIT_GB)
    results["mitra-clf"] = _load_or_fail(outdir, "mitra_classifier.json", rc, tail,
                                         "Mitra classifier")
    rc, tail = spawn("mitra-reg", ["mitra_regressor.json"], MITRA_TIMEOUT_S,
                     WORKER_RAM_LIMIT_GB)
    results["mitra-reg"] = _load_or_fail(outdir, "mitra_regressor.json", rc, tail,
                                         "Mitra regressor")

    # (3) TabFM: skippable (weights absent) unless --require-tabfm
    if tabfm_pre.get("ready"):
        rc, tail = spawn("tabfm", ["tabfm.json"], TABFM_TIMEOUT_S, WORKER_RAM_LIMIT_GB)
        results["tabfm"] = _load_or_fail(outdir, "tabfm.json", rc, tail, "TabFM")
    elif args.require_tabfm:
        rc, tail = spawn("tabfm-download", ["tabfm_download.json"],
                         TABFM_DOWNLOAD_TIMEOUT_S, None)
        dl = _load_or_fail(outdir, "tabfm_download.json", rc, tail, "TabFM download")
        if dl.get("status") == "ok":
            rc, tail = spawn("tabfm", ["tabfm.json"], TABFM_TIMEOUT_S,
                             WORKER_RAM_LIMIT_GB)
            results["tabfm"] = _load_or_fail(outdir, "tabfm.json", rc, tail, "TabFM")
        else:
            results["tabfm"] = {"status": "failed", "model": "TabFM",
                                "pred_clf": None, "pred_reg": None,
                                "note": "required weights download failed: "
                                        + str(dl.get("note") or dl.get("log_tail", ""))[-300:]}
            write_json(outdir / "tabfm.json", results["tabfm"])
    else:
        results["tabfm"] = {
            "status": "skipped", "model": "TabFM", "pred_clf": None, "pred_reg": None,
            "note": (f"weights absent ({_bytes_gb(tabfm_pre)} expected, link measured "
                     f"~15 KB/s); pass --require-tabfm to force a download"),
        }
        write_json(outdir / "tabfm.json", results["tabfm"])
        logger.warning("TabFM skipped: %s", results["tabfm"]["note"])


    # (4) Comparison on the shared test split
    mitra_label = f"Mitra ({'fine-tuned' if args.mitra_fine_tune else 'zero-shot'})"
    tr_mean = float(feat["target_return"].to_numpy(dtype=float)[tr_i].mean())
    df, rows = build_comparison(results, y_true_clf, y_true_reg, mitra_label, tr_mean)
    print_comparison(df)

    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "runtime_seconds": round(time.time() - t_start, 1),
        "dataset": {
            "path": str(args.merged),
            "rows_after_feature_engineering": int(len(feat)),
            "feature_cols_stock_only": [c for c in STOCK_ONLY_COLS if c in meta["columns"]],
            "feature_cols_combined": [c for c in COMBINED_COLS if c in meta["columns"]],
        },
        "split": {
            "strategy": "chronological 70/15/15",
            "train": int(meta["train_n"]), "valid": int(meta["valid_n"]),
            "test": int(meta["test_n"]),
            "test_positive_rate": float(np.mean(y_true_clf)) if len(y_true_clf) else 0.0,
        },
        "config": {
            "device_pref": args.device, "epochs": args.epochs,
            "batch_size": args.batch_size, "num_workers": args.num_workers,
            "no_amp": bool(args.no_amp),
            "mitra_fine_tune": bool(args.mitra_fine_tune),
            "mitra_max_mem_ratio": float(args.mitra_max_mem_ratio),
            "tabfm_estimators": int(args.tabfm_estimators),
            "tabfm_chunk": int(args.tabfm_chunk), "tabfm_context": int(args.tabfm_context),
        },
        "preflight": {"mitra": mitra_pre, "tabfm": tabfm_pre},
        "models": rows,
        "raw": {k: {kk: vv for kk, vv in (v or {}).items()
                    if kk not in ("pred_clf", "pred_reg")}
                for k, v in results.items()},
    }
    write_json(outdir / "comparison.json", payload)
    df.to_csv(outdir / "comparison.csv", index=False)
    logger.info("Wrote %s and %s", outdir / "comparison.json", outdir / "comparison.csv")

    bad = [r["model"] for r in rows
           if r["status"] in ("failed", "partial")]
    if bad:
        logger.warning("Models not fully successful: %s", ", ".join(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())


