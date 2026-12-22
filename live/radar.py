"""Protective Manipulation & Excitement Radar + Bookmap Depth Heatmap.

Uses strictly observable data — NEVER invents trader-code IDs (TSETMC does not
publish trader codes). Combines:
1. Telegram hype bursts before/during price & volume moves (`news_raw` + `bars_daily`)
2. Abnormal volume / volatility Z-score without Codal disclosure
3. Order-book wall-pull & queue instability from `orderbook_snapshots`
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from live import codal, orderbook_recorder
from live import config as cfg
from live import db as db_mod

_HYPE_WORDS = (
    "صف خرید", "پرواز", "هدف", "رانت", "خبر محرمانه", "جاماند",
    "شارپ", "انفجار", "مقاومت شکست", "رشد سنگین", "بخر", "سیگنال",
)


def _mean_std(vals: list[float]) -> tuple[float, float]:
    if not vals:
        return 0.0, 0.0
    m = sum(vals) / len(vals)
    var = sum((x - m) ** 2 for x in vals) / max(1, len(vals))
    return m, math.sqrt(var)


def _wall_pull_events(snaps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect large top-level bid/ask walls that appear and vanish rapidly."""
    if len(snaps) < 2:
        return []
    events: list[dict[str, Any]] = []
    for i in range(1, len(snaps)):
        prev = snaps[i - 1]
        cur = snaps[i]
        for side, label in (("bids", "صف/دیوار خرید"), ("asks", "دیوار فروش")):
            p_lvl = (prev.get(side) or [{}])[0]
            c_lvl = (cur.get(side) or [{}])[0]
            pv = float(p_lvl.get("volume") or 0)
            cv = float(c_lvl.get("volume") or 0)
            pp = p_lvl.get("price")
            cp = c_lvl.get("price")
            # A large wall at same price drops by > 70% between consecutive snapshots
            if pv >= 500_000 and pp is not None and pp == cp and cv < pv * 0.30:
                events.append({
                    "time": cur.get("collected_at"),
                    "side": side,
                    "label": label,
                    "price": pp,
                    "prev_volume": pv,
                    "new_volume": cv,
                    "drop_pct": round((1.0 - cv / pv) * 100.0, 1),
                })
    return events


def bookmap_heatmap(
    symbol: str,
    *,
    session_date: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Return time x price-level depth heatmap matrix from orderbook_snapshots."""
    con = db_mod.connect(db_path) if db_path else db_mod.connect()
    try:
        snaps = orderbook_recorder.snapshots_for(con, symbol, session_date=session_date, limit=240)
    finally:
        con.close()

    if not snaps:
        return {
            "ok": True,
            "symbol": symbol,
            "snapshots": 0,
            "price_levels": [],
            "times": [],
            "cells": [],
            "wall_pulls": [],
            "note": (
                "هنوز اسنپ شات تاریخچه ای عمق سفارش برای این نماد ثبت نشده است؛ "
                "با باز کردن عمق بازار در ساعات معامله، اسنپ شات ها به صورت خودکار ذخیره می شوند."
            ),
        }

    prices: set[float] = set()
    for s in snaps:
        for side in ("bids", "asks"):
            for lvl in s.get(side) or []:
                px = lvl.get("price")
                if px is not None:
                    prices.add(float(px))
    sorted_prices = sorted(prices)
    times = [str(s.get("collected_at") or "")[11:19] or str(s.get("collected_at")) for s in snaps]

    max_vol = 1.0
    cells: list[dict[str, Any]] = []
    for t_idx, s in enumerate(snaps):
        for side in ("bids", "asks"):
            for lvl in s.get(side) or []:
                px = lvl.get("price")
                vol = float(lvl.get("volume") or 0)
                if px is None or vol <= 0:
                    continue
                max_vol = max(max_vol, vol)
                cells.append({
                    "t": t_idx,
                    "time": times[t_idx],
                    "price": float(px),
                    "side": "bid" if side == "bids" else "ask",
                    "volume": vol,
                })

    for c in cells:
        c["intensity"] = round(c["volume"] / max_vol, 3)

    pulls = _wall_pull_events(snaps)
    return {
        "ok": True,
        "symbol": symbol,
        "snapshots": len(snaps),
        "price_levels": sorted_prices,
        "times": times,
        "last_prices": [s.get("last_price") for s in snaps],
        "cells": cells,
        "wall_pulls": pulls,
        "note": "نقشه حرارتی عمق از اسنپ شات های ثبت شده در پایگاه داده ساخته شده است.",
    }


def scan_excitement_radar(
    symbols: list[str] | None = None,
    *,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Compute protective Excitement & Manipulation Risk Index (0..100) per symbol."""
    wanted = list(symbols) if symbols else list(cfg.product_universe())
    codal_items = list(codal._load_disk_cache().get("items") or [])
    codal_syms = {str(x.get("symbol") or "").strip() for x in codal_items}

    con = db_mod.connect(db_path) if db_path else db_mod.connect()
    try:
        inst_map = {
            r["symbol"]: r["ins_code"]
            for r in con.execute("SELECT ins_code, symbol FROM instruments").fetchall()
        }

        out: list[dict[str, Any]] = []
        for sym in wanted:
            ins = inst_map.get(sym)
            bars = []
            if ins:
                bars = con.execute(
                    "SELECT d_even, close, ref, volume, value FROM bars_daily"
                    " WHERE ins_code = ? ORDER BY d_even DESC LIMIT 30",
                    (ins,),
                ).fetchall()

            vol_z = 0.0
            ret_abs = 0.0
            if len(bars) >= 5:
                vols = [float(b["volume"] or 0) for b in reversed(bars)]
                m, sd = _mean_std(vols[:-1])
                if sd > 0:
                    vol_z = round((vols[-1] - m) / sd, 2)
                c_now = float(bars[0]["close"] or 0)
                c_prev = float(bars[1]["close"] or 0)
                if c_prev > 0:
                    ret_abs = abs((c_now / c_prev) - 1.0) * 100.0

            # Telegram hype count & views in recent stored messages mentioning symbol
            news_rows = con.execute(
                "SELECT nr.text, nr.views, nr.posted_at FROM news_raw nr"
                " LEFT JOIN news_symbols ns ON ns.channel = nr.channel AND ns.message_id = nr.message_id"
                " WHERE (ns.symbol = ? OR nr.text LIKE ?)"
                " ORDER BY nr.posted_at DESC LIMIT 40",
                (sym, f"%{sym}%"),
            ).fetchall()
            hype_hits = 0
            for nr in news_rows[:15]:
                txt = str(nr["text"] or "")
                if any(hw in txt for hw in _HYPE_WORDS):
                    hype_hits += 1

            # Orderbook wall-pulls
            ob_snaps = orderbook_recorder.snapshots_for(con, sym, limit=80)
            pulls = _wall_pull_events(ob_snaps)

            risk = 0.0
            reasons: list[str] = []
            if vol_z >= 2.0:
                pts = min(35.0, vol_z * 10.0)
                risk += pts
                if sym not in codal_syms:
                    risk += 10.0
                    reasons.append(f"جهش حجم غیرعادی (Z={vol_z}) بدون اطلاعیه اخیر کدال")
                else:
                    reasons.append(f"جهش حجم معامله (Z={vol_z})")
            if hype_hits >= 2:
                pts = min(30.0, hype_hits * 7.0)
                risk += pts
                reasons.append(f"تمرکز پیام های هیجانی تلگرام ({hype_hits} پیام اخیر)")
            if pulls:
                pts = min(35.0, len(pulls) * 15.0)
                risk += pts
                reasons.append(f"حذف ناگهانی دیوار سفارش در اسنپ شات ها ({len(pulls)} مورد)")
            if ret_abs >= 4.0 and hype_hits >= 1:
                risk += 10.0
                reasons.append(f"نوسان روزانه بالا ({ret_abs:.1f}%) همزمان با هیجان خبری")

            risk_score = round(min(100.0, risk))
            level = "بالا" if risk_score >= 60 else ("متوسط" if risk_score >= 30 else "کم")
            out.append({
                "symbol": sym,
                "excitement_risk": risk_score,
                "level": level,
                "volume_z": vol_z,
                "hype_messages": hype_hits,
                "wall_pulls": len(pulls),
                "has_recent_codal": sym in codal_syms,
                "reasons": reasons or ["الگوی هیجانی یا حذف دیوار غیرعادی مشاهده نشد"],
            })
    finally:
        con.close()

    out.sort(key=lambda x: (-x["excitement_risk"], -x["volume_z"]))
    return {
        "ok": True,
        "items": out,
        "data_limitation": (
            "بورس تهران داده در سطح کد معاملاتی منتشر نمی کند؛ بنابراین شاخص ریسک هیجان "
            "فقط بر مبنای جهش حجم بدون خبر کدال، پیام های تلگرامی و حذف دیوار در اسنپ شات های عمق محاسبه می شود."
        ),
    }
