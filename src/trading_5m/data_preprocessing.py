"""
data_preprocessing.py — لایه دادهٔ ۵-دقیقه‌ای چند-دارایی (سهام + طلا + دلار + خبر).
=================================================================================
 وظایف:
  ۱. بارگذاری ۲۰ فایل سهمی ۵-دقیقه‌ای (final_5min) و تمیزسازی.
  ۲. هم‌ترازی روی تقویم ۵-دقیقه‌ای مشترک.
  ۳. بارگذاری طلا/دلار روزانه و forward-fill spilled به ۵ دقیقه (فقط عقب‌گرد/causal).
  ۴. ادغام احساسی خبر (Telegram/news) با joinِ as-of فقط از خبر‌های قبل یا برابر t
     (بدون لو-ره).
  ۵. خروجی: 매تریس قیمت، بازده، متا‌دیتای sentire، و تقویم معتبر.

هر چیز trailing است. هدف‌ها shift(-h) در feature_engineering ساخته می‌شود.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

import config_5m as C

logger = logging.getLogger("trading_5m.data")

# ---------------------------------------------------------------------------
# ۱. بارگذاری و تمیزسازی هر سهم ۵-دقیقه‌ای
# ---------------------------------------------------------------------------
def _clean_stock_df(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """تیم‌ortiz یک دیتافریم سهم ۵-دقیقه‌ای:
       - ایndex تاریخچه، sort، drop تکرار
       - حذف سجل‌های prices <= 0
       - clipِ شوک‌های قیمت (outliers > ۵۰٪ در یک بار) به NaN سپس ffill
       - شناسایی تگ 'at_limit' (سقف/کف روزانه) برای محدودیت معاملاتی
    """
    df = df.sort_values("DateTime").drop_duplicates(subset=["DateTime"]).copy()
    df = df.set_index("DateTime")
    for col in ["Open", "High", "Low", "Close", "Volume", "TradeCount"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df[df["Close"] > 0]
    df = df.reset_index()

    # شوک قیمت غیرمعمول (> ۵۰٪ تغییر در یک棒) -> NaN و фронт_fill
    df["Close"] = df["Close"].where(
        df["Close"].pct_change().abs() <= 0.50
    )
    df["Close"] = df["Close"].ffill()
    df[["Open", "High", "Low"]] = df[["Open", "High", "Low"]].ffill()
    df[["Volume", "TradeCount"]] = df[["Volume", "TradeCount"]].ffill().fillna(0)

    # بازده ۵-دقیقه‌ای و تگ سقف/کف (Damaneh Nosan)
    df["ret_5m"] = df["Close"].pct_change()
    df["symbol"] = symbol

    # سقف/کف روزانه: اگر high == low و تغییر قابل توجه → قیمت‌محدود
    df["is_up_limit"] = ((df["High"] == df["Low"]) & (df["ret_5m"].abs() > 0.03)).fillna(False)
    df["is_down_limit"] = df["is_up_limit"].copy()

    return df[["DateTime", "Open", "High", "Low", "Close", "Volume", "TradeCount",
               "ret_5m", "is_up_limit", "is_down_limit", "symbol"]]


def load_all_stocks(symbols: List[str] | None = None) -> Dict[str, pd.DataFrame]:
    """بارگذاری همه فایل‌های ۵-دقیقه‌ای سهمی و تمیزسازی."""
    if symbols is None:
        files = sorted(C.FIVE_MIN_DIR.glob("*.parquet"))
        symbols = [f.stem for f in files]
    out: Dict[str, pd.DataFrame] = {}
    for sym in symbols:
        f = C.FIVE_MIN_DIR / f"{sym}.parquet"
        if not f.exists():
            logger.warning("فایل پیدا نشد: %s", f)
            continue
        try:
            t = pq.read_table(f)
            df = t.to_pandas()
            df = _clean_stock_df(df, sym)
            out[sym] = df
            logger.info("سهم %s لود شد: %d بار", sym, len(df))
        except Exception as exc:  # pragma: no cover
            logger.error("خطا در لود سهم %s: %s", sym, exc)
    return out

# ---------------------------------------------------------------------------
# ۲. تقویم مشترک ۵-دقیقه‌ای و ری-esampling
# ---------------------------------------------------------------------------
def build_common_calendar(stock_dfs: Dict[str, pd.DataFrame]) -> pd.DatetimeIndex:
    """فاز ۳ — تقویم outer-join: اجتماع (union) نوبت‌های همهٔ سهم‌ها.
    (قبلاً تقاطع دقیق بود: فقط ۵۷۴۹ نوبت — هر سهمی که در یک نوبت معامله
    نمی‌شد کل نوبت را حذف می‌کرد. با union ≈ ۶۰هزار نوبت؛ خلا‌ها در
    reindex_to_calendar با ffill قیمت / حجم صفر پر می‌شوند.)"""
    union = None
    for sym, df in stock_dfs.items():
        idx = pd.DatetimeIndex(df["DateTime"].dropna().sort_values().unique())
        union = idx if union is None else union.union(idx)
    union = pd.DatetimeIndex(sorted(union)).tz_localize(None)
    logger.info("تقویم outer-join: %d نوبت ۵-دقیقه‌ای (%s تا %s)",
                len(union), union.min(), union.max())
    return union


def reindex_to_calendar(df: pd.DataFrame, cal: pd.DatetimeIndex) -> pd.DataFrame:
    """فاز ۳ — ری-ایندکس سهم روی تقویم union:
       - قیمت‌ها ffill حداکثر CAL_GAP_LIMIT_BARS (۲ ساعت)؛ عمیق‌تر → NaN
         (پیش از پذیرش سهم در بورس یا توقف طولانی)
       - حجم/تعداد معاملهٔ بار‌های بدون معامله = صفر (نه ffill — معامله‌ای رخ نداده)
       - تگ سقف/کف: بارِ خالی = False
    """
    df = df.set_index("DateTime").reindex(cal)
    df[["Open", "High", "Low", "Close"]] = df[["Open", "High", "Low", "Close"]].ffill(
        limit=C.CAL_GAP_LIMIT_BARS)
    df[["Volume", "TradeCount"]] = df[["Volume", "TradeCount"]].fillna(0)
    for flag in ("is_up_limit", "is_down_limit"):
        if flag in df.columns:
            df[flag] = df[flag].fillna(False)
    # حذف نوبت‌های پیش از پذیرش/توقف عمیق (Close همچنان NaN)، سپس بازده
    # روی سری پیوسته بازمحاسبه می‌شود تا اولین نوبت معتبر هم متناهی باشد
    df = df.dropna(subset=["Close"])
    df["ret_5m"] = df["Close"].pct_change().fillna(0.0)
    df = df.reset_index().rename(columns={"index": "DateTime"})
    return df


# ---------------------------------------------------------------------------
# ۳. بارگذاری طلا/دلار روزانه و forward-fill به ۵ دقیقه
# ---------------------------------------------------------------------------
def load_macro_daily() -> Tuple[pd.Series, pd.Series]:
    """بارگذاری طلای آزاد و دلار آزاد (روزانه، ریال)."""
    gold = pd.read_csv(C.GOLD_CSV)
    g = pd.Series(pd.to_numeric(gold["close"], errors="coerce").values,
                  index=pd.to_datetime(gold["date"])).sort_index()
    g = g[g > 0].rename(C.ASSET_GOLD)

    usd = pd.read_csv(C.USD_CSV)
    u = pd.Series(pd.to_numeric(usd["close"], errors="coerce").values,
                  index=pd.to_datetime(usd["date"])).sort_index()
    u = u[u > 0].rename(C.ASSET_USD)
    return g, u


def align_macro_to_5min(gold: pd.Series, usd: pd.Series,
                        cal: pd.DatetimeIndex) -> pd.DataFrame:
    """طلا/دلار روزانه را روی تقویم ۵-دقیقه‌ای ffill (فقط Werte دانسته‌شده قبل از t).

    استفاده از merge_asof برایhews تطابق تاریخ روزانه با نوبت ۵-دقیقه‌ای
    (بدون لو-ره: فقط قیمت قبل یا برابر t).
    """
    # تبدیل Series به DataFrame با ستون date برای merge_asof
    g_df = gold.reset_index().rename(columns={"index": "date", 0: "price"}) if gold.name is None else \
           gold.to_frame(name="price").reset_index().rename(columns={"index": "date"})
    u_df = usd.to_frame(name="price").reset_index().rename(columns={"index": "date"})

    cal_df = pd.DataFrame({"date": cal}).astype({"date": "datetime64[ns]"})
    g_df["date"] = g_df["date"].astype("datetime64[ns]")
    u_df["date"] = u_df["date"].astype("datetime64[ns]")

    # merge_asof: κάθε cal_date → آخرین قیمت macro <= آن
    g = pd.merge_asof(cal_df.sort_values("date"), g_df.sort_values("date"),
                      on="date", direction="backward")
    u = pd.merge_asof(cal_df.sort_values("date"), u_df.sort_values("date"),
                      on="date", direction="backward")

    macro = pd.DataFrame({
        C.ASSET_GOLD: g["price"].values,
        C.ASSET_USD: u["price"].values,
    }, index=cal)

    # ffill هر NaN باقی‌مانده (حداکثر ۳ نوبت) و drop剩
    macro = macro.ffill(limit=3).dropna()
    return macro

# ---------------------------------------------------------------------------
# ۴. بارگذاری و جمع‌بندی احساسی خبر (causal, as-of)
# ---------------------------------------------------------------------------
def load_sentiment_scored() -> pd.DataFrame:
    """بارگذاری news_sentiment_scored.parquet (ts_tehran, category, sentiment, ...)."""
    if not C.NEWS_SENTIMENT.exists():
        logger.warning("فایل احساسی خبر پیدا نشد: %s", C.NEWS_SENTIMENT)
        return pd.DataFrame(columns=["ts", "category", "sentiment", "views", "forwards"])
    df = pd.read_parquet(C.NEWS_SENTIMENT)
    df = df.rename(columns={"ts_tehran": "ts"})
    df["ts"] = pd.to_datetime(df["ts"]).dt.tz_localize(None)
    df = df.sort_values("ts")
    return df[["ts", "category", "sentiment", "views", "forwards", "channel_name", "bias"]]


def sentiment_to_5min(sent_df: pd.DataFrame,
                      cal: pd.DatetimeIndex,
                      category_map: Dict[str, str] | None = None) -> pd.DataFrame:
    """
    جمع‌بندی احساسی خبر به نوبت‌های ۵-دقیقه‌ای (as-of: فقط خبر ≤ t).

    خروجی: index=cal، ستون‌ها:
      - news_sentiment_mean: میانگین احساس (views-weighted)
      - news_article_count: تعداد خبر در نوبت
      - news_minutes_since: دقیقه‌های گذشته از آخرین خبر (鲜度)
      - news_is_fresh: آیا خبر در ۶۰ دقیقه گذشته است
    """
    if sent_df.empty:
        return pd.DataFrame(index=cal, data={
            "news_sentiment_mean": 0.0, "news_article_count": 0,
            "news_minutes_since": np.inf, "news_is_fresh": False})

    # aggregated per 5-min bucket (causal: use only ts <= bucket_end)
    sent = sent_df.copy()
    sent["bucket"] = sent["ts"].dt.floor("5min")

    # views-weighted sentiment per bucket
    sent["w"] = sent["views"].clip(lower=1).astype(float)
    sent["w_sent"] = sent["sentiment"] * sent["w"]

    agg = sent.groupby("bucket").agg(
        news_sentiment_mean=("w_sent", "sum"),
        news_w_sum=("w", "sum"),
        news_article_count=("sentiment", "size"),
        last_news_ts=("ts", "max"),
    )
    agg["news_sentiment_mean"] = agg["news_sentiment_mean"] / agg["news_w_sum"]
    agg = agg.drop(columns=["news_w_sum"])

    # reindex to calendar, ffill sentiment/count but track freshness
    out = agg.reindex(cal)
    out["news_sentiment_mean"] = out["news_sentiment_mean"].ffill()
    out["news_article_count"] = out["news_article_count"].ffill().fillna(0)
    out["last_news_ts"] = out["last_news_ts"].ffill()

    # minutes since last news (freshness)
    td = out.index - out["last_news_ts"]
    out["news_minutes_since"] = td.dt.total_seconds() / 60.0
    out["news_is_fresh"] = out["news_minutes_since"] <= 60.0

    out = out.fillna({"news_sentiment_mean": 0.0, "news_article_count": 0,
                      "news_minutes_since": np.inf, "news_is_fresh": False})
    return out


# ---------------------------------------------------------------------------
# ۵. تابع یکپارچه لود همه چیز
# ---------------------------------------------------------------------------
def load_all(symbols: List[str] | None = None) -> Dict[str, object]:
    """لود و هماهنگ‌سازی کامل: سهم‌ها، طلا/دلار، خبر، تقویم."""
    # ۱) سهم‌ها
    stock_dfs = load_all_stocks(symbols)
    if not stock_dfs:
        raise RuntimeError("هیچ سهمی لود نشد — بررسی مسیر final_5min")
    cal = build_common_calendar(stock_dfs)

    # ۲) ری-index همه سهم‌ها روی تقویم مشترک
    px_close: Dict[str, pd.Series] = {}
    px_high: Dict[str, pd.Series] = {}
    px_low: Dict[str, pd.Series] = {}
    ret_5m: Dict[str, pd.Series] = {}
    up_limit: Dict[str, pd.Series] = {}
    down_limit: Dict[str, pd.Series] = {}
    volume: Dict[str, pd.Series] = {}
    for sym, df in stock_dfs.items():
        df = reindex_to_calendar(df, cal)
        _d = df.set_index("DateTime")
        px_close[sym] = _d["Close"]
        px_high[sym] = _d["High"] if "High" in _d.columns else _d["Close"]
        px_low[sym] = _d["Low"] if "Low" in _d.columns else _d["Close"]
        ret_5m[sym] = _d["ret_5m"]
        up_limit[sym] = _d["is_up_limit"]
        down_limit[sym] = _d["is_down_limit"]
        volume[sym] = _d["Volume"]

    px_df = pd.DataFrame(px_close, index=cal)
    high_df = pd.DataFrame(px_high, index=cal)
    low_df = pd.DataFrame(px_low, index=cal)
    ret_df = pd.DataFrame(ret_5m, index=cal)
    up_df = pd.DataFrame(up_limit, index=cal)
    down_df = pd.DataFrame(down_limit, index=cal)
    vol_df = pd.DataFrame(volume, index=cal)

    # ۳) طلا/دلار
    gold_s, usd_s = load_macro_daily()
    macro = align_macro_to_5min(gold_s, usd_s, cal)

    # ۴) خبر احساسی
    sent_df = load_sentiment_scored()
    news = sentiment_to_5min(sent_df, cal)

    # ۵) ادغام macros + news به매تریس قیمت (single flat frame برای downstream)
    full = pd.concat([px_df, ret_df, macro, news], axis=1)

    meta = {
        "symbols": list(px_close.keys()),
        "n_symbols": len(px_close),
        "calendar_start": str(cal.min()),
        "calendar_end": str(cal.max()),
        "n_bars": len(cal),
        "gold_range": (str(gold_s.index.min().date()), str(gold_s.index.max().date())),
        "usd_range": (str(usd_s.index.min().date()), str(usd_s.index.max().date())),
    }
    # ثبت einheit در config برای استفاده در allocator/backtester
    C.populate_universe(list(px_close.keys()))
    logger.info("لود تکمیل شد: %d سهم، %d نوبت، %s تا %s",
                meta["n_symbols"], meta["n_bars"], meta["calendar_start"], meta["calendar_end"])

    return {
        "px": px_df,           # قیمت بند every symbol
        "high": high_df,       # High واقعی (فاز ۲: پروکسی تهاجم خریدار)
        "low": low_df,         # Low واقعی
        "ret": ret_df,         # بازده ۵دقیقه‌ای
        "macro": macro,        # طلا/دلار
        "news": news,          # احساسی خبر
        "up_limit": up_df,     # تگ سقف قیمت
        "down_limit": down_df, # تگ کف قیمت
        "volume": vol_df,      # حجم معامله
        "full": full,          # همه به‌هم-rezaized
        "cal": cal,
        "meta": meta,
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    data = load_all()
    print("PRICE shape:", data["px"].shape)
    print("RET shape:", data["ret"].shape)
    print("MACRO shape:", data["macro"].shape)
    print("NEWS shape:", data["news"].shape)
    print("Symbols:", data["meta"]["symbols"])
    print(data["full"].head(3))