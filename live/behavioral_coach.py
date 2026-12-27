"""Personal Behavioral Coach — Trading DNA & Ghost Trades ('منِ واقعی' vs 'منِ منضبط').

Builds deep behavioral diagnostics strictly from the user's own decision
journal (`live/journal.py`) and local news timestamps (`news_raw`).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from live import db as db_mod
from live import journal as J


def _parse_dt(val: Any) -> datetime | None:
    s = str(val or "").strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s[:19])
    except ValueError:
        return None


def _news_fomo_hits(entries: list[dict], *, db_path: Path | str | None = None) -> int:
    """Count journal entries opened within 24h after a burst of Telegram hype on that symbol."""
    if not entries:
        return 0
    try:
        con = db_mod.connect(db_path) if db_path else db_mod.connect()
    except Exception:                                              # noqa: BLE001
        return 0
    hits = 0
    try:
        for e in entries:
            tag = e.get("discipline_tag") or "planned"
            if tag == "fomo":
                hits += 1
                continue
            dt = _parse_dt(e.get("decided_at") or e.get("created_at"))
            sym = str(e.get("symbol") or "").strip()
            if not dt or not sym:
                continue
            lo = (dt - timedelta(hours=24)).isoformat(timespec="seconds")
            hi = dt.isoformat(timespec="seconds")
            cnt = con.execute(
                "SELECT COUNT(*) FROM news_raw nr"
                " LEFT JOIN news_symbols ns ON ns.channel = nr.channel AND ns.message_id = nr.message_id"
                " WHERE COALESCE(nr.posted_at, '') BETWEEN ? AND ?"
                "   AND (ns.symbol = ? OR nr.text LIKE ?)",
                (lo, hi, sym, f"%{sym}%"),
            ).fetchone()[0]
            if int(cnt or 0) >= 3:
                hits += 1
    except Exception:                                              # noqa: BLE001, S110
        pass
    finally:
        con.close()
    return hits


def analyze_behavior(
    entries: list[dict],
    *,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Compute Trading DNA traits + Ghost Trades comparison."""
    rows = list(entries or [])
    resolved = [e for e in rows if e.get("status") == "resolved" and e.get("return_pct") is not None]

    # 1. Loss Aversion (magnitude of average loss vs average gain & holding through MAE)
    wins = [float(e["return_pct"]) for e in resolved if float(e["return_pct"]) > 0]
    losses = [abs(float(e["return_pct"])) for e in resolved if float(e["return_pct"]) < 0]
    avg_win = round(sum(wins) / len(wins), 2) if wins else 0.0
    avg_loss = round(sum(losses) / len(losses), 2) if losses else 0.0
    loss_aversion_ratio = round(avg_loss / avg_win, 2) if avg_win > 0 and avg_loss > 0 else None

    # 2. Early Profit Exit (comparing actual return vs MFE on early_exit or winning trades)
    early_exits = [e for e in resolved if (e.get("discipline_tag") == "early_exit")]
    mfe_gaps: list[float] = []
    for e in resolved:
        mfe = e.get("mfe_pct")
        ret = e.get("return_pct")
        if mfe is not None and ret is not None and float(mfe) > 0:
            gap = float(mfe) - float(ret)
            if gap > 0:
                mfe_gaps.append(gap)
    avg_left_on_table = round(sum(mfe_gaps) / len(mfe_gaps), 2) if mfe_gaps else None

    # 3. FOMO score (% of entries tag=fomo or within 24h of Telegram burst)
    fomo_count = _news_fomo_hits(rows, db_path=db_path)
    fomo_pct = round(100.0 * fomo_count / len(rows), 1) if rows else 0.0

    # 4. High-volatility degradation (entries whose snapshot ATR% >= 3.5% vs calmer entries)
    high_vol_rets: list[float] = []
    calm_rets: list[float] = []
    for e in resolved:
        snap = e.get("snapshot") or {}
        atr = snap.get("atr_pct")
        ret = float(e["return_pct"])
        if isinstance(atr, (int, float)) and atr >= 0.035:
            high_vol_rets.append(ret)
        elif isinstance(atr, (int, float)):
            calm_rets.append(ret)
    hv_mean = round(sum(high_vol_rets) / len(high_vol_rets), 2) if high_vol_rets else None
    calm_mean = round(sum(calm_rets) / len(calm_rets), 2) if calm_rets else None

    # 5. Ghost Trades ('منِ واقعی' vs 'منِ منضبط')
    ghost_curve: list[dict[str, Any]] = []
    real_cum = 0.0
    disc_cum = 0.0
    for idx, e in enumerate(resolved, 1):
        ret = float(e["return_pct"])
        is_planned = (e.get("discipline_tag") or "planned") == "planned" and not bool(e.get("condition_broken"))
        # Disciplined ghost: the same person, without the impulsive entries.
        # Anything else would invent a result: the journal never recorded an
        # alternative exit, so crediting 75% of MFE to the ghost (the old
        # rule) turned a real -2% into a fictional +15%. Early exits stay
        # exactly as realised; only skipped entries differ.
        if is_planned or e.get("discipline_tag") == "early_exit":
            ghost_ret = ret
        else:
            # Impulsive / FOMO / revenge / rule-break entries are skipped
            ghost_ret = 0.0

        real_cum = round(real_cum + ret, 2)
        disc_cum = round(disc_cum + ghost_ret, 2)
        ghost_curve.append({
            "step": idx,
            "symbol": e.get("symbol"),
            "date": str(e.get("decided_at") or e.get("created_at") or "")[:10],
            "tag": J.DISCIPLINE_TAGS.get(e.get("discipline_tag") or "planned", "طبق برنامه"),
            "real_ret": round(ret, 2),
            "ghost_ret": round(ghost_ret, 2),
            "real_cum": real_cum,
            "disciplined_cum": disc_cum,
        })

    dna_traits: list[dict[str, Any]] = [
        {
            "key": "loss_aversion",
            "label": "زیان گریزی (میانگین ضرر به سود)",
            "value": loss_aversion_ratio,
            "status": (
                "هشدار" if (loss_aversion_ratio is not None and loss_aversion_ratio > 1.3)
                else ("متعادل" if loss_aversion_ratio is not None else "داده کم")
            ),
            "detail": (
                f"میانگین ضرر {avg_loss}% در برابر میانگین سود {avg_win}%"
                if resolved else "پس از حل شدن چند تصمیم محاسبه می شود."
            ),
        },
        {
            "key": "early_exit",
            "label": "خروج زودهنگام از سود",
            "value": len(early_exits),
            "status": "نیازمند توجه" if (len(early_exits) >= 2 or (avg_left_on_table or 0) > 4.0) else "کنترل شده",
            "detail": (
                f"{len(early_exits)} خروج زودهنگام ثبت شده؛ میانگین فاصله تا سقف دوره (MFE): {avg_left_on_table}%"
                if avg_left_on_table is not None else "داده MFE کافی ثبت نشده است."
            ),
        },
        {
            "key": "fomo",
            "label": "ورود تحت تأثیر هیجان خبر (FOMO)",
            "value": fomo_pct,
            "status": "بالا" if fomo_pct >= 35.0 else ("متوسط" if fomo_pct >= 15.0 else "پایین"),
            "detail": f"{fomo_count} تصمیم از {len(rows)} مورد همزمان با برچسب FOMO یا موج خبری بوده است.",
        },
        {
            "key": "volatility_sensitivity",
            "label": "عملکرد در روز های پرنوسان",
            "value": hv_mean,
            "status": (
                "افت عملکرد" if (hv_mean is not None and calm_mean is not None and hv_mean < calm_mean - 1.5)
                else ("پایدار" if hv_mean is not None else "داده کم")
            ),
            "detail": (
                f"بازده میانگین در روز پرنوسان {hv_mean:+.2f}% در برابر روز آرام {calm_mean:+.2f}%"
                if (hv_mean is not None and calm_mean is not None)
                else "برای مقایسه به چند تصمیم در روز های پرنوسان و آرام نیاز است."
            ),
        },
    ]

    gap = round(disc_cum - real_cum, 2)
    return {
        "ok": True,
        "total_entries": len(rows),
        "resolved_entries": len(resolved),
        "dna": dna_traits,
        "ghost_trades": {
            "real_total_pct": real_cum,
            "disciplined_total_pct": disc_cum,
            "discipline_gap_pct": gap,
            "curve": ghost_curve,
            "summary": (
                f"فاصله «منِ منضبط» با «منِ واقعی» در تصمیم های حل شده: {gap:+.2f}% "
                f"(واقعی {real_cum:+.2f}% در برابر منضبط {disc_cum:+.2f}%)."
                if resolved else "حداقل یک تصمیم حل شده برای رسم معاملات شبح لازم است."
            ),
        },
        "ghost_method": ("«منِ منضبط» فرضی است: تصمیم‌های هیجانی، انتقامی و نقض‌قانون را "
                         "انجام نمی‌دهد و بقیه دقیقاً با نتیجهٔ واقعی خودتان شمرده می‌شوند؛ "
                         "هیچ سود خیالی از سقف میانهٔ راه (MFE) به آن اضافه نمی‌شود."),
        "note": "مربی رفتاری فقط الگو های تصمیم خود شما را تحلیل می کند و هیچ توصیه معامله ای نمی دهد.",
    }
