"""Codal Detective — surprise scoring & accounting/disclosure anomaly flags.

Strictly informational ("this filing/number looks unusual"), never a buy or
sell signal. Inspects cached/live Codal disclosures, fundamentals snapshots,
corporate actions, and optional pasted financial report text.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from live import codal, fundamentals
from live import config as cfg
from live import db as db_mod

_ANOMALY_PATTERNS: list[tuple[str, str, int, tuple[str, ...]]] = [
    ("auditor_qualified", "اظهارنظر مشروط یا عدم اظهارنظر حسابرس", 30,
     ("مشروط", "عدم اظهار نظر", "عدم اظهارنظر", "تأکید بر مطلب خاص", "بند حسابرس")),
    ("article_141", "اشاره به زیان انباشته / ماده ۱۴۱", 35,
     ("ماده ۱۴۱", "ماده 141", "زیان انباشته", "شمول ماده")),
    ("accounting_change", "تغییر رویه یا طبقه بندی حسابداری", 20,
     ("تغییر روش حسابداری", "تغییر رویه", "تجدید ارائه", "اصلاح حساب")),
    ("amendment", "اصلاحیه اطلاعیه یا پیش بینی", 18,
     ("اصلاحیه", "اصلاح ", "پیرو اطلاعیه")),
    ("material_revision", "تعدیل بااهمیت پیش بینی یا درآمد", 20,
     ("تعدیل با اهمیت", "تعدیل بااهمیت", "تغییر با اهمیت", "شفاف سازی", "افشای اطلاعات با اهمیت")),
    ("halt_or_limit", "توقف نماد یا کنفرانس اطلاع رسانی", 15,
     ("توقف نماد", "تعلیق", "کنفرانس اطلاع رسانی")),
    ("capital_action", "افزایش سرمایه یا تجدید ارزیابی", 12,
     ("افزایش سرمایه", "تجدید ارزیابی", "حق تقدم")),
]

_NUM_RE = re.compile(r"[-+]?\d[\d,٬]*(?:\.\d+)?")
_TRANS_FA = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٬,", "01234567890123456789..")


def _extract_metric(text: str, keywords: tuple[str, ...]) -> float | None:
    norm = str(text or "").translate(_TRANS_FA)
    for line in norm.splitlines():
        if any(kw in line for kw in keywords):
            # pick the last numeric value on that line (ignoring years like 1404/1405 if multiple)
            nums = []
            for m in _NUM_RE.findall(line.replace(",", "")):
                try:
                    v = float(m.rstrip("."))
                    nums.append(v)
                except ValueError:
                    pass
            if nums:
                return nums[-1]
    return None


def analyze_filing_text(
    text: str,
    *,
    symbol: str = "",
    prev_sales: float | None = None,
    prev_cashflow: float | None = None,
    prev_eps: float | None = None,
) -> dict[str, Any]:
    """Analyze pasted Codal filing text for numbers, surprise, and anomalies."""
    raw = str(text or "").strip()
    if not raw:
        return {
            "ok": False,
            "error": "متن اطلاعیه یا صورت مالی برای بررسی خالی است",
            "flags": [],
            "anomaly_score": 0,
        }

    flags: list[dict[str, Any]] = []
    score = 0
    for code, label, weight, kws in _ANOMALY_PATTERNS:
        hits = [kw for kw in kws if kw in raw]
        if hits:
            flags.append({"code": code, "label": label, "weight": weight, "matches": hits})
            score += weight

    sales = _extract_metric(raw, ("درآمد عملیاتی", "فروش خالص", "فروش کل", "فروش"))
    cashflow = _extract_metric(raw, ("جریان نقد عملیاتی", "خالص جریان وجوه نقد ناشی از فعالیت های عملیاتی", "نقد عملیاتی"))
    eps = _extract_metric(raw, ("سود هر سهم", "زیان هر سهم", "EPS", "eps"))
    receivables = _extract_metric(raw, ("حساب های دریافتنی", "مطالبات تجاری"))

    metrics = {
        "sales": sales,
        "operating_cashflow": cashflow,
        "eps": eps,
        "receivables": receivables,
    }

    # Check sales growth vs cashflow divergence
    if sales is not None and cashflow is not None and sales > 0 and cashflow <= 0:
        flags.append({
            "code": "sales_vs_negative_cashflow",
            "label": "فروش مثبت همراه با جریان نقد عملیاتی منفی یا صفر",
            "weight": 25,
            "matches": [f"فروش={sales:,.0f}", f"نقد عملیاتی={cashflow:,.0f}"],
        })
        score += 25

    if (
        sales is not None and prev_sales and prev_sales > 0
        and cashflow is not None and prev_cashflow and prev_cashflow > 0
    ):
        sales_g = (sales / prev_sales) - 1.0
        cf_g = (cashflow / prev_cashflow) - 1.0
        if sales_g >= 0.20 and cf_g <= 0.0:
            flags.append({
                "code": "sales_cashflow_divergence",
                "label": f"رشد فروش ({sales_g*100:.1f}%) بدون رشد جریان نقد عملیاتی ({cf_g*100:.1f}%)",
                "weight": 25,
                "matches": ["واگرایی فروش و نقدینگی"],
            })
            score += 25

    surprise_pct: float | None = None
    if eps is not None and prev_eps not in (None, 0):
        surprise_pct = round(((eps - prev_eps) / abs(prev_eps)) * 100.0, 2)
        if abs(surprise_pct) >= 25.0:
            flags.append({
                "code": "eps_surprise",
                "label": f"غافلگیری سود هر سهم ({surprise_pct:+.1f}% نسبت به دوره قبل)",
                "weight": 20,
                "matches": [f"EPS={eps}", f"قبل={prev_eps}"],
            })
            score += 20

    return {
        "ok": True,
        "symbol": symbol,
        "anomaly_score": min(100, score),
        "severity": "بالا" if score >= 50 else ("متوسط" if score >= 25 else "عادی"),
        "metrics": metrics,
        "eps_surprise_pct": surprise_pct,
        "flags": flags,
        "note": "این بررسی صرفاً ناهنجاری های عددی و متنی گزارش را برجسته می کند و توصیه معامله نیست.",
    }


def scan_codal_anomalies(
    symbols: list[str] | None = None,
    *,
    codal_items: list[dict[str, Any]] | None = None,
    fundamentals_items: list[dict[str, Any]] | None = None,
    db_path: Path | str | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Scan cached or refreshed Codal disclosures + fundamentals + corporate actions."""
    wanted = list(symbols) if symbols else list(cfg.product_universe())
    wanted_set = set(wanted)

    if codal_items is not None:
        items = list(codal_items)
    elif refresh:
        items = list(codal.fetch_news(wanted, days=14).get("items") or [])
    else:
        items = list(codal._load_disk_cache().get("items") or [])

    if fundamentals_items is not None:
        f_items = list(fundamentals_items)
    elif refresh:
        f_items = list(fundamentals.fetch(wanted).get("items") or [])
    else:
        f_items = list((fundamentals._load_cache().get("symbols") or {}).values())

    # Group Codal titles per symbol
    by_sym: dict[str, list[dict[str, Any]]] = {s: [] for s in wanted}
    for it in items:
        sym = str(it.get("symbol") or "").strip()
        if sym in wanted_set:
            by_sym[sym].append(it)

    # Check corporate actions frequency
    ca_counts: dict[str, int] = {}
    try:
        con = db_mod.connect(db_path) if db_path else db_mod.connect()
        try:
            for r in con.execute(
                "SELECT symbol, COUNT(*) AS n FROM corporate_actions GROUP BY symbol"
            ).fetchall():
                ca_counts[str(r["symbol"])] = int(r["n"])
        finally:
            con.close()
    except Exception:                                              # noqa: BLE001, S110
        pass

    fund_by_sym = {str(x.get("symbol") or ""): x for x in f_items if isinstance(x, dict)}

    reports: list[dict[str, Any]] = []
    for sym in wanted:
        filings = by_sym.get(sym) or []
        flags: list[dict[str, Any]] = []
        score = 0
        amendment_count = 0

        for fl in filings:
            title = str(fl.get("title") or "")
            for code, label, weight, kws in _ANOMALY_PATTERNS:
                if any(kw in title for kw in kws):
                    if code == "amendment":
                        amendment_count += 1
                    flags.append({
                        "code": code,
                        "label": label,
                        "title": title,
                        "date": fl.get("jalali_date") or fl.get("date") or "",
                        "url": fl.get("url") or "",
                    })
                    score += weight

        if amendment_count >= 2:
            flags.append({
                "code": "repeated_amendments",
                "label": f"اصلاحیه های پیاپی ({amendment_count} مورد اخیر)",
                "title": "تکرار اصلاحیه ها نیازمند دقت بیشتر",
                "date": "",
                "url": "",
            })
            score += 20

        # Fundamentals surprise: compare P/E against historical median or sector
        f = fund_by_sym.get(sym) or {}
        pe = f.get("pe")
        sector_pe = f.get("sector_median_pe")
        pe_pct = f.get("pe_percentile")
        surprise_note = ""
        if isinstance(pe, (int, float)) and isinstance(sector_pe, (int, float)) and sector_pe > 0:
            ratio = pe / sector_pe
            if ratio >= 1.8 or ratio <= 0.45:
                surprise_note = f"P/E={pe:.1f} در برابر میانه صنعت={sector_pe:.1f}"
                flags.append({
                    "code": "pe_outlier",
                    "label": "انحراف معنادار P/E نسبت به صنعت",
                    "title": surprise_note,
                    "date": "",
                    "url": "",
                })
                score += 15

        if flags or filings:
            reports.append({
                "symbol": sym,
                "anomaly_score": min(100, score),
                "severity": "بالا" if score >= 50 else ("متوسط" if score >= 25 else "عادی"),
                "filings_count": len(filings),
                "amendment_count": amendment_count,
                "corporate_actions_count": ca_counts.get(sym, 0),
                "pe": pe,
                "eps": f.get("eps"),
                "pe_percentile": pe_pct,
                "surprise_note": surprise_note,
                "flags": flags[:8],
            })

    reports.sort(key=lambda r: (-r["anomaly_score"], -r["filings_count"]))
    return {
        "ok": True,
        "count": len(reports),
        "items": reports,
        "note": "کارآگاه کدال صرفاً ناهنجاری ها و اصلاحیه ها را پرچم می زند؛ توصیه معامله نیست.",
    }
