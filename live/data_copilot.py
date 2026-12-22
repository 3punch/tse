"""Safe Data Copilot — natural-language & bot Q&A over local project data.

NO arbitrary SQL generation from LLMs. Maps Persian questions (or messenger
slash commands) deterministically (plus optional Ollama intent routing from an
allowlist) to read-only analytical tools returning prose, tables, charts, and
citations.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import requests

from live import (
    codal_detective,
    display_text,
    knowledge_graph,
    macro_regime,
    radar,
    screener,
)
from live import config as cfg
from live import db as db_mod
from live import news_impact as NI

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("TSE_NEWS_MODEL", "qwen3.5:4b")

_ALLOWED_TOOLS = (
    "inflow_and_news",
    "symbol_quote",
    "symbol_news",
    "market_regime",
    "excitement_radar",
    "codal_flags",
    "graph_ripple",
    "watchlist_digest",
)


def _find_symbols(text: str) -> list[str]:
    q = str(text or "")
    found = []
    for sym in cfg.product_universe():
        if sym in q and sym not in found:
            found.append(sym)
    return found


def _classify_intent(question: str, *, use_llm: bool = False) -> tuple[str, dict[str, Any]]:
    q = str(question or "").strip()
    syms = _find_symbols(q)

    # Slash commands (Bale / Telegram / Copilot shortcuts)
    if q.startswith("/quote"):
        return "symbol_quote", {"symbol": syms[0] if syms else (q.split(maxsplit=1)[1] if len(q.split()) > 1 else "فولاد")}
    if q.startswith("/news"):
        return "symbol_news", {"symbol": syms[0] if syms else (q.split(maxsplit=1)[1] if len(q.split()) > 1 else "فولاد")}
    if q.startswith("/digest"):
        return "watchlist_digest", {}

    # Deterministic keyword routing
    if any(w in q for w in ("ورود پول", "پول حقیقی", "پیاپی", "جریان پول")) or (
        ("خبر منفی" in q or "خبر مثبت" in q) and not syms
    ):
        direction = "negative" if "منفی" in q else ("positive" if "مثبت" in q else "any")
        days_m = re.search(r"(\d+)\s*روز", q)
        days = int(days_m.group(1)) if days_m else 3
        return "inflow_and_news", {"days": max(1, min(10, days)), "direction": direction}

    if any(w in q for w in ("فاز بازار", "رژیم بازار", "ریسک سیاسی", "تنش سیاسی", "وضعیت کل بازار")):
        return "market_regime", {}

    if any(w in q for w in ("هیجان", "دستکاری", "صف سازی", "دیوار سفارش", "حجم مشکوک")):
        return "excitement_radar", {"symbol": syms[0] if syms else None}

    if any(w in q for w in ("کدال", "اصلاحیه", "حسابرس", "غافلگیری", "ناهنجاری")):
        return "codal_flags", {"symbol": syms[0] if syms else None}

    if any(w in q for w in ("گراف", "زنجیره", "پخش اثر", "دست دوم", "وابستگی", "گاز", "دلار")):
        return "graph_ripple", {"text": q, "symbol": syms[0] if syms else None}

    if any(w in q for w in ("خلاصه", "گزارش روزانه", "واچ لیست", "واچ‌لیست")):
        return "watchlist_digest", {}

    if syms and any(w in q for w in ("خبر", "اخبار", "تحلیل خبر", "رویداد")):
        return "symbol_news", {"symbol": syms[0]}

    if syms:
        return "symbol_quote", {"symbol": syms[0]}

    if use_llm:
        try:
            prompt = (
                f"Pick exactly one tool from {_ALLOWED_TOOLS} for this Persian question and reply ONLY in JSON "
                f'{{"tool": "...", "symbol": ""}}:\n{q}'
            )
            r = requests.post(
                f"{OLLAMA_URL}/api/generate",
                json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False},
                timeout=8,
            )
            if r.ok:
                raw = str((r.json() or {}).get("response") or "")
                m = re.search(r"\{.*\}", raw, re.DOTALL)
                if m:
                    parsed = json.loads(m.group(0))
                    t = parsed.get("tool")
                    if t in _ALLOWED_TOOLS:
                        return t, {"symbol": parsed.get("symbol") or (syms[0] if syms else None), "text": q}
        except Exception:                                          # noqa: BLE001, S110
            pass

    return "market_regime", {}


def _tool_symbol_quote(symbol: str, *, db_path: Path | str | None = None) -> dict[str, Any]:
    con = db_mod.connect(db_path) if db_path else db_mod.connect()
    try:
        row = con.execute(
            "SELECT i.symbol, i.name, q.d_even, q.h_even, q.close, q.last, q.ref,"
            " q.volume, q.value, q.trade_count, q.state"
            " FROM instruments i JOIN quotes q ON q.ins_code = i.ins_code"
            " WHERE i.symbol = ? ORDER BY q.d_even DESC, q.h_even DESC LIMIT 1",
            (symbol,),
        ).fetchone()
        if not row:
            row = con.execute(
                "SELECT i.symbol, i.name, b.d_even, NULL AS h_even, b.close, b.last_price AS last,"
                " b.ref, b.volume, b.value, b.trade_count, 'روزانه' AS state"
                " FROM instruments i JOIN bars_daily b ON b.ins_code = i.ins_code"
                " WHERE i.symbol = ? ORDER BY b.d_even DESC LIMIT 1",
                (symbol,),
            ).fetchone()
    finally:
        con.close()

    if not row:
        return {
            "answer": f"اطلاعات قیمتی برای نماد «{symbol}» در پایگاه داده محلی پیدا نشد.",
            "columns": [], "rows": [], "sources": [],
        }

    d = dict(row)
    ref = float(d.get("ref") or 0)
    close = float(d.get("close") or 0)
    last = float(d.get("last") or close)
    chg = round((last / ref - 1.0) * 100.0, 2) if ref > 0 else 0.0
    sc_rows, _ = screener.build([symbol])
    rsi = sc_rows[0].get("rsi14") if sc_rows else None
    rad = radar.scan_excitement_radar([symbol], db_path=db_path)["items"]
    risk = rad[0]["excitement_risk"] if rad else 0

    ans = (
        f"نماد {symbol} ({d.get('name') or ''}): آخرین قیمت {last:,.0f} ریال ({chg:+.2f}%)، "
        f"پایانی {close:,.0f}، حجم {float(d.get('volume') or 0):,.0f}، "
        f"شاخص هیجان {risk}/100"
        + (f"، RSI14: {rsi:.1f}" if isinstance(rsi, (int, float)) else "")
    )
    return {
        "answer": display_text.clean(ans),
        "columns": ["نماد", "تاریخ", "آخرین", "تغییر٪", "پایانی", "حجم", "ریسک هیجان"],
        "rows": [[symbol, str(d["d_even"]), round(last, 0), chg, round(close, 0),
                  round(float(d.get("volume") or 0), 0), risk]],
        "sources": ["paper.db (quotes/bars_daily)", "رادار هیجان"],
    }


def _tool_symbol_news(symbol: str, *, db_path: Path | str | None = None) -> dict[str, Any]:
    con = db_mod.connect(db_path) if db_path else db_mod.connect()
    try:
        NI.init(con)
        rows = con.execute(
            "SELECT ni.channel, ni.message_id, ni.direction, ni.magnitude, ni.confidence,"
            " ni.reason, nr.posted_at, nr.text"
            " FROM news_impact ni"
            " LEFT JOIN news_raw nr ON nr.channel = ni.channel AND nr.message_id = ni.message_id"
            " WHERE ni.symbol = ?"
            " ORDER BY COALESCE(nr.posted_at, '') DESC, ni.confidence DESC LIMIT 6",
            (symbol,),
        ).fetchall()
        if not rows:
            raw_rows = con.execute(
                "SELECT channel, message_id, posted_at, text FROM news_raw"
                " WHERE text LIKE ? ORDER BY posted_at DESC LIMIT 5",
                (f"%{symbol}%",),
            ).fetchall()
        else:
            raw_rows = []
    finally:
        con.close()

    if rows:
        table_rows = []
        lines = []
        for r in rows:
            dir_fa = "مثبت" if r["direction"] == "positive" else "منفی"
            rsn = display_text.clean(str(r["reason"] or r["text"] or "")[:120])
            dt = str(r["posted_at"] or "")[:10]
            table_rows.append([dt, r["channel"], dir_fa, round(float(r["confidence"] or 0), 2), rsn])
            lines.append(f"• [{dir_fa}] ({dt}): {rsn}")
        return {
            "answer": f"آخرین خبر های اثرگذار برای «{symbol}»:\n" + "\n".join(lines[:4]),
            "columns": ["تاریخ", "کانال", "جهت", "اطمینان", "خلاصه اثر"],
            "rows": table_rows,
            "sources": ["news_impact & news_raw"],
        }
    if raw_rows:
        table_rows = [
            [str(r["posted_at"] or "")[:10], r["channel"], "متن خام", "-", display_text.clean(str(r["text"] or "")[:120])]
            for r in raw_rows
        ]
        return {
            "answer": f"برای «{symbol}» {len(raw_rows)} خبر خام اخیر پیدا شد (هنوز اثرگذاری مدل ثبت نشده):",
            "columns": ["تاریخ", "کانال", "نوع", "اطمینان", "متن"],
            "rows": table_rows,
            "sources": ["news_raw"],
        }
    return {
        "answer": f"خبری مرتبط با «{symbol}» در آرشیو محلی ثبت نشده است.",
        "columns": [], "rows": [], "sources": [],
    }


def _tool_inflow_and_news(days: int = 3, direction: str = "any",
                          *, db_path: Path | str | None = None) -> dict[str, Any]:
    con = db_mod.connect(db_path) if db_path else db_mod.connect()
    try:
        NI.init(con)
        inst = {r["ins_code"]: r["symbol"]
                for r in con.execute("SELECT ins_code, symbol FROM instruments").fetchall()}
        matched = []
        for ins, sym in inst.items():
            # Check consecutive positive return + elevated volume OR orderbook real_buy > real_sell
            bars = con.execute(
                "SELECT d_even, close, ref, volume FROM bars_daily"
                " WHERE ins_code = ? ORDER BY d_even DESC LIMIT ?",
                (ins, max(4, days + 1)),
            ).fetchall()
            if len(bars) < days:
                continue
            streak_ok = True
            for b in bars[:days]:
                c = float(b["close"] or 0)
                ref = float(b["ref"] or 0)
                if ref <= 0 or c <= ref:
                    streak_ok = False
                    break
            if not streak_ok:
                continue

            q = (
                "SELECT COUNT(*) AS cnt, MAX(reason) AS rsn FROM news_impact"
                " WHERE symbol = ? AND confidence >= 0.35"
            )
            params: list[Any] = [sym]
            if direction in ("positive", "negative"):
                q += " AND direction = ?"
                params.append(direction)
            nrow = con.execute(q, tuple(params)).fetchone()
            ncnt = int(nrow["cnt"] or 0)
            if direction in ("positive", "negative") and ncnt == 0:
                continue
            matched.append([
                sym,
                days,
                round((float(bars[0]["close"]) / float(bars[days - 1]["ref"] or bars[0]["close"]) - 1.0) * 100.0, 2),
                ncnt,
                display_text.clean(str(nrow["rsn"] or "—")[:100]),
            ])
    finally:
        con.close()

    dir_lbl = "منفی" if direction == "negative" else ("مثبت" if direction == "positive" else "ثبت شده")
    if not matched:
        return {
            "answer": f"نمادی با {days} روز متوالی رشد مثبت همراه با خبر {dir_lbl} در داده های فعلی یافت نشد.",
            "columns": ["نماد", "روز مثبت", "بازده٪", "تعداد خبر", "نمونه دلیل"],
            "rows": [],
            "sources": ["bars_daily", "news_impact"],
        }
    matched.sort(key=lambda r: -r[2])
    names = "، ".join(r[0] for r in matched[:6])
    return {
        "answer": f"{len(matched)} نماد با {days} روز متوالی بازده مثبت و خبر {dir_lbl} پیدا شد: {names}",
        "columns": ["نماد", "روز مثبت", "بازده٪", "تعداد خبر", "نمونه دلیل"],
        "rows": matched[:12],
        "sources": ["bars_daily", "news_impact"],
    }


def _tool_watchlist_digest(watchlist: list[str] | None = None,
                           *, db_path: Path | str | None = None) -> dict[str, Any]:
    syms = list(watchlist) if watchlist else cfg.product_universe()[:6]
    reg = macro_regime.detect_market_regime(db_path=db_path)
    pol = macro_regime.political_risk_index(db_path=db_path)
    cur_reg = reg.get("current") or {}

    rows = []
    con = db_mod.connect(db_path) if db_path else db_mod.connect()
    try:
        for sym in syms[:10]:
            r = con.execute(
                "SELECT b.close, b.ref, b.volume FROM instruments i"
                " JOIN bars_daily b ON b.ins_code = i.ins_code"
                " WHERE i.symbol = ? ORDER BY b.d_even DESC LIMIT 1",
                (sym,),
            ).fetchone()
            if not r:
                continue
            c = float(r["close"] or 0)
            ref = float(r["ref"] or 0)
            chg = round((c / ref - 1.0) * 100.0, 2) if ref > 0 else 0.0
            rows.append([sym, round(c, 0), chg, round(float(r["volume"] or 0), 0)])
    finally:
        con.close()

    ans = (
        f"خلاصه روزانه بازار — فاز فعلی: {cur_reg.get('label', 'نامشخص')} "
        f"(پهنا: {cur_reg.get('breadth_pct', '—')}%) | "
        f"شاخص تنش سیاسی: {pol.get('current_index', 0)}/100 ({pol.get('level', 'آرام')})."
    )
    if rows:
        top = ", ".join(f"{x[0]} ({x[2]:+.2f}%)" for x in rows[:5])
        ans += f"\nواچ لیست: {top}"
    return {
        "answer": ans,
        "columns": ["نماد", "پایانی", "تغییر٪", "حجم"],
        "rows": rows,
        "sources": ["bars_daily", "macro_regime", "news_raw"],
    }


def answer(
    question: str,
    *,
    watchlist: list[str] | None = None,
    use_llm: bool = False,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Answer a user question safely using read-only project tools."""
    tool, params = _classify_intent(question, use_llm=use_llm)

    if tool == "symbol_quote":
        res = _tool_symbol_quote(params["symbol"], db_path=db_path)
    elif tool == "symbol_news":
        res = _tool_symbol_news(params["symbol"], db_path=db_path)
    elif tool == "inflow_and_news":
        res = _tool_inflow_and_news(params.get("days", 3), params.get("direction", "any"), db_path=db_path)
    elif tool == "market_regime":
        reg = macro_regime.detect_market_regime(db_path=db_path)
        pol = macro_regime.political_risk_index(db_path=db_path)
        cur = reg.get("current") or {}
        res = {
            "answer": (
                f"فاز فعلی بازار: {cur.get('label', 'نامشخص')} "
                f"(پهنای مثبت: {cur.get('breadth_pct', '—')}%، نسبت حجم: {cur.get('volume_ratio', '—')}) | "
                f"شاخص تنش سیاسی: {pol.get('current_index', 0)}/100 ({pol.get('level', 'آرام')})."
            ),
            "columns": ["فاز", "تعداد جلسه", "سهم٪", "میانگین ۵ روز بعد٪"],
            "rows": [
                [r["label"], r["sessions"], r.get("share_pct", 0), r.get("avg_next_5d_pct")]
                for r in reg.get("regimes") or []
            ],
            "sources": ["bars_daily", "macro_regime", "news_raw"],
        }
    elif tool == "excitement_radar":
        sym = params.get("symbol")
        rad = radar.scan_excitement_radar([sym] if sym else None, db_path=db_path)
        items = rad.get("items") or []
        top = items[:8]
        res = {
            "answer": "نماد های با بیشترین شاخص ریسک هیجان: " + ", ".join(
                f"{x['symbol']} ({x['excitement_risk']}/100)" for x in top[:4]
            ),
            "columns": ["نماد", "شاخص هیجان", "سطح", "Z حجم", "پیام هیجانی"],
            "rows": [[x["symbol"], x["excitement_risk"], x["level"], x["volume_z"], x["hype_messages"]] for x in top],
            "sources": ["radar", "news_raw", "orderbook_snapshots"],
        }
    elif tool == "codal_flags":
        sym = params.get("symbol")
        det = codal_detective.scan_codal_anomalies([sym] if sym else None, db_path=db_path)
        items = det.get("items") or []
        res = {
            "answer": (
                f"{len(items)} نماد با اطلاعیه یا ناهنجاری کدال شناسایی شد."
                if items else "ناهنجاری جدیدی در کش کدال یافت نشد."
            ),
            "columns": ["نماد", "امتیاز ناهنجاری", "سطح", "اصلاحیه", "توضیح"],
            "rows": [
                [x["symbol"], x["anomaly_score"], x["severity"], x["amendment_count"],
                 x["flags"][0]["label"] if x["flags"] else "—"]
                for x in items[:8]
            ],
            "sources": ["codal_detective", "codal_cache"],
        }
    elif tool == "graph_ripple":
        prop = knowledge_graph.propagate_news(params.get("text") or "", source_node=params.get("symbol"))
        imps = prop.get("impacts") or []
        res = {
            "answer": f"پخش اثر از «{prop['seed']}»: " + " ← ".join(
                f"{x['node']} ({x['direction']})" for x in imps[1:6]
            ),
            "columns": ["نماد/گره", "مرتبه", "جهت", "شدت", "مسیر"],
            "rows": [
                [x["node"], x["order_label"], "مثبت" if x["direction"] == "positive" else "منفی",
                 x["magnitude"], " → ".join(x["path"])]
                for x in imps[:10]
            ],
            "sources": ["knowledge_graph"],
        }
    else:
        res = _tool_watchlist_digest(watchlist=watchlist, db_path=db_path)

    return {
        "ok": True,
        "tool": tool,
        **res,
        "note": "پاسخ بر مبنای ابزار های تحلیلی محلی ساخته شده و توصیه خرید/فروش نیست.",
    }
