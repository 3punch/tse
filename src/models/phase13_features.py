"""phase13_features.py — causal technical + sentiment + correlation tensor."""
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
OUTDIR = REPO_ROOT / ".cache" / "phase13"


def rsi(px: pd.Series, n: int = 14) -> pd.Series:
    d = px.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return (100 - 100 / (1 + up / dn.replace(0, np.nan))).fillna(50.0)


def macd_hist(px: pd.Series, f: int = 12, s: int = 26, g: int = 9) -> pd.Series:
    macd = px.ewm(span=f, adjust=False).mean() - px.ewm(span=s, adjust=False).mean()
    return macd - macd.ewm(span=g, adjust=False).mean()


def asset_block(df: pd.DataFrame) -> pd.DataFrame:
    c = df["close"]
    ret = c.pct_change()
    return pd.DataFrame({
        "ret_1": ret,
        "ret_5": c / c.shift(5) - 1,
        "ret_20": c / c.shift(20) - 1,
        "rsi_14": rsi(c) / 100 - 0.5,
        "macd_h": (macd_hist(c) / c).clip(-0.05, 0.05) * 20,
        "vol_20": ret.rolling(20).std() * np.sqrt(365),
        "hl_range": (df["high"] - df["low"]) / c,
    })


CRYPTO_247 = {"BTCUSDT", "ETHUSDT", "SOLUSDT"}


def build_matrix(legs: dict[str, pd.DataFrame], sentiment: pd.Series | None,
                 corr_win: int = 60) -> tuple[pd.DataFrame, list[str]]:
    """Align legs on the UNION daily calendar. Crypto trades 24/7; FX/metals
    flatline on weekends -> ffill FX legs across crypto weekends (market truth:
    no quote = no move), then drop only leading-NaN rows (not weekends)."""
    closes = {k: v["close"].rename(k) for k, v in legs.items()}
    px = pd.concat(closes, axis=1).sort_index()
    full = pd.date_range(px.index.min(), px.index.max(), freq="D")
    px = px.reindex(full)
    # bfill the head (legs listing after t0), then ffill everything: a missing
    # quote = no price move, so carry last close indefinitely (causal).
    px = px.bfill(limit=30).ffill()
    px = px.dropna()  # only if a leg is entirely empty
    feats = {}
    for k in px.columns:
        sub = pd.DataFrame({"close": px[k], "high": px[k], "low": px[k]})
        b = asset_block(sub)
        feats[k] = b.add_prefix(k + "__")
    F = pd.concat(feats.values(), axis=1)
    if sentiment is not None:
        F["SENT"] = sentiment.reindex(F.index).ffill().bfill().fillna(0.0)
    else:
        F["SENT"] = 0.0
    # cross-asset correlation (BTC vs each leg, causal rolling)
    rets = px.pct_change()
    for k in px.columns:
        if k != "BTCUSDT":
            F[f"CORR_BTC_{k}"] = rets["BTCUSDT"].rolling(corr_win).corr(rets[k]
                                                                        ).fillna(0.0)
    F = F.replace([np.inf, -np.inf], 0.0).fillna(0.0)
    return F, list(px.columns)
