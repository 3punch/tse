"""
baseline_stock_only.py
----------------------
Stock prediction model using ONLY 5-minute candle parquet files.
Base Directory: ~/Desktop/TSE_Project/
Data Path: ~/Desktop/TSE_Project/final_5min/*.parquet
"""

import os
import sys
import glob
import logging
from typing import Tuple, List, Dict, Any

import duckdb
import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    mean_squared_error,
    mean_absolute_error,
    r2_score,
    confusion_matrix
)
import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger("StockBaseline")


class StockDataset(Dataset):
    """PyTorch Dataset for memory-efficient loading of features and targets."""

    def __init__(self, features: np.ndarray, y_clf: np.ndarray, y_reg: np.ndarray):
        self.features = torch.tensor(features, dtype=torch.float32)
        self.y_clf = torch.tensor(y_clf, dtype=torch.float32).unsqueeze(1)
        self.y_reg = torch.tensor(y_reg, dtype=torch.float32).unsqueeze(1)

    def __len__(self) -> int:
        return len(self.features)

    def __getitem__(self, idx: int) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        return self.features[idx], self.y_clf[idx], self.y_reg[idx]


class StockMultiTaskMLP(nn.Module):
    """
    Multi-task PyTorch baseline MLP.
    Shared representation with dual heads for:
      1. Binary Classification: Next 5-min direction (Up=1 / Down=0)
      2. Continuous Regression: Next 5-min return percentage
    """

    def __init__(self, input_dim: int, hidden_dim: int = 64, dropout_rate: float = 0.2):
        super().__init__()
        self.shared_backbone = nn.Sequential(
            nn.Linear(input_dim, hidden_dim),
            nn.BatchNorm1d(hidden_dim),
            nn.ReLU(),
            nn.Dropout(dropout_rate),
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.BatchNorm1d(hidden_dim // 2),
            nn.ReLU(),
            nn.Dropout(dropout_rate),
        )
        self.clf_head = nn.Sequential(
            nn.Linear(hidden_dim // 2, 16),
            nn.ReLU(),
            nn.Linear(16, 1)
        )
        self.reg_head = nn.Sequential(
            nn.Linear(hidden_dim // 2, 16),
            nn.ReLU(),
            nn.Linear(16, 1)
        )

    def forward(self, x: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor]:
        feat = self.shared_backbone(x)
        clf_logits = self.clf_head(feat)
        reg_pred = self.reg_head(feat)
        return clf_logits, reg_pred


def load_raw_candles_with_duckdb(parquet_dir: str) -> pd.DataFrame:
    """
    Load and verify stock parquet files inside parquet_dir using DuckDB.
    """
    parquet_path_pattern = os.path.join(parquet_dir, "*.parquet").replace("\\", "/")
    logger.info(f"Connecting to DuckDB and scanning parquet files: {parquet_path_pattern}")

    con = duckdb.connect()
    summary = con.execute(f"""
        SELECT 
            COUNT(*) as total_rows,
            COUNT(DISTINCT Symbol) as num_symbols,
            MIN(DateTime) as min_timestamp,
            MAX(DateTime) as max_timestamp
        FROM read_parquet('{parquet_path_pattern}')
    """).df()
    logger.info(f"DuckDB Inspection: {summary.to_dict(orient='records')[0]}")

    query = f"""
        SELECT 
            DateTime,
            Symbol,
            CAST(Open AS DOUBLE) AS Open,
            CAST(High AS DOUBLE) AS High,
            CAST(Low AS DOUBLE) AS Low,
            CAST(Close AS DOUBLE) AS Close,
            CAST(Volume AS DOUBLE) AS Volume,
            CAST(TradeCount AS DOUBLE) AS TradeCount
        FROM read_parquet('{parquet_path_pattern}')
        WHERE Close IS NOT NULL AND Close > 0
        ORDER BY Symbol, DateTime
    """
    df = con.execute(query).df()
    logger.info(f"Successfully loaded {len(df):,} records across {df['Symbol'].nunique()} symbols.")
    return df


def compute_technical_indicators_per_symbol(df: pd.DataFrame) -> pd.DataFrame:
    """
    Compute key technical features and target variables per symbol.
    """
    logger.info("Computing technical features (Returns, SMA/EMA, RSI, MACD, Bollinger Bands, Volume changes)...")
    processed_dfs: List[pd.DataFrame] = []

    for symbol, group in df.groupby("Symbol", sort=False):
        group = group.sort_values("DateTime").copy()

        close = group["Close"]
        volume = group["Volume"]

        # 1. Log Returns
        group["log_return"] = np.log(close / close.shift(1))

        # 2. Moving Averages
        group["sma_12"] = close.rolling(window=12).mean()
        group["sma_26"] = close.rolling(window=26).mean()
        group["ema_12"] = close.ewm(span=12, adjust=False).mean()
        group["ema_26"] = close.ewm(span=26, adjust=False).mean()

        group["dist_sma_12"] = (close - group["sma_12"]) / group["sma_12"]
        group["dist_sma_26"] = (close - group["sma_26"]) / group["sma_26"]
        group["dist_ema_12"] = (close - group["ema_12"]) / group["ema_12"]
        group["dist_ema_26"] = (close - group["ema_26"]) / group["ema_26"]

        # 3. RSI (14 periods)
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
        rs = avg_gain / (avg_loss + 1e-10)
        group["rsi_14"] = 100 - (100 / (1 + rs))

        # 4. MACD (12, 26, 9)
        macd_line = group["ema_12"] - group["ema_26"]
        signal_line = macd_line.ewm(span=9, adjust=False).mean()
        macd_hist = macd_line - signal_line
        group["macd_line"] = macd_line / close
        group["macd_signal"] = signal_line / close
        group["macd_hist"] = macd_hist / close

        # 5. Bollinger Bands (20 periods, 2 std)
        bb_middle = close.rolling(window=20).mean()
        bb_std = close.rolling(window=20).std()
        bb_upper = bb_middle + (2.0 * bb_std)
        bb_lower = bb_middle - (2.0 * bb_std)
        group["bb_pct_b"] = (close - bb_lower) / (bb_upper - bb_lower + 1e-10)
        group["bb_width"] = (bb_upper - bb_lower) / bb_middle

        # 6. Volume Changes and Volatility
        group["volume_log_change"] = np.log((volume + 1.0) / (volume.shift(1) + 1.0))
        group["volatility_20"] = group["log_return"].rolling(window=20).std()
        group["hl_spread"] = (group["High"] - group["Low"]) / close

        # 7. Targets (Next 5-minute candle)
        next_close = close.shift(-1)
        group["target_return"] = (next_close - close) / close
        group["target_direction"] = (next_close > close).astype(float)

        # Drop NaNs created by rolling windows & forward shift
        group = group.dropna().copy()
        processed_dfs.append(group)

    full_df = pd.concat(processed_dfs, ignore_index=True)
    logger.info(f"Feature computation completed. Valid samples: {len(full_df):,}")
    return full_df



def train_eval_pipeline(
    parquet_dir: str,
    batch_size: int = 32,
    epochs: int = 5,
    sample_limit: int = None,
    device: str = "cpu"
) -> Dict[str, Any]:
    """
    Executes the entire end-to-end training and evaluation pipeline.
    """
    # 1. Load Data
    raw_df = load_raw_candles_with_duckdb(parquet_dir)

    # 2. Engineer Features
    df = compute_technical_indicators_per_symbol(raw_df)

    # 3. Chronological Split across full dataset to prevent lookahead bias
    logger.info("Sorting chronologically by DateTime to prevent lookahead bias...")
    df = df.sort_values("DateTime").reset_index(drop=True)

    if sample_limit and len(df) > sample_limit:
        logger.info(f"Quick test mode: slicing latest {sample_limit:,} rows for rapid verification.")
        df = df.iloc[-sample_limit:].reset_index(drop=True)

    feature_cols = [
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
        "hl_spread"
    ]
    logger.info(f"Features ({len(feature_cols)}): {feature_cols}")

    total_samples = len(df)
    train_end = int(0.70 * total_samples)
    val_end = int(0.85 * total_samples)

    train_df = df.iloc[:train_end]
    val_df = df.iloc[train_end:val_end]
    test_df = df.iloc[val_end:]

    logger.info(
        f"Chronological Split: "
        f"Train={len(train_df):,} ({train_df['DateTime'].min()} -> {train_df['DateTime'].max()}), "
        f"Val={len(val_df):,} ({val_df['DateTime'].min()} -> {val_df['DateTime'].max()}), "
        f"Test={len(test_df):,} ({test_df['DateTime'].min()} -> {test_df['DateTime'].max()})"
    )

    # 4. Feature Scaling (fit ONLY on train set to prevent leakage)
    scaler = StandardScaler()
    X_train = scaler.fit_transform(train_df[feature_cols].values)
    X_val = scaler.transform(val_df[feature_cols].values)
    X_test = scaler.transform(test_df[feature_cols].values)

    y_train_clf = train_df["target_direction"].values
    y_val_clf = val_df["target_direction"].values
    y_test_clf = test_df["target_direction"].values

    y_train_reg = train_df["target_return"].values
    y_val_reg = val_df["target_return"].values
    y_test_reg = test_df["target_return"].values

    # 5. DataLoaders with low memory footprint (batch_size=32)
    train_dataset = StockDataset(X_train, y_train_clf, y_train_reg)
    val_dataset = StockDataset(X_val, y_val_clf, y_val_reg)
    test_dataset = StockDataset(X_test, y_test_clf, y_test_reg)

    train_loader = DataLoader(train_dataset, batch_size=batch_size, shuffle=True)
    val_loader = DataLoader(val_dataset, batch_size=batch_size, shuffle=False)
    test_loader = DataLoader(test_dataset, batch_size=batch_size, shuffle=False)

    logger.info(f"PyTorch DataLoaders built with batch_size={batch_size}. Train batches: {len(train_loader):,}")

    # 6. Model, Optimizer, Loss functions
    torch_device = torch.device(device)
    model = StockMultiTaskMLP(input_dim=len(feature_cols), hidden_dim=64, dropout_rate=0.2).to(torch_device)

    criterion_clf = nn.BCEWithLogitsLoss()
    criterion_reg = nn.MSELoss()
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)

    # 7. Training Loop
    logger.info("Starting model training...")
    best_val_loss = float("inf")
    best_model_state = None

    for epoch in range(1, epochs + 1):
        model.train()
        running_loss = 0.0
        running_clf_loss = 0.0
        running_reg_loss = 0.0
        batches = 0

        for x_b, y_clf_b, y_reg_b in train_loader:
            x_b = x_b.to(torch_device)
            y_clf_b = y_clf_b.to(torch_device)
            y_reg_b = y_reg_b.to(torch_device)

            optimizer.zero_grad()
            clf_logits, reg_preds = model(x_b)

            loss_clf = criterion_clf(clf_logits, y_clf_b)
            loss_reg = criterion_reg(reg_preds, y_reg_b)
            loss = loss_clf + (100.0 * loss_reg)

            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
            optimizer.step()

            running_loss += loss.item()
            running_clf_loss += loss_clf.item()
            running_reg_loss += loss_reg.item()
            batches += 1

        # Validation phase
        model.eval()
        val_loss = 0.0
        val_batches = 0
        with torch.no_grad():
            for x_b, y_clf_b, y_reg_b in val_loader:
                x_b = x_b.to(torch_device)
                y_clf_b = y_clf_b.to(torch_device)
                y_reg_b = y_reg_b.to(torch_device)

                clf_logits, reg_preds = model(x_b)
                v_clf = criterion_clf(clf_logits, y_clf_b)
                v_reg = criterion_reg(reg_preds, y_reg_b)
                v_total = v_clf + (100.0 * v_reg)

                val_loss += v_total.item()
                val_batches += 1

        avg_train_loss = running_loss / max(batches, 1)
        avg_val_loss = val_loss / max(val_batches, 1)

        logger.info(
            f"Epoch [{epoch}/{epochs}] - "
            f"Train Loss: {avg_train_loss:.5f} (clf: {running_clf_loss/batches:.4f}, reg: {running_reg_loss/batches:.6f}) | "
            f"Val Loss: {avg_val_loss:.5f}"
        )

        if avg_val_loss < best_val_loss:
            best_val_loss = avg_val_loss
            best_model_state = model.state_dict().copy()

    if best_model_state is not None:
        model.load_state_dict(best_model_state)


    # 8. Evaluation on Test Set
    logger.info("Evaluating on Test Set...")
    model.eval()
    all_clf_probs: List[float] = []
    all_clf_preds: List[int] = []
    all_reg_preds: List[float] = []

    with torch.no_grad():
        for x_b, _, _ in test_loader:
            x_b = x_b.to(torch_device)
            clf_logits, reg_preds = model(x_b)
            probs = torch.sigmoid(clf_logits).cpu().numpy().flatten()
            all_clf_probs.extend(probs)
            all_clf_preds.extend((probs >= 0.5).astype(int))
            all_reg_preds.extend(reg_preds.cpu().numpy().flatten())

    all_clf_preds = np.array(all_clf_preds)
    all_reg_preds = np.array(all_reg_preds)

    # Metrics
    test_accuracy = accuracy_score(y_test_clf, all_clf_preds)
    test_precision = precision_score(y_test_clf, all_clf_preds, zero_division=0)
    test_recall = recall_score(y_test_clf, all_clf_preds, zero_division=0)
    test_f1 = f1_score(y_test_clf, all_clf_preds, zero_division=0)
    cm = confusion_matrix(y_test_clf, all_clf_preds)

    test_rmse = float(np.sqrt(mean_squared_error(y_test_reg, all_reg_preds)))
    test_mae = float(mean_absolute_error(y_test_reg, all_reg_preds))
    test_r2 = float(r2_score(y_test_reg, all_reg_preds))

    metrics_report = {
        "classification": {
            "accuracy": float(test_accuracy),
            "precision": float(test_precision),
            "recall": float(test_recall),
            "f1_score": float(test_f1),
            "confusion_matrix": cm.tolist()
        },
        "regression": {
            "rmse": test_rmse,
            "mae": test_mae,
            "r2_score": test_r2
        },
        "sample_counts": {
            "train": len(train_df),
            "val": len(val_df),
            "test": len(test_df)
        }
    }

    # Print Formatted Final Report
    print("\n" + "=" * 65)
    print("           STOCK PREDICTION BASELINE TEST REPORT")
    print("=" * 65)
    print(f"Data Distribution : Train={len(train_df):,} | Val={len(val_df):,} | Test={len(test_df):,}")
    print(f"Batch Size        : {batch_size}")
    print("-" * 65)
    print("CLASSIFICATION METRICS (Next 5-Min Price Direction):")
    print(f"  • Accuracy      : {test_accuracy * 100:.2f}%")
    print(f"  • Precision     : {test_precision * 100:.2f}%")
    print(f"  • Recall        : {test_recall * 100:.2f}%")
    print(f"  • F1-Score      : {test_f1 * 100:.2f}%")
    print(f"  • Confusion Matrix:\n{cm}")
    print("-" * 65)
    print("REGRESSION METRICS (Next 5-Min Candle Return %):")
    print(f"  • RMSE          : {test_rmse:.6f}")
    print(f"  • MAE           : {test_mae:.6f}")
    print(f"  • R² Score      : {test_r2:.6f}")
    print("=" * 65 + "\n")

    return metrics_report


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="TSE Stock-Only Prediction Baseline")
    parser.add_argument(
        "--data-dir",
        type=str,
        default=r"C:\Users\goatt\OneDrive\Desktop\tse_project\final_5min",
        help="Path to final_5min parquet directory"
    )
    parser.add_argument("--batch-size", type=int, default=32, help="PyTorch DataLoader batch size")
    parser.add_argument("--epochs", type=int, default=3, help="Training epochs")
    parser.add_argument("--sample-limit", type=int, default=None, help="Optional row cap for quick testing")
    parser.add_argument("--quick-test", action="store_true", help="Run quick sanity test on recent subset")
    args = parser.parse_args()

    cap = 50000 if args.quick_test else args.sample_limit

    train_eval_pipeline(
        parquet_dir=args.data_dir,
        batch_size=args.batch_size,
        epochs=args.epochs,
        sample_limit=cap,
        device="cuda" if torch.cuda.is_available() else "cpu"
    )

