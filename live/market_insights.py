"""Cross-asset macro comparison and 5-axis transparent symbol snapshot.

Everything here reads only local stored data (`paper.db`, `final_5min`,
`data/raw/`, and optional cached `fundamentals_cache.json`). No network calls,
no invented numbers, and no buy/sell recommendations.
"""

from __future__ import annotations

import math
from pathlib import Path
from statistics import median
from typing import Any

import pandas as pd

from live import breadth as breadth_mod
from live import db as db_mod
from live import fundamentals as fund_mod
from live import journal as journal_mod
from live.config import BARS_DIR, ROOT

TGJU_DIR = ROOT / "data" / "raw" / "tgju"
RAW_DIR = ROOT / "data" / "raw"


def _iso_date(d_even: int | str) -> str:
    s = str(d_even)
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"


def _symbol_close_map(con, symbol: str, limit: int = 400) -> dict[str, float]:
    rows = con.execute(
        "SELECT b.d_even, b.close FROM bars_daily b"
        " JOIN instruments i ON i.ins_code = b.ins_code"
        " WHERE i.symbol = ? AND b.close IS NOT NULL"
        " ORDER BY b.d_even DESC LIMIT ?",
        (symbol, int(limit))).fetchall()
    return {_iso_date(r["d_even"]): float(r["close"])
            for r in reversed(rows) if r["close"] and r["close"] > 0}


def _tgju_series(parquet_name: str, csv_name: str, csv_col: str) -> dict[str, float]:
    """Read daily macro close map from TGJU parquet, falling back to CSV."""
    pq = TGJU_DIR / parquet_name
    if pq.exists():
        try:
            df = pd.read_parquet(pq)
            if not df.empty and "close" in df.columns:
                out: dict[str, float] = {}
                for idx, val in df["close"].items():
                    if val is None or (isinstance(val, float) and math.isnan(val)):
                        continue
                    if float(val) > 0:
                        out[str(idx)[:10]] = float(val)
                if out:
                    return out
        except Exception:
            pass
    csv_path = RAW_DIR / csv_name
    if csv_path.exists():
        try:
            df = pd.read_csv(csv_path)
            if "date" in df.columns and csv_col in df.columns:
                out = {}
                for _, row in df.iterrows():
                    val = row.get(csv_col)
                    if val is None or (isinstance(val, float) and math.isnan(val)):
                        continue
                    if float(val) > 0:
                        out[str(row["date"])[:10]] = float(val)
                return out
        except Exception:
            pass
    return {}


def _latest_coin_premium() -> dict | None:
    path = TGJU_DIR / "coin_premium.csv"
    if not path.exists():
        return None
    try:
        df = pd.read_csv(path)
        if df.empty or "prem" not in df.columns:
            return None
        row = df.iloc[-1]
        prem = float(row["prem"])
        return {
            "date": str(row.get("date") or "")[:10],
            "premium_pct": round(prem * 100.0, 2),
        }
    except Exception:
        return None


def _max_dd(levels: list[float]) -> float | None:
    if len(levels) < 2:
        return None
    peak = levels[0]
    worst = 0.0
    for v in levels:
        if v > peak:
            peak = v
        if peak > 0:
            dd = (v / peak - 1.0) * 100.0
            if dd < worst:
                worst = dd
    return round(worst, 2)


def _lookup_on_or_before(series: dict[str, float], dates_sorted: list[str],
                         day: str) -> float | None:
    if day in series:
        return series[day]
    # Forward-fill across weekend / non-trading-day gaps (up to 7 calendar days)
    from datetime import date as _date
    try:
        target = _date.fromisoformat(day)
    except ValueError:
        return None
    best_val = None
    for d in reversed(dates_sorted):
        if d <= day:
            try:
                if (target - _date.fromisoformat(d)).days <= 7:
                    best_val = series[d]
            except ValueError:
                pass
            break
    return best_val


def cross_asset(sessions: int = 120, *, con=None) -> dict:
    """Normalized base=100 comparison of TSE composite, gold ETF, gold 18k, USD."""
    sess = max(20, min(int(sessions), 365))
    own_con = con is None
    if own_con:
        con = db_mod.connect()
    try:
        comp = breadth_mod.composite_index(con, sessions=sess)
        comp_pts = comp.get("points") or comp.get("items") or []
        comp_map = {p["date"]: float(p["level"]) for p in comp_pts if p.get("level")}
        ayar_map = _symbol_close_map(con, "عیار", limit=sess + 40)
    finally:
        if own_con:
            con.close()

    gold_map = _tgju_series("geram18.parquet", "gold_daily.csv", "gold_irr")
    usd_map = _tgju_series("price_dollar_rl.parquet", "usd_daily.csv", "usd_irr")

    raw_assets = [
        ("composite", "شاخص هم‌وزن پوشش ما", "#6f92f5", comp_map),
        ("gold_etf", "صندوق طلا (عیار)", "#e0a91b", ayar_map),
        ("gold_18k", "طلای ۱۸ عیار (TGJU)", "#f59e0b", gold_map),
        ("usd", "دلار آزاد (TGJU)", "#42c6b0", usd_map),
    ]

    # Use stock market sessions as the calendar backbone so every point is real
    dates = sorted(comp_map.keys())
    if not dates:
        return {
            "ok": True,
            "sessions": 0,
            "dates": [],
            "series": [],
            "coin_premium": _latest_coin_premium(),
            "notice": "دادهٔ کافی برای مقایسه بین دارایی موجود نیست.",
        }

    series_out: list[dict] = []
    for key, label, color, amap in raw_assets:
        if not amap:
            continue
        sorted_keys = sorted(amap.keys())
        aligned: list[float | None] = [
            _lookup_on_or_before(amap, sorted_keys, d) for d in dates
        ]
        first_val = next((v for v in aligned if v is not None and v > 0), None)
        if not first_val:
            continue
        norm = [round((v / first_val) * 100.0, 2) if v is not None else None
                for v in aligned]
        valid = [v for v in norm if v is not None]
        if len(valid) < 2:
            continue
        ret_pct = round(valid[-1] - 100.0, 2)
        series_out.append({
            "key": key,
            "label": label,
            "color": color,
            "values": norm,
            "return_pct": ret_pct,
            "max_drawdown_pct": _max_dd(valid),
            "last_norm": valid[-1],
        })

    return {
        "ok": True,
        "sessions": len(dates),
        "from": dates[0],
        "to": dates[-1],
        "dates": dates,
        "series": series_out,
        "coin_premium": _latest_coin_premium(),
        "notice": (
            "تمام منحنی‌ها در ابتدای بازه روی مبنای ۱۰۰ نرمال شده‌اند تا مقایسهٔ بازده "
            "ممکن شود؛ فقط برای رصد است و توصیهٔ سرمایه‌گذاری نیست."
        ),
    }


def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))


def symbol_snapshot(symbol: str, *, con=None, bars_dir: Path | None = None) -> dict:
    """Five-axis descriptive snapshot for one symbol — never invents missing axes."""
    sym = str(symbol or "").strip()
    bdir = bars_dir if bars_dir is not None else BARS_DIR
    own_con = con is None
    if own_con:
        con = db_mod.connect()
    try:
        rows = con.execute(
            "SELECT b.d_even, b.close, b.volume, b.value, b.ref "
            "FROM bars_daily b JOIN instruments i ON i.ins_code = b.ins_code "
            "WHERE i.symbol = ? ORDER BY b.d_even DESC LIMIT 80",
            (sym,)).fetchall()
        comp = breadth_mod.composite_index(con, sessions=30)
    finally:
        if own_con:
            con.close()

    rows = list(reversed(rows))
    if not rows:
        return {"ok": False, "symbol": sym, "error": "داده‌ای برای این نماد یافت نشد"}

    # 1. Real liquidity (median traded value in billion IRR + active days)
    recent_60 = rows[-60:]
    vals = [float(r["value"] or 0.0) for r in recent_60]
    active = sum(1 for r in recent_60 if (r["volume"] or 0) > 0)
    med_val = median(vals) if vals else 0.0
    med_b = round(med_val / 1e9, 2)
    active_pct = round(100.0 * active / len(recent_60), 1) if recent_60 else 0.0
    # 50B IRR/day -> ~100, scaled smoothly via log10
    liq_score = round(_clamp(
        (math.log10(max(med_b, 0.1) * 10.0) / math.log10(500.0)) * 75.0
        + active_pct * 0.25
    ), 1)

    # 2. Data health (unexplained capital actions + session continuity)
    try:
        _, moves = journal_mod._adjusted_closes(bdir, sym)
    except Exception:
        moves = []
    splits = [m for m in moves if m.is_split]
    unexplained = [m for m in moves if not m.is_split]
    health_score = round(_clamp(100.0 - len(unexplained) * 15.0 - (100.0 - active_pct) * 0.4), 1)

    # 3. Relative valuation (strictly from cached Codal EPS + sector peer median)
    cache = fund_mod._load_cache()
    sectors = fund_mod._sector_map()
    sec = sectors.get(sym)
    centry = cache.get(sym) if isinstance(cache, dict) else None
    last_close = float(rows[-1]["close"]) if rows[-1]["close"] else None
    val_score: float | None = None
    val_detail = "EPS در کش کدال نیست (دکمه بنیادی را بزنید)"
    if isinstance(centry, dict) and centry.get("eps") is not None:
        eps = float(centry["eps"])
        if eps <= 0:
            val_detail = "زیان‌ده (EPS غیرمثبت)"
        elif last_close and last_close > 0:
            pe = round(last_close / eps, 1)
            peer_pes: list[float] = []
            for peer_sym, pentry in cache.items():
                if sectors.get(peer_sym) == sec and isinstance(pentry, dict):
                    peps = pentry.get("eps")
                    if peps and peps > 0:
                        if peer_sym == sym:
                            peer_pes.append(pe)
                        else:
                            pclose, _ = fund_mod._latest_close(peer_sym)
                            if pclose and pclose > 0:
                                peer_pes.append(round(pclose / peps, 1))
            if len(peer_pes) >= 2:
                med_pe = median(peer_pes)
                rel = (pe / med_pe - 1.0) * 100.0 if med_pe > 0 else 0.0
                # Below sector median P/E scores higher on relative cheapness (descriptive)
                val_score = round(_clamp(60.0 - rel), 1)
                val_detail = f"P/E {pe} در برابر میانه صنعت {round(med_pe, 1)} ({rel:+.1f}٪)"
            else:
                # Compare against generic 4..14 band cleanly without claiming peer median
                val_score = round(_clamp(100.0 - (pe - 4.0) * 6.0), 1)
                val_detail = f"P/E پیش‌بینی {pe} (بدون هم‌گروه کش‌شده کافی)"

    # 4. 20-session price momentum vs equal-weight composite
    closes_20 = [float(r["close"]) for r in rows[-21:] if r["close"]]
    ret_20 = ((closes_20[-1] / closes_20[0] - 1.0) * 100.0
              if len(closes_20) >= 2 and closes_20[0] > 0 else None)
    comp_pts = comp.get("items") or []
    comp_20 = comp_pts[-21:] if len(comp_pts) >= 2 else []
    comp_ret_20 = ((comp_20[-1]["level"] / comp_20[0]["level"] - 1.0) * 100.0
                   if len(comp_20) >= 2 and comp_20[0]["level"] > 0 else None)
    excess_20 = (round(ret_20 - comp_ret_20, 2)
                 if ret_20 is not None and comp_ret_20 is not None else ret_20)
    mom_score = (round(_clamp(50.0 + (excess_20 or 0.0) * 2.5), 1)
                 if excess_20 is not None else None)

    # 5. Stability (inverse of 20-day daily std & 60-day max drawdown)
    daily_rets: list[float] = []
    for i in range(1, len(closes_20)):
        if closes_20[i - 1] > 0:
            daily_rets.append((closes_20[i] / closes_20[i - 1] - 1.0) * 100.0)
    vol_20 = (round((sum((r - sum(daily_rets) / len(daily_rets)) ** 2 for r in daily_rets)
                     / max(1, len(daily_rets))) ** 0.5, 2)
              if len(daily_rets) >= 5 else None)
    dd_60 = _max_dd([float(r["close"]) for r in recent_60 if r["close"]])
    stab_score = (round(_clamp(100.0 - (vol_20 or 0.0) * 12.0 - abs(dd_60 or 0.0) * 1.2), 1)
                  if vol_20 is not None else None)

    axes = [
        {
            "key": "liquidity",
            "label": "نقدشوندگی واقعی",
            "score": liq_score,
            "detail": f"میانه ارزش روزانه {med_b} میلیارد ریال · {active_pct}٪ روز فعال",
        },
        {
            "key": "data_health",
            "label": "سلامت و شفافیت داده",
            "score": health_score,
            "detail": f"{len(splits)} افزایش سرمایه شناسایی‌شده · {len(unexplained)} مورد نامشخص",
        },
        {
            "key": "valuation",
            "label": "ارزش‌گذاری نسبی",
            "score": val_score,
            "detail": val_detail,
        },
        {
            "key": "momentum_breadth",
            "label": "هم‌راستایی ۲۰ روزه",
            "score": mom_score,
            "detail": (f"بازده ۲۰ روزه {ret_20:+.1f}٪ (نسبت به هم‌وزن: {excess_20:+.1f}٪)"
                       if ret_20 is not None and excess_20 is not None
                       else "داده کافی نیست"),
        },
        {
            "key": "stability",
            "label": "آرامش و ثبات نوسان",
            "score": stab_score,
            "detail": (f"نوسان روزانه {vol_20}٪ · افت سقف ۶۰ روزه {dd_60}٪"
                       if vol_20 is not None else "داده کافی نیست"),
        },
    ]

    return {
        "ok": True,
        "symbol": sym,
        "sector": sec,
        "as_of": _iso_date(rows[-1]["d_even"]),
        "close": last_close,
        "axes": axes,
        "notice": (
            "نمای ۵ محوری فقط توصیف عددی وضعیت نماد است؛ امتیازها توصیهٔ خرید یا فروش "
            "نیستند و محورِ بدون داده خالی می‌ماند."
        ),
    }
