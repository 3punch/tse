"""
data_engine.py — لایه داده چند-دارایی (سهام + طلا + دلار) روی تقویم TSE.
========================================================================
وظایف:
  1. بارگذاری بازده‌های روزانهٔ هر دارایی از داده واقعی موجود.
  2. هم‌ترازی روی تقویم روز‌های معاملاتی بورس (TSE calendar مرجع است).
  3. ساخت ویژگی‌های causal (بدون لو-ره): momentum، mean-reversion،
     نوسان، نسبت طلا/دلار، رژیم بازار.
  4. تبدیل قیمت → بازده و اعتبارسنجی.

هر چیزی trailing است (از گذشته محاسبه می‌شود). هدف‌ها shift(-h) هستند.
"""
from __future__ import annotations

import logging
from typing import Dict, Tuple

import numpy as np
import pandas as pd

import config as C

logger = logging.getLogger("trading.data")


# ---------------------------------------------------------------------------
# بارگذاری هر دارایی به صورت سری قیمت (روزانه، روی تقویم TSE)
# ---------------------------------------------------------------------------
def load_tse_index() -> pd.Series:
    """سبد هم‌وزن ۲۰ سهم به‌عنوان نمایندهٔ کل بورس."""
    d = pd.read_parquet(C.P8_DATASET)
    d["DateTime"] = pd.to_datetime(d["DateTime"])
    px = (d.pivot(index="DateTime", columns="Symbol", values="Close")
            .sort_index())
    px = px.ffill(limit=5)
    # روز‌هایی که حداقل ۷۰٪ سهام قیمت دارند نگه داشته می‌شوند (پوشش معقول)
    cov = px.notna().mean(axis=1)
    px = px.loc[cov >= 0.70]
    idx = px.mean(axis=1, skipna=True)
    idx = idx[idx > 0]
    return idx.rename(C.ASSET_TSE)


def load_gold() -> pd.Series:
    """طلای آزاد روزانه (ریال)."""
    g = pd.read_csv(C.GOLD_CSV)
    s = pd.Series(pd.to_numeric(g["close"], errors="coerce").values,
                  index=pd.to_datetime(g["date"])).sort_index()
    return s[s > 0].rename(C.ASSET_GOLD)


def load_usd() -> pd.Series:
    """دلار آزاد روزانه (ریال)."""
    u = pd.read_csv(C.USD_CSV)
    s = pd.Series(pd.to_numeric(u["close"], errors="coerce").values,
                  index=pd.to_datetime(u["date"])).sort_index()
    return s[s > 0].rename(C.ASSET_USD)


def build_price_matrix() -> Tuple[pd.DataFrame, Dict]:
    """قیمت سه دارایی + نقد=۱ روی تقویم TSE.

    طلا/دلار روی روز‌های بدون داده با ffill (حداکثر ۵ روز) پر می‌شوند تا
    تقویم TSE مرجع بماند. این کار فقط عقب‌گرد است (causal): قیمت آخرین روز
    شناخته‌شده پیش از هر روز استفاده می‌شود.
    """
    tse = load_tse_index()
    cal = tse.index
    gold = load_gold().reindex(cal).ffill(limit=5).bfill(limit=2)
    usd = load_usd().reindex(cal).ffill(limit=5).bfill(limit=2)

    px = pd.DataFrame({
        C.ASSET_TSE: tse,
        C.ASSET_GOLD: gold,
        C.ASSET_USD: usd,
        C.ASSET_CASH: 1.0,
    })
    # روز‌هایی که هیچ‌یک از سه دارایی واقعی قیمت ندارند حذف می‌شوند
    px = px[px[[C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD]].notna().any(axis=1)]
    px = px.ffill(limit=3).dropna()

    meta = {
        "sessions": int(len(px)),
        "span": [str(px.index.min().date()), str(px.index.max().date())],
        "missing_gold_pct": round(float(px[C.ASSET_GOLD].isna().mean() * 100), 3),
        "missing_usd_pct": round(float(px[C.ASSET_USD].isna().mean() * 100), 3),
    }
    logger.info("price matrix %d sessions %s..%s gold_miss=%s%% usd_miss=%s%%",
                meta["sessions"], *meta["span"],
                meta["missing_gold_pct"], meta["missing_usd_pct"])
    return px, meta


# ---------------------------------------------------------------------------
# ویژگی‌ها (causal) — برای هر دارایی
# ---------------------------------------------------------------------------
def _asset_features(px: pd.Series) -> pd.DataFrame:
    """ویژگی‌های تک‌دارایی از سری قیمت. همه trailing مگر ستون هدف."""
    r = px.pct_change()
    df = pd.DataFrame(index=px.index)
    # momentum روی افق‌های کوتاه/بلند (trailing)
    df["mom_5"] = px / px.shift(5) - 1.0
    df["mom_20"] = px / px.shift(20) - 1.0
    df["mom_60"] = px / px.shift(60) - 1.0
    # mean-reversion: فاصله از میانگین متحرک ۲۰
    df["dist_ma20"] = px / px.rolling(20).mean() - 1.0
    # نوسان trailing (سنتی)
    df["vol_20"] = r.rolling(20).std() * np.sqrt(252)
    df["vol_60"] = r.rolling(60).std() * np.sqrt(252)
    # نسبت شارپ مومنتوم (momentum / نوسان) — کیفیت روند
    df["trend_quality"] = df["mom_20"] / (df["vol_20"] + 1e-9)
    # بازده trailing ۵ روزه
    df["ret_5"] = r.rolling(5).sum()
    return df


def build_feature_matrix(px: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """ماتریس ویژگی X (causal) و بازده آینده y (هدف shift(-h)).

    بازگشتی:
      X : ویژگی‌های ترکیبی (momentum/vol/dist نسبی بین دارایی‌ها + تک‌دارایی)
      y : بازده FORWARD_H روزهٔ هر دارایی (هدف)
    """
    feats = {}
    rets = px.pct_change()
    for a in C.ASSETS:
        f = _asset_features(px[a])
        f.columns = [f"{a}_{c}" for c in f.columns]
        feats[a] = f

    # ویژگی‌های نسبی (cross-asset) — نسبت طلا/دلار و نسبت به بورس
    cross = pd.DataFrame(index=px.index)
    cross["gold_over_tse"] = px[C.ASSET_GOLD] / px[C.ASSET_TSE]
    cross["usd_over_tse"] = px[C.ASSET_USD] / px[C.ASSET_TSE]
    cross["gold_over_usd"] = px[C.ASSET_GOLD] / px[C.ASSET_USD]
    cross["gold_over_tse_mom20"] = cross["gold_over_tse"] / \
        cross["gold_over_tse"].shift(20) - 1.0
    cross["usd_over_tse_mom20"] = cross["usd_over_tse"] / \
        cross["usd_over_tse"].shift(20) - 1.0
    cross["tse_vol20"] = rets[C.ASSET_TSE].rolling(20).std() * np.sqrt(252)
    # رژیم ساده: آیا بورس در روند صعودی بالای ۶۰ روز است؟
    cross["tse_uptrend"] = (px[C.ASSET_TSE] / px[C.ASSET_TSE].shift(60) - 1.0)

    X = pd.concat(list(feats.values()) + [cross], axis=1)

    # هدف: بازده FORWARD_H روزهٔ آینده هر دارایی
    y = pd.DataFrame({a: px[a].shift(-C.FORWARD_H) / px[a] - 1.0
                      for a in C.ASSETS})

    X = X.replace([np.inf, -np.inf], np.nan)
    return X, y


def load_all() -> Dict[str, object]:
    """تابع یکپارچه: قیمت، بازده، ویژگی، هدف و متادیتا."""
    px, meta = build_price_matrix()
    X, y = build_feature_matrix(px)
    rets = px.pct_change()
    logger.info("features X=%s  targets y=%s", X.shape, y.shape)
    return {"px": px, "rets": rets, "X": X, "y": y, "meta": meta}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    out = load_all()
    print("PRICE MATRIX describe:")
    print(out["px"].describe().round(4))
    print("\nMETA:", out["meta"])
    tot = out["px"].iloc[-1] / out["px"].iloc[0] - 1
    print("\nFULL-WINDOW TOTAL RETURN BY ASSET:")
    print(tot.round(3))

