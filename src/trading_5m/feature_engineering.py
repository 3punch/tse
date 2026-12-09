"""
feature_engineering.py — ویژگی‌سازی因ّی (causal) برای سیستم ۵-دقیقه‌ای.
=======================================================================
ویژگی‌ها فقط از دادهٔ قبل یا برابر t ساخته می‌شوند (بدون لو-ره).
هدف: بازده FORWARD_H_BARهای آینده هر دارایی.

دسته‌بندی ویژگی‌ها:
  A. تک-سهمی (per-stock): بازده، نوسان، مومنتوم، RSI، حجم، فاصله از سقف/کف قیمت.
  B. بین-سهمی (cross-sectional): رتبه مومنتوم، قدرت نسبی در برابر سبد هم‌وزن.
  C. Macro: بازده طلا/دلار، نسبت طلا/بورس، نوسان بازار.
  D. خبری (sentiment): میانگین احساس، تعداد خبر،鲄د ({news_minutes_since}).

خروجی: (X, y) matrices برای model_training.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

import config_5m as C

logger = logging.getLogger("trading_5m.features")

# ---------------------------------------------------------------------------
# کمک‌افزار‌های indicators (تمامی‌ها trailing)
# ---------------------------------------------------------------------------
def _rsi(close: pd.Series, window: int = 14) -> pd.Series:
    """RSI trailed ( Wilder smoothingApproximation )."""
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / window, min_periods=window).mean()
    avg_loss = loss.ewm(alpha=1 / window, min_periods=window).mean()
    rs = avg_gain / (avg_loss + 1e-9)
    return 100 - (100 / (1 + rs))


def _atr(high: pd.Series, low: pd.Series, close: pd.Series, window: int = 14) -> pd.Series:
    """Average True Range trailed."""
    prev_close = close.shift(1)
    tr = pd.concat([
        (high - low).abs(),
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / window, min_periods=window).mean()

# ---------------------------------------------------------------------------
# ویژگی‌های تک-سهمی (A)
# ---------------------------------------------------------------------------
def _per_stock_features(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """ویژگی‌های related به یک سهم از بازده ۵-دقیقه‌ای و قیمت."""
    close = df["Close"]
    high = df["High"]
    low = df["Low"]
    vol = df["Volume"]
    ret = df["ret_5m"]

    feat = pd.DataFrame(index=df.index)
    feat["symbol"] = symbol

    # بازده روی افق‌های مختلف (trailing)
    for h in [1, 3, 12, 60, 240]:  # ۵m, ۱۵m, ۱h, ۵h, ۲۰h
        feat[f"ret_{h}"] = close / close.shift(h) - 1.0

    # نوسان rolling
    for w in [20, 60, 240]:
        feat[f"vol_{w}"] = ret.rolling(w).std() * np.sqrt(252 * 78)  # سالانه‌سازی

    # مومنتوم returns-adjusted (بازده ÷ نوسان)
    feat["mom_vol_adj_60"] = feat["ret_60"] / (feat["vol_60"] + 1e-9)
    feat["mom_vol_adj_240"] = feat["ret_240"] / (feat["vol_240"] + 1e-9)

    # RSI و ATR (mean-reversion / overbought-oversold)
    feat["rsi_14"] = _rsi(close, 14)
    feat["atr_14"] = _atr(high, low, close, 14) / close  # ATR normalized

    # فاصله از میانگین متحرک (mean-reversion)
    feat["dist_ma20"] = close / close.rolling(20).mean() - 1.0
    feat["dist_ma60"] = close / close.rolling(60).mean() - 1.0

    # حجم نسبی (حجم فعلی ÷ میانگین حجم ۶۰ بار)
    feat["vol_rel_60"] = vol / (vol.rolling(60).mean() + 1e-9)

    # تگ قیمت‌محدود (Damaneh Nosan) — قابل معامله بودن
    feat["is_up_limit"] = df["is_up_limit"].astype(float)
    feat["is_down_limit"] = df["is_down_limit"].astype(float)

    # فاصله از سقف/کف روزانه ( approximations )
    feat["dist_to_high"] = (high - close) / (close + 1e-9)
    feat["dist_to_low"] = (close - low) / (close + 1e-9)

    # ------------------------------------------------------------------
    # فاز ۲ — Smart-Money / میکروساختار (پروکسی از OHLCV؛ TSE دادهٔ
    # سفارش‌بنیادی ندارد → تهاجم خریدار از موقعیت close در دامنهٔ بار)
    # ------------------------------------------------------------------
    rng_hl = (high - low).abs().replace(0.0, np.nan)
    buy_share = (((close - low) - (high - close)) / rng_hl).clip(0.0, 1.0).fillna(0.5)
    buy_vol = vol * buy_share
    sell_vol = vol - buy_vol
    trade_val = buy_vol * close                    # ارزش معاملات خرید (ریال)

    # ۱) قدرت خریدار/فروشنده (سرانه خرید به فروش، پنجرهٔ ۱ ساعته)
    feat["buy_pressure_12"] = buy_vol.rolling(12).sum() / (vol.rolling(12).sum() + 1e-9)
    feat["buyer_seller_ratio"] = buy_vol.rolling(12).sum() / (sell_vol.rolling(12).sum() + 1e-9)

    # ۲) ورود/خروج پول حقیقی در پنجره‌های ۵ و ۱۵ دقیقه و ۱ ساعت (نرمال‌شده [-1,1])
    for w in (C.FLOW_WINDOW_FAST, C.FLOW_WINDOW_SLOW, C.FLOW_WINDOW_HOUR):
        net = ((buy_vol - sell_vol) * close).rolling(w).sum()
        tot = (vol * close).rolling(w).sum()
        feat[f"net_flow_{w}"] = net / (tot + 1e-9)
    # مبلغ ورودی پول (ریال) — اسکیل با درخت مشکلی ندارد
    feat["real_inflow_3"] = trade_val.rolling(C.FLOW_WINDOW_SLOW).sum()
    feat["real_inflow_12"] = trade_val.rolling(C.FLOW_WINDOW_HOUR).sum()

    # ۳) دینامیک صف (پروکسی عدم‌تعادل سفارش انباشته نسبت به گردش ≈ ۱ جلسه)
    imb = (buy_vol - sell_vol).rolling(C.QUEUE_WINDOW_BARS).sum()
    feat["queue_pressure_240"] = imb / ((buy_vol + sell_vol).rolling(C.QUEUE_WINDOW_BARS).sum() + 1e-9)

    # ۴) نقدشوندگی: ارزش معاملات (ریال) در پنجرهٔ ۴ جلسه — مبنای فیلتر رتبه‌بندی
    feat["turnover_value_312"] = (close * vol).rolling(C.LIQUIDITY_LOOKBACK_BARS).sum()

    # ستون‌ها را با symbol prefix
    feat.columns = [f"{symbol}_{c}" if c != "symbol" else c for c in feat.columns]
    return feat

# ---------------------------------------------------------------------------
# ویژگی‌های بین-سهمی (B) — رنک و قدرت نسبی
# ---------------------------------------------------------------------------
def _cross_sectional_features(px: pd.DataFrame, ret: pd.DataFrame,
                              symbols: List[str]) -> pd.DataFrame:
    """ویژگی‌های cross-sectional: رنک مومنتوم و قدرت نسبی در برابر سبد هم‌وزن."""
    feat = pd.DataFrame(index=px.index)

    # سبد هم‌وزن TSE (esanally equal-weight index)
    ew_index = px[symbols].mean(axis=1)
    ew_ret = ew_index.pct_change()
    feat["tse_ew_ret_60"] = ew_index / ew_index.shift(60) - 1.0
    feat["tse_ew_vol_60"] = ew_ret.rolling(60).std() * np.sqrt(252 * 78)

    for sym in symbols:
        s_ret = ret[sym]
        # relative momentum vs index (same horizon)
        feat[f"{sym}_rel_mom_60"] = (1 + s_ret.rolling(60).sum()) / \
                                     (1 + ew_ret.rolling(60).sum()) - 1.0
        # relative strength: close vs index close ratio
        feat[f"{sym}_rel_strength"] = px[sym] / ew_index
        feat[f"{sym}_rel_strength_mom20"] = feat[f"{sym}_rel_strength"] / \
                                            feat[f"{sym}_rel_strength"].shift(20) - 1.0

        # رنک مومنتوم بین همه سهم‌ها (cross-sectional z-score)
        all_mom = ret[symbols].rolling(60).sum()
        mom_z = (all_mom[sym] - all_mom.mean(axis=1)) / (all_mom.std(axis=1) + 1e-9)
        feat[f"{sym}_mom_zscore"] = mom_z

    return feat


# ---------------------------------------------------------------------------
# ویژگی‌های macro (C) — طلا، دلار
# ---------------------------------------------------------------------------
def _macro_features(macro: pd.DataFrame, px: pd.DataFrame,
                    symbols: List[str]) -> pd.DataFrame:
    feat = pd.DataFrame(index=macro.index)

    # بازده طلا و دلار (۵دقیقه‌ای و rolling)
    feat["gold_ret_5m"] = macro[C.ASSET_GOLD].pct_change()
    feat["gold_ret_60"] = macro[C.ASSET_GOLD] / macro[C.ASSET_GOLD].shift(60) - 1.0
    feat["usd_ret_5m"] = macro[C.ASSET_USD].pct_change()
    feat["usd_ret_60"] = macro[C.ASSET_USD] / macro[C.ASSET_USD].shift(60) - 1.0

    # نسبت طلا/دلار و نسبت طلا/بورس
    feat["gold_over_usd"] = macro[C.ASSET_GOLD] / macro[C.ASSET_USD]
    feat["gold_over_usd_ret_60"] = feat["gold_over_usd"] / \
                                    feat["gold_over_usd"].shift(60) - 1.0

    ew_index = px[symbols].mean(axis=1)
    feat["gold_over_tse"] = macro[C.ASSET_GOLD] / ew_index
    feat["gold_over_tse_ret_60"] = feat["gold_over_tse"] / \
                                    feat["gold_over_tse"].shift(60) - 1.0

    # رژیم بازار: آیا طلا در روند صعودی روی بورس است؟
    feat["gold_regime_bull"] = (feat["gold_over_tse_ret_60"] > 0).astype(float)

    return feat

# ---------------------------------------------------------------------------
# ویژگی‌های خبری (D) — Sentiment
# ---------------------------------------------------------------------------
def _sentiment_features(news: pd.DataFrame) -> pd.DataFrame:
    feat = pd.DataFrame(index=news.index)
    feat["news_sentiment_mean"] = news["news_sentiment_mean"].fillna(0.0)
    feat["news_article_count"] = news["news_article_count"].fillna(0.0)
    feat["news_minutes_since"] = news["news_minutes_since"].fillna(np.inf)
    feat["news_is_fresh"] = news["news_is_fresh"].fillna(False).astype(float)
    # ازיון احساس (چ_run후 langer window)
    feat["news_sentiment_smooth_60"] = feat["news_sentiment_mean"].rolling(60).mean()
    return feat


# ---------------------------------------------------------------------------
# هدف (target): بازده FORWARD_H_BARهای آینده
# ---------------------------------------------------------------------------
def make_targets(ret: pd.DataFrame, symbols: List[str],
                 h: int = C.FORWARD_H_BARS) -> pd.DataFrame:
    """بازنده h بار آینده هر سهم (shift(-h) = target برای educated guess در t)."""
    y = pd.DataFrame(index=ret.index)
    for sym in symbols:
        y[sym] = ret[sym].shift(-h)  # target known only at t+h, not at t
    return y


# ---------------------------------------------------------------------------
# فاز ۲ — هدف Triple Barrier (سقف بالا / سقف پایین / سقف زمانی)
# ---------------------------------------------------------------------------
def make_triple_barrier_labels(px: pd.DataFrame, symbols: List[str],
                               upper: float = None, lower: float = None,
                               max_h: int = None) -> pd.DataFrame:
    """
    برچسب دودهه‌ای برای هر (سهم، نوبت t):

      1 = سقف بالایی (+upper) زودتر از سقف پایینی (−lower) لمس شود
      0 = سقف پایینی زودتر لمس شود، یا هیچ‌کدام تا سقف زمانی (max_h بار) لمس نشود
      NaN = پنجرهٔ کامل آینده در داده موجود نیست (آخرین max_h نوبت)

    تساوی در یک بار (هر دو سقف همزمان) → 0 (محافظه‌کارانه).
    causal: برچسب t فقط از قیمت‌های t+1 … t+max_h استفاده می‌کند و در زمان t
    قابل مشاهده نیست (فقط برای آموزشِ walk-forward قبل از مرز سال به کار می‌رود).
    """
    upper = C.BARRIER_UPPER if upper is None else float(upper)
    lower = C.BARRIER_LOWER if lower is None else float(lower)
    max_h = C.TIME_BARRIER_BARS if max_h is None else int(max_h)

    labels = pd.DataFrame(np.nan, index=px.index, columns=symbols, dtype=float)
    T = len(px)
    if T <= max_h + 1:
        return labels

    for sym in symbols:
        c = pd.to_numeric(px[sym], errors="coerce").to_numpy(dtype=float)
        # قیمت‌های آینده: t+1 تا t+max_h (بدون تناوب)
        sw = np.lib.stride_tricks.sliding_window_view(c, max_h + 1)[:, 1:]
        base = c[: T - max_h]                         # قیمت مبنا در t
        valid = np.isfinite(base)

        up_hit = sw >= (base * (1.0 + upper))[:, None]
        dn_hit = sw <= (base * (1.0 - lower))[:, None]
        up_hit[~valid, :] = False
        dn_hit[~valid, :] = False

        any_up = up_hit.any(axis=1)
        any_dn = dn_hit.any(axis=1)
        first_up = np.argmax(up_hit, axis=1)
        first_dn = np.argmax(dn_hit, axis=1)

        win = any_up & (~any_dn | (first_up < first_dn))
        out = np.full(T, np.nan, dtype=float)
        out[: T - max_h] = np.where(valid, win.astype(float), np.nan)
        labels[sym] = out
    return labels

# ---------------------------------------------------------------------------
# فاز ۳ — نرمال‌سازی مقطعی (Kaggle-style cross-sectional z-score)
# ---------------------------------------------------------------------------
def cross_sectional_zscore_block(W: pd.DataFrame) -> pd.DataFrame:
    """
    z-score مقطعی در هر نوبت t: (x − میانگین سهم‌های فعال) / انحراف معیار سهم‌ها.

    - فقط از مقطعِ همان نوبت t استفاده می‌کند → بدون لو-ره (causal by construction).
    - نویز بازار-سراسری (macro) حذف می‌شود و قدرت نسبی سهم (market-neutral) می‌ماند.
    - NaN-امن: میانگین/انحراف با skipna؛ انحراف صفر یا سطر تماماً خالی → ۰.
    """
    mu = W.mean(axis=1, skipna=True)
    sd = W.std(axis=1, skipna=True).replace(0.0, np.nan)
    z = W.sub(mu, axis=0).div(sd, axis=0)
    return z.fillna(0.0)


# ---------------------------------------------------------------------------
#构建 X و y یکپارچه
# ---------------------------------------------------------------------------
def build_features(data: Dict[str, object],
                   symbols: List[str] | None = None) -> Tuple[pd.DataFrame, pd.DataFrame, Dict]:
    """
    ساخت ماتریس ویژگی X و هدف y از خروجی data_preprocessing.

    بازگشت:
      X: ویژگی‌های causal (각 سهمی + cross-sectional + macro + news )
      y: هدف بازده h بار آینده هر سهم
      meta: اطلاعات دقیق‌سازی
    """
    if symbols is None:
        symbols = data["meta"]["symbols"]

    px = data["px"]
    ret = data["ret"]
    macro = data["macro"]
    news = data["news"]

    frames: List[pd.DataFrame] = []

    # A) ویژگی‌های تک-سهمی (با High/Low واقعی اگر موجود باشد — فاز ۲)
    high_df = data.get("high")
    low_df = data.get("low")
    for sym in symbols:
        #构建 dataframe موقت با ستون‌های لازم
        df_sym = pd.DataFrame({
            "Close": px[sym],
            "High": high_df[sym] if (high_df is not None and sym in high_df.columns)
                    else px[sym],
            "Low": low_df[sym] if (low_df is not None and sym in low_df.columns)
                    else px[sym],
            "Volume": data["volume"][sym],
            "ret_5m": ret[sym],
            "is_up_limit": data["up_limit"][sym],
            "is_down_limit": data["down_limit"][sym],
        }, index=px.index)
        f = _per_stock_features(df_sym, sym)
        frames.append(f)

    # B) cross-sectional
    frames.append(_cross_sectional_features(px, ret, symbols))

    # C) macro
    frames.append(_macro_features(macro, px, symbols))

    # D) sentiment
    frames.append(_sentiment_features(news))

    # ادغام همه
    X = pd.concat(frames, axis=1)
    # حذف ستون‌های تکراری (مثلاً 'symbol' که در هر فریم تک-سهمی تکرار می‌شود)
    X = X.loc[:, ~X.columns.duplicated(keep="first")]

    # Ziel — فاز ۲: Triple Barrier (پیش‌فرض) یا بازده چند-گانهٔ کلاسیک
    if getattr(C, "TARGET_MODE", "forward_return") == "triple_barrier":
        y = make_triple_barrier_labels(px, symbols)
    else:
        y = make_targets(ret, symbols, h=C.FORWARD_H_BARS)

    # تمیزNaN
    X = X.replace([np.inf, -np.inf], np.nan)

    # فاز ۳ — نرمال‌سازی مقطعی: برای هر فیچر هسته، ستون {sym}_cs_{feat}
    n_cs = 0
    if getattr(C, "CS_ZSCORE", False):
        for feat_name in getattr(C, "CS_ZSCORE_FEATURES", ()):
            pairs = [(s, f"{s}_{feat_name}") for s in symbols
                     if f"{s}_{feat_name}" in X.columns]
            if len(pairs) < 2:
                continue
            z = cross_sectional_zscore_block(X[[c for _, c in pairs]])
            for s, c in pairs:
                X[f"{s}_cs_{feat_name}"] = z[c]
                n_cs += 1
        logger.info("نرمال‌سازی مقطعی: %d ستون cs_ افزوده شد", n_cs)

    meta = {
        "n_features": X.shape[1],
        "n_targets": y.shape[1],
        "target_mode": getattr(C, "TARGET_MODE", "forward_return"),
        "n_cs_features": n_cs,
        "symbols": symbols,
        "feature_cols": list(X.columns),
    }
    logger.info("ویژگی‌سازی تمام شد: X=%s y=%s", X.shape, y.shape)
    return X, y, meta


if __name__ == "__main__":
    import data_preprocessing as dp
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    data = dp.load_all()
    syms = data["meta"]["symbols"]
    X, y, meta = build_features(data, syms)
    print("X shape:", X.shape, "y shape:", y.shape)
    print("Feature cols sample:", meta["feature_cols"][:10])