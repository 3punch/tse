"""History-based screener — product axis (ب).

Differences from `bourse.screener`, deliberately
------------------------------------------------
`bourse.screener` filters *the current quote* over the network: today's change,
today's value, today's index effect. It cannot answer anything that needs
history, it returns nothing when the network is down, and it can only see the 33
names in `INS_CODES`.

This module screens the **stored history**, so it answers questions the quote
cannot: "which symbols held up while the index fell", "which are coiled
(20-day range narrower than their 60-day norm)", "which are above both moving
averages with volume confirming". It works offline, from local parquet.

What it refuses to do
---------------------
**No composite score.** A single 0-100 number invites "buy the top one", and this
project has measured that such rankings do not beat gold. Filters are explicit
and each row shows the numbers behind it, so the user ranks by their own
criterion. There is no `score` column and no sort-by-score preset.

**No silent fill of gaps.** A symbol whose indicators are still in warm-up is
excluded from a filter that needs them, and the exclusion is counted and
reported. Silently treating NaN as average is how a screener returns a confident
list of non-answers.

Presets are named after the *question*, not after a recommendation.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from live import bars as B
from live import features_ta as FT
from live.config import RESEARCH_UNIVERSE

ROOT = Path(__file__).resolve().parent.parent
BARS_DIR = ROOT / "final_5min"

COLUMNS = [
    "symbol", "as_of", "close", "ret", "ret_5", "ret_20",
    "rsi14", "adx14", "di_spread", "dist_sma20", "dist_sma50",
    "range_pos20", "bb_width", "atr_pct", "vol20", "drawdown",
    "volume_ratio20", "flat_share20", "traded_bar_ratio20", "sessions",
    "open_is_prev_close_share",
]


@dataclass
class Preset:
    name: str
    label: str
    question: str
    predicate: Callable[[pd.Series], bool]
    needs: tuple[str, ...] = ()


def _num(row: pd.Series, key: str):
    v = row.get(key)
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        return v
    return v


# --------------------------------------------------------------------------
# Presets — phrased as questions, not as advice
# --------------------------------------------------------------------------
PRESETS: dict[str, Preset] = {
    "uptrend_confirmed": Preset(
        "uptrend_confirmed", "روند صعودی با تأیید حجم",
        "قیمت بالای هر دو میانگین، روند واقعی (ADX≥۲۵) و حجم بالاتر از نرمال",
        lambda r: (_num(r, "dist_sma20") or -1) > 0
        and (_num(r, "dist_sma50") or -1) > 0
        and (_num(r, "adx14") or 0) >= 25
        and (_num(r, "volume_ratio20") or 0) >= 1.0,
        ("dist_sma20", "dist_sma50", "adx14", "volume_ratio20"),
    ),
    "downtrend_confirmed": Preset(
        "downtrend_confirmed", "روند نزولی با تأیید",
        "قیمت زیر هر دو میانگین و روند نزولی معنادار",
        lambda r: (_num(r, "dist_sma20") or 1) < 0
        and (_num(r, "dist_sma50") or 1) < 0
        and (_num(r, "di_spread") or 0) < 0
        and (_num(r, "adx14") or 0) >= 25,
        ("dist_sma20", "dist_sma50", "di_spread", "adx14"),
    ),
    "coiled": Preset(
        "coiled", "فشرده (نوسان جمع‌شده)",
        "پهنای بولینگر در ۲۰ روز اخیر زیر ۷۰٪ میانهٔ ۶۰ روز — بازار در حال فشرده شدن",
        lambda r: (_num(r, "bb_width") is not None
                   and _num(r, "bb_width_ratio") is not None
                   and _num(r, "bb_width_ratio") < 0.7),
        ("bb_width", "bb_width_ratio"),
    ),
    "liquidity_improving": Preset(
        "liquidity_improving", "نقدشوندگی رو به بهبود",
        "سهم کندل بی‌معامله در ۵ روز اخیر کمتر از ده روز قبل از آن — معامله آسان‌تر شده",
        lambda r: (_num(r, "flat_recent5") is not None
                   and _num(r, "flat_prior10") is not None
                   and _num(r, "flat_recent5") < _num(r, "flat_prior10") * 0.8),
        ("flat_recent5", "flat_prior10"),
    ),
    "liquidity_worsening": Preset(
        "liquidity_worsening", "نقدشوندگی رو به وخامت",
        "سهم کندل بی‌معامله ۲۰٪ بیشتر از ده روز قبل — خروج سخت‌تر شده",
        lambda r: (_num(r, "flat_recent5") is not None
                   and _num(r, "flat_prior10") is not None
                   and _num(r, "flat_recent5") > _num(r, "flat_prior10") * 1.2),
        ("flat_recent5", "flat_prior10"),
    ),
    "overbought": Preset(
        "overbought", "اشباع خرید",
        "RSI بالای ۷۰ — نه سیگنال فروش، فقط هشدار که حرکت تند بوده",
        lambda r: (_num(r, "rsi14") or 0) >= 70, ("rsi14",),
    ),
    "oversold": Preset(
        "oversold", "اشباع فروش",
        "RSI زیر ۳۰ — نه سیگنال خرید، فقط هشدار که حرکت تند بوده",
        lambda r: (_num(r, "rsi14") or 100) <= 30, ("rsi14",),
    ),
    "near_high": Preset(
        "near_high", "نزدیک سقف ۲۰ روزه",
        "قیمت در بالاترین ۱۰٪ بازهٔ ۲۰ روزه",
        lambda r: (_num(r, "range_pos20") or 0) >= 0.9, ("range_pos20",),
    ),
    "near_low": Preset(
        "near_low", "نزدیک کف ۲۰ روزه",
        "قیمت در پایین‌ترین ۱۰٪ بازهٔ ۲۰ روزه",
        lambda r: (_num(r, "range_pos20") if _num(r, "range_pos20") is not None
                   else 1) <= 0.1, ("range_pos20",),
    ),
    "deep_drawdown": Preset(
        "deep_drawdown", "افت سنگین",
        "بیش از ۳۰٪ زیر سقف تاریخی",
        lambda r: (_num(r, "drawdown") or 0) <= -0.30, ("drawdown",),
    ),
    "liquid": Preset(
        "liquid", "نقدشونده",
        "کمتر از ۱۰٪ کندل بی‌معامله در ۲۰ روز — شرط لازم برای هر تصمیمی",
        lambda r: (_num(r, "flat_share20") is not None
                   and _num(r, "flat_share20") < 0.10),
        ("flat_share20",),
    ),
    "illiquid": Preset(
        "illiquid", "کم‌نقدشونده (هشدار)",
        "بیش از ۴۰٪ کندل بی‌معامله در ۲۰ روز — معامله و خروج پرهزینه",
        lambda r: (_num(r, "flat_share20") is not None
                   and _num(r, "flat_share20") > 0.40),
        ("flat_share20",),
    ),
    "high_vol": Preset(
        "high_vol", "نوسان بالا",
        "نوسان سالانه‌شدهٔ ۲۰ روز بالای ۴۵٪",
        lambda r: (_num(r, "vol20") or 0) >= 0.45, ("vol20",),
    ),
    "low_vol": Preset(
        "low_vol", "نوسان پایین",
        "نوسان سالانه‌شدهٔ ۲۰ روز زیر ۱۵٪",
        lambda r: (_num(r, "vol20") if _num(r, "vol20") is not None
                   else 1) <= 0.15, ("vol20",),
    ),
}

SORTS = ["ret", "ret_5", "ret_20", "rsi14", "adx14", "vol20", "drawdown",
         "flat_share20", "volume_ratio20", "atr_pct"]


def _row_for(symbol: str, frame: pd.DataFrame) -> dict | None:
    """One screener row from a computed feature frame, or None if empty."""
    if frame is None or frame.empty:
        return None
    last = frame.iloc[-1]
    idx = frame.index[-1]

    def g(col):
        if col not in frame.columns:
            return None
        v = last[col]
        try:
            return None if pd.isna(v) else float(v)
        except (TypeError, ValueError):
            return None

    # bb_width relative to its own 60-session median: a raw width is not
    # comparable across symbols, a ratio is
    # Liquidity direction. A flat_share20 alone says "illiquid now"; comparing
    # the last 5 sessions against the 10 before them says "getting worse", which
    # is the actionable half. Measured spread across the store is wide enough to
    # matter: 8 % to 60 % flat_share20.
    flat_recent5 = flat_prior10 = None
    if "flat_share" in frame.columns:
        fs = frame["flat_share"]
        if len(fs) >= 15:
            flat_recent5 = round(float(fs.tail(5).mean()), 4)
            flat_prior10 = round(float(fs.iloc[-15:-5].mean()), 4)

    ratio = None
    if "bb_width" in frame.columns:
        w = frame["bb_width"].dropna()
        if len(w) >= 20:
            med = w.tail(60).median()
            if med and np.isfinite(med) and med > 0:
                ratio = float(w.iloc[-1] / med)

    row = {
        "symbol": symbol,
        "as_of": pd.Timestamp(idx).strftime("%Y-%m-%d"),
        "close": g("Close"),
        "ret": g("ret"), "ret_5": g("ret_5"), "ret_20": g("ret_20"),
        "rsi14": g("rsi14"), "adx14": g("adx14"), "di_spread": g("di_spread"),
        "dist_sma20": g("dist_sma20"), "dist_sma50": g("dist_sma50"),
        "range_pos20": g("range_pos20"), "bb_width": g("bb_width"),
        "bb_width_ratio": ratio,
        "atr_pct": g("atr_pct"), "vol20": g("vol20"), "drawdown": g("drawdown"),
        "volume_ratio20": g("volume_ratio20"),
        "flat_share20": g("flat_share20"),
        "flat_recent5": flat_recent5, "flat_prior10": flat_prior10,
        "traded_bar_ratio20": g("traded_bar_ratio20"),
        "sessions": int(len(frame)),
        "open_is_prev_close_share": (
            round(float(frame["open_is_prev_close"].mean()), 4)
            if "open_is_prev_close" in frame.columns else None),
    }
    return row


def build(symbols: list[str] | None = None, *,
          bars_dir: Path | str | None = None,
          timeframe: str = "1d",
          band: float = 0.05) -> tuple[list[dict], list[dict]]:
    """Compute one row per symbol. Returns (rows, failures)."""
    d = Path(bars_dir) if bars_dir else BARS_DIR
    if symbols is None:
        symbols = sorted(p.stem for p in d.glob("*.parquet"))
    # Which symbols sit outside the frozen 20-name panel. Every row carries this
    # flag, because a number computed over a cross-section the model was not
    # validated on is a different number — not a wrong one, an unvalidated one.
    research = set(RESEARCH_UNIVERSE)
    rows, failures = [], []
    for sym in symbols:
        try:
            df = B.load(sym, d)
            res = B.resample(df, timeframe)
            if res.empty:
                failures.append({"symbol": sym, "reason": "no usable bars"})
                continue
            row = _row_for(sym, FT.compute(res, band=band))
            if row is None:
                failures.append({"symbol": sym, "reason": "no feature row"})
                continue
            row["outside_research_panel"] = sym not in research
            rows.append(row)
        except FileNotFoundError:
            failures.append({"symbol": sym, "reason": "no file"})
        except Exception as e:                                   # noqa: BLE001
            failures.append({"symbol": sym, "reason": f"{type(e).__name__}: {e}"})
    return rows, failures


def screen(rows: list[dict], *, preset: str | None = None,
           sort: str | None = None, descending: bool = True,
           limit: int = 50,
           max_flat_share: float | None = None) -> dict[str, Any]:
    """Apply a preset and sort. Reports how many rows were dropped and why."""
    if preset is not None and preset not in PRESETS:
        raise ValueError(f"preset must be one of {sorted(PRESETS)}")
    if sort is not None and sort not in SORTS:
        raise ValueError(f"sort must be one of {SORTS}")

    kept = list(rows)
    excluded_missing = 0
    if preset:
        p = PRESETS[preset]
        after = []
        for r in kept:
            row = pd.Series(r)
            if any(_num(row, k) is None for k in p.needs):
                excluded_missing += 1
                continue
            if p.predicate(row):
                after.append(r)
        kept = after

    if max_flat_share is not None:
        kept = [r for r in kept
                if r.get("flat_share20") is not None
                and r["flat_share20"] <= max_flat_share]

    if sort:
        kept.sort(key=lambda r: (r.get(sort) is None,
                                 -(r.get(sort) or 0) if descending
                                 else (r.get(sort) or 0)))
    limit = max(1, min(200, int(limit)))
    return {
        "ok": True,
        "preset": preset,
        "preset_label": PRESETS[preset].label if preset else None,
        "question": PRESETS[preset].question if preset else None,
        "sort": sort,
        "descending": descending,
        "items": kept[:limit],
        "counts": {"input": len(rows), "matched": len(kept),
                   "returned": min(len(kept), limit),
                   "excluded_for_missing_data": excluded_missing},
        "notice": ("این فهرست فیلترهای صریح است، نه رتبه‌بندی یا توصیه. "
                   "هیچ امتیاز ترکیبی ساخته نمی‌شود و مرتب‌سازی به انتخاب توست."),
        # Every screener response carries the one caveat that changes how a
        # result should be read. Measured on فولاد: the open equals the previous
        # close on 71 % of 2021 sessions but 5 % of 2025's, so open-derived
        # fields are not comparable across eras.
        "caveat": ("`open` در سال‌های ۲۰۲۱-۲۰۲۲ در بخش بزرگی از جلسات برابر قیمت "
                   "پایانی روز قبل است (فولاد: ۷۱٪ در ۲۰۲۱، ۵٪ در ۲۰۲۵). "
                   "پس فیلدهای مبتنی بر open بین دوره‌ها قابل مقایسه نیستند."),
    }


def presets() -> list[dict]:
    return [{"name": p.name, "label": p.label, "question": p.question,
             "needs": list(p.needs)} for p in PRESETS.values()]


def summary(rows: list[dict]) -> dict:
    """A market-wide description, honestly labelled."""
    if not rows:
        return {"ok": False, "error": "no rows"}
    frame = pd.DataFrame(rows)
    def _dist(col, buckets):
        if col not in frame.columns:
            return {}
        s = frame[col].dropna()
        if s.empty:
            return {}
        out = {}
        for label, (lo, hi) in buckets.items():
            out[label] = int(((s >= lo) & (s < hi)).sum())
        return out
    advances = int((frame["ret"].dropna() > 0).sum())
    declines = int((frame["ret"].dropna() < 0).sum())
    return {
        "ok": True,
        "as_of": frame["as_of"].max(),
        "symbols": len(frame),
        "advances": advances,
        "declines": declines,
        "unchanged": int(len(frame) - advances - declines),
        "median_ret": round(float(frame["ret"].median()), 5)
        if frame["ret"].notna().any() else None,
        "rsi_buckets": _dist("rsi14", {"<30": (-1e9, 30), "30-70": (30, 70),
                                       ">=70": (70, 1e9)}),
        "adx_buckets": _dist("adx14", {"<15 (بدون روند)": (-1e9, 15),
                                       "15-25": (15, 25), ">=25 (روند)": (25, 1e9)}),
        "illiquid_count": int((frame["flat_share20"].fillna(0) > 0.4).sum()),
        "outside_research_panel": int(frame["outside_research_panel"].sum())
        if "outside_research_panel" in frame.columns else 0,
        "notice": "خلاصهٔ وضعیت است، نه پیش‌بینی.",
    }
