"""Dual-Agent Bull vs Bear Sourced Debate & Decision Pre-Mortem.

Anti-confirmation-bias tool: gathers strictly cited local evidence for BOTH
bullish and bearish arguments (no buy/sell verdict) and generates concrete
pre-mortem failure scenarios before a user logs a paper decision.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import requests

from live import codal, fundamentals, knowledge_graph, radar, screener
from live import db as db_mod
from live import news_impact as NI

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("TSE_NEWS_MODEL", "qwen3.5:4b")


def _gather_evidence(
    symbol: str,
    *,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    bulls: list[dict[str, str]] = []
    bears: list[dict[str, str]] = []

    # 1. News impact rows with citations
    try:
        con = db_mod.connect(db_path) if db_path else db_mod.connect()
        try:
            NI.init(con)
            rows = con.execute(
                "SELECT ni.channel, ni.message_id, ni.direction, ni.magnitude, ni.confidence,"
                " ni.reason, nr.posted_at"
                " FROM news_impact ni"
                " LEFT JOIN news_raw nr ON nr.channel = ni.channel AND nr.message_id = ni.message_id"
                " WHERE ni.symbol = ? AND ni.confidence >= 0.35"
                " ORDER BY COALESCE(nr.posted_at, '') DESC LIMIT 12",
                (symbol,),
            ).fetchall()
            for r in rows:
                cite = f"خبر {r['channel']} #{r['message_id']} ({str(r['posted_at'] or '')[:10]})"
                item = {"claim": str(r["reason"] or "رویداد خبری"), "source": cite}
                if r["direction"] == "positive":
                    bulls.append(item)
                elif r["direction"] == "negative":
                    bears.append(item)
        finally:
            con.close()
    except Exception:                                              # noqa: BLE001, S110
        pass

    # 2. Screener technical / liquidity indicators
    try:
        sc_rows, _ = screener.build([symbol])
        if sc_rows:
            row = sc_rows[0]
            rsi = row.get("rsi14")
            dd = row.get("drawdown")
            flat = row.get("flat_share20")
            ret20 = row.get("ret_20")
            if isinstance(rsi, (int, float)):
                if rsi <= 35:
                    bulls.append({"claim": f"RSI ۱۴ در محدوده اشباع فروش ({rsi:.1f})", "source": "اندیکاتور تکنیکال محلی"})
                elif rsi >= 70:
                    bears.append({"claim": f"RSI ۱۴ در محدوده اشباع خرید و کشیدگی قیمت ({rsi:.1f})", "source": "اندیکاتور تکنیکال محلی"})
            if isinstance(ret20, (int, float)):
                if ret20 >= 0.08:
                    bulls.append({"claim": f"روند مثبت ۲۰ روزه ({ret20*100:+.1f}%)", "source": "تاریخچه ۵ دقیقه ای/روزانه"})
                elif ret20 <= -0.08:
                    bears.append({"claim": f"فشار روند منفی ۲۰ روزه ({ret20*100:+.1f}%)", "source": "تاریخچه ۵ دقیقه ای/روزانه"})
            if isinstance(dd, (int, float)) and dd <= -0.20:
                bears.append({"claim": f"افت {abs(dd)*100:.1f}% از سقف اخیر", "source": "محاسبه Drawdown"})
            if isinstance(flat, (int, float)) and flat >= 0.30:
                bears.append({"claim": f"نقدشوندگی پایین: {flat*100:.0f}% کندل های ۲۰ روز اخیر بدون معامله", "source": "شاخص نقدشوندگی"})
    except Exception:                                              # noqa: BLE001, S110
        pass

    # 3. Cached Codal & Fundamentals
    f_cache = (fundamentals._load_cache().get("symbols") or {}).get(symbol) or {}
    pe = f_cache.get("pe")
    sec_pe = f_cache.get("sector_median_pe")
    if isinstance(pe, (int, float)) and isinstance(sec_pe, (int, float)) and sec_pe > 0:
        if pe <= sec_pe * 0.85:
            bulls.append({"claim": f"P/E={pe:.1f} پایین تر از میانه صنعت ({sec_pe:.1f})", "source": "گزارش کدال و میانه صنعت"})
        elif pe >= sec_pe * 1.35:
            bears.append({"claim": f"P/E={pe:.1f} بالاتر از میانه صنعت ({sec_pe:.1f})", "source": "گزارش کدال و میانه صنعت"})

    c_items = [x for x in (codal._load_disk_cache().get("items") or []) if x.get("symbol") == symbol]
    for it in c_items[:3]:
        title = str(it.get("title") or "")
        cite = f"کدال ({it.get('jalali_date') or ''}) {it.get('url') or ''}".strip()
        if any(w in title for w in ("اصلاحیه", "زیان", "مشروط", "توقف", "کاهش")):
            bears.append({"claim": f"اطلاعیه کدال: {title}", "source": cite})
        else:
            bulls.append({"claim": f"اطلاعیه کدال: {title}", "source": cite})

    # 4. Knowledge graph exposure risks
    sub = knowledge_graph.symbol_subgraph(symbol)
    for e in sub.get("edges") or []:
        if e["target"] == symbol and e["polarity"] < 0:
            bears.append({
                "claim": f"حساسیت منفی/هزینه ای به {e['source']}: {e['note']}",
                "source": "گراف دانش اقتصاد ایران",
            })
        elif e["target"] == symbol and e["source"] in ("دلار", "طلا", "فلزات_جهانی", "نفت"):
            bulls.append({
                "claim": f"اهرم هم جهت با {e['source']}: {e['note']}",
                "source": "گراف دانش اقتصاد ایران",
            })

    if not bulls:
        bulls.append({"claim": "در داده های فعلی محرک صعودی پررنگ با سند قوی ثبت نشده است.", "source": "پایش محلی"})
    if not bears:
        bears.append({"claim": "در داده های محلی ریسک خاص فوری ثبت نشده، اما ریسک سیستماتیک بازار همواره برقرار است.", "source": "پایش محلی"})
    return {"bulls": bulls[:6], "bears": bears[:6]}


def _llm_debate_summary(symbol: str, ev: dict[str, Any]) -> str | None:
    prompt = (
        f"برای نماد «{symbol}» بدون هیچ توصیه خرید یا فروش، یک جمع بندی کوتاه ۲ جمله ای بی طرفانه بنویس "
        f"که تنش بین شواهد مثبت ({len(ev['bulls'])} مورد) و ریسک های منفی ({len(ev['bears'])} مورد) را توضیح دهد:\n"
        + json.dumps(ev, ensure_ascii=False)
    )
    try:
        r = requests.post(
            f"{OLLAMA_URL}/api/generate",
            json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False},
            timeout=12,
        )
        if r.ok:
            txt = str((r.json() or {}).get("response") or "").strip()
            if txt:
                return txt[:500]
    except Exception:                                              # noqa: BLE001, S110
        pass
    return None


def build_debate(
    symbol: str,
    *,
    use_llm: bool = False,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Return dual-agent Bull vs Bear sourced debate for `symbol`."""
    ev = _gather_evidence(symbol, db_path=db_path)
    moderator = (
        f"مناظره مستند برای «{symbol}»: {len(ev['bulls'])} شاهد موافق در برابر "
        f"{len(ev['bears'])} شاهد مخالف/ریسک. تصمیم نهایی و مسئولیت کامل با خود شماست."
    )
    if use_llm:
        llm_txt = _llm_debate_summary(symbol, ev)
        if llm_txt:
            moderator = llm_txt
    return {
        "ok": True,
        "symbol": symbol,
        "bull_agent": {"title": "عامل شواهد مثبت", "points": ev["bulls"]},
        "bear_agent": {"title": "عامل شواهد منفی و ریسک", "points": ev["bears"]},
        "moderator_note": moderator,
        "disclaimer": "هیچ توصیه خرید یا فروش ارائه نمی شود؛ قضاوت با کاربر است.",
    }


def premortem(
    symbol: str,
    *,
    action: str = "watch",
    reason: str = "",
    journal_entries: list[dict[str, Any]] | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Pre-mortem (read-only): 'If this decision fails in 6 months, what are the most likely reasons?'"""
    ev = _gather_evidence(symbol, db_path=db_path)
    scenarios: list[dict[str, str]] = [
        {"title": r["claim"], "source": r["source"]} for r in ev["bears"][:4]
    ]

    # User-scoped behavioral warning from the caller's own journal entries (never shared across users)
    if journal_entries:
        sym_entries = [e for e in journal_entries if str(e.get("symbol") or "").strip() == symbol]
        recent_losses = [
            e for e in sym_entries
            if e.get("status") == "resolved" and float(e.get("return_pct") or 0.0) < -3.0
        ]
        fomo_cnt = sum(1 for e in sym_entries if e.get("discipline_tag") in ("fomo", "chase"))
        if recent_losses or fomo_cnt:
            scenarios.insert(0, {
                "title": f"الگوی شخصی در «{symbol}»: {len(recent_losses)} زیان بالای ۳٪ و {fomo_cnt} ثبت هیجانی در ژورنال شما",
                "source": "ژورنال شخصی کاربر",
            })

    # Check excitement/FOMO risk from radar
    try:
        rad = radar.scan_excitement_radar([symbol], db_path=db_path)["items"]
        if rad and rad[0]["excitement_risk"] >= 30:
            scenarios.insert(0, {
                "title": f"ریسک هیجان و خرید در موج کوتاه مدت (شاخص هیجان: {rad[0]['excitement_risk']}/100)",
                "source": "رادار هیجان",
            })
    except Exception:                                              # noqa: BLE001, S110
        pass

    r_txt = str(reason or "").strip()
    if len(r_txt) < 15:
        scenarios.append({
            "title": "دلیل ثبت شده برای تصمیم خیلی کوتاه است؛ نبود معیار ابطال مشخص ریسک خروج هیجانی را بالا می برد.",
            "source": "انضباط تصمیم",
        })

    return {
        "ok": True,
        "persisted": False,
        "symbol": symbol,
        "action": action,
        "question": "اگر ۶ ماه بعد این تصمیم شکست خورده باشد، محتمل ترین دلیلش چه بوده است؟",
        "scenarios": scenarios[:5],
        "checklist": [
            "حد ابطال سناریو (چرا از این تصمیم خارج می شوم؟) را قبل از اجرا مشخص کرده ام",
            "تصمیم صرفاً واکنش به یک پیام هیجانی یا صف امروز نیست",
            "حجم تصمیم با ریسک نقدشوندگی نماد متناسب است",
        ],
    }
