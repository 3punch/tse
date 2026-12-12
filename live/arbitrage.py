"""Read-only arbitrage detector for the Iranian market.

Two questions, both answered from a snapshot file rather than by placing orders:

1. ETF market price vs NAV, with the 2% gap and 10 bn IRR liquidity filters.
2. IME gold certificate vs the free-market 18k price converted to 995.

The module never imports the broker/OMS layer. Its output is a *screening*
result, not an executable order. Data freshness is part of the verdict: a gap
older than five minutes is reported as stale and cannot be an opportunity.

Snapshot format (prices and volumes in IRR)::

    {
      "as_of": "2026-12-12T11:50:00+03:30",
      "etfs": [
        {"symbol": "عیار", "name": "صندوق طلای عیار",
         "market_price": 123000, "nav": 120000,
         "volume_irr": 25000000000, "cost_pct": 0.6}
      ],
      "gold": {
        "ime_certificate_price": 123000000,
        "free_market_18k": 100000000,
        "ime_volume_irr": 25000000000,
        "fee_pct": 0.5, "spread_pct": 2.0, "tax_pct": 0.0
      }
    }

The default path is ``runtime_config/arbitrage_input.json``. If it is absent,
the API returns a data-unavailable result instead of inventing prices.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Tehran")
INPUT_PATH = Path(os.environ.get(
    "TSE_ARBITRAGE_INPUT", Path(__file__).resolve().parent.parent
    / "runtime_config" / "arbitrage_input.json"))

STALE_AFTER = timedelta(minutes=5)
ETF_MIN_GAP_PCT = 2.0
ETF_MIN_VOLUME_IRR = 10_000_000_000
GOLD_MIN_NET_PCT = 1.5
GOLD_MIN_VOLUME_IRR = 10_000_000_000
ETF_DEFAULT_COST_PCT = 0.6
GOLD_DEFAULT_FEE_PCT = 0.5
GOLD_DEFAULT_SPREAD_PCT = 2.0
GOLD_DEFAULT_TAX_PCT = 0.0
GOLD_PURITY_RATIO = 995 / 750

NOTICE = (
    "این خروجی فقط تشخیص است، نه سفارش و نه توصیهٔ خرید/فروش. "
    "هر عدد باید با کارمزد، اسپرد و محدودیت‌های اجرایی همان لحظه بازبینی شود."
)


def _num(value) -> float | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_as_of(raw) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def _stale(as_of: datetime | None, now: datetime) -> tuple[bool, float | None]:
    if as_of is None:
        return True, None
    age = (now - as_of).total_seconds()
    return age > STALE_AFTER.total_seconds() or age < -60, round(age, 1)


def _flags(*, stale: bool, volume: float | None, direction: str) -> list[str]:
    out: list[str] = ["PRICE_LIMIT_RISK"]
    if direction == "SELL_UNDERLYING":
        out.append("SHORT_SELLING_LIMITED")
    if volume is not None and volume < ETF_MIN_VOLUME_IRR:
        out.append("LOW_LIQUIDITY")
    if stale:
        out.append("STALE_DATA")
    return out


def _etf_item(row: dict, *, now: datetime, as_of: datetime | None,
              stale: bool) -> dict | None:
    symbol = str(row.get("symbol") or "").strip()
    market = _num(row.get("market_price"))
    nav = _num(row.get("nav"))
    volume = _num(row.get("volume_irr"))
    if not symbol or market is None or nav is None or nav <= 0:
        return None
    gap = (market - nav) / nav * 100
    direction = ("SELL_UNDERLYING" if gap > 0 else
                 "BUY_UNDERLYING" if gap < 0 else "NONE")
    cost = _num(row.get("cost_pct"))
    cost = ETF_DEFAULT_COST_PCT if cost is None else max(0.0, cost)
    net = abs(gap) - cost
    flags = _flags(stale=stale, volume=volume, direction=direction)
    opportunity = abs(gap) > ETF_MIN_GAP_PCT and (
        volume is not None and volume > ETF_MIN_VOLUME_IRR) and not stale
    if opportunity and direction == "SELL_UNDERLYING":
        note = ("صرف ETF نسبت به NAV؛ فروش فقط با واحدهای موجود ممکن است. "
                "فروش استقراضی محدود است و شکاف ممکن است تا تسویهٔ T+2 باز بماند.")
    elif opportunity:
        note = ("کسر ETF نسبت به NAV؛ خرید در صورت وجود نقدشوندگی، با توجه به "
                "تأخیر تسویه و ریسک باز شدن شکاف.")
    else:
        reasons = []
        if abs(gap) <= ETF_MIN_GAP_PCT:
            reasons.append("شکاف کمتر از ۲٪")
        if volume is None:
            reasons.append("حجم نامشخص")
        elif volume <= ETF_MIN_VOLUME_IRR:
            reasons.append("حجم کمتر از ۱۰ میلیارد ریال")
        if stale:
            reasons.append("داده کهنه‌تر از ۵ دقیقه")
        note = "؛ ".join(reasons) or "شرط ورود برقرار نیست"
    return {
        "timestamp": now.isoformat(timespec="seconds"),
        "strategy": "ETF_NAV",
        "instrument": symbol,
        "name": str(row.get("name") or ""),
        "opportunity": bool(opportunity),
        "direction": direction,
        "market_price": round(market, 2),
        "fair_value": round(nav, 2),
        "gap_percent": round(gap, 4),
        "net_profit_percent": round(net, 4),
        "cost_assumption_pct": round(cost, 4),
        "risk_flags": flags,
        "execution_notes": note,
    }


def _gold_item(gold: dict, *, now: datetime, as_of: datetime | None,
               stale: bool) -> dict | None:
    ime = _num(gold.get("ime_certificate_price"))
    free18 = _num(gold.get("free_market_18k"))
    volume = _num(gold.get("ime_volume_irr"))
    if ime is None or free18 is None or free18 <= 0:
        return None
    fair = free18 * GOLD_PURITY_RATIO
    gap = (ime - fair) / fair * 100
    direction = ("SELL_UNDERLYING" if gap > 0 else
                 "BUY_UNDERLYING" if gap < 0 else "NONE")
    fee = _num(gold.get("fee_pct"))
    spread = _num(gold.get("spread_pct"))
    tax = _num(gold.get("tax_pct"))
    fee = GOLD_DEFAULT_FEE_PCT if fee is None else max(0.0, fee)
    spread = GOLD_DEFAULT_SPREAD_PCT if spread is None else max(0.0, spread)
    tax = GOLD_DEFAULT_TAX_PCT if tax is None else max(0.0, tax)
    costs = fee + spread + tax
    net = abs(gap) - costs
    flags = _flags(stale=stale, volume=volume, direction=direction)
    opportunity = net > GOLD_MIN_NET_PCT and (
        volume is not None and volume > GOLD_MIN_VOLUME_IRR) and not stale
    if opportunity and direction == "SELL_UNDERLYING":
        note = ("گواهی از بازار آزاد گران‌تر است؛ فروش گواهی/خرید طلا فقط با "
                "موجودی و با احتساب کارمزد، اسپرد و مالیات اجرت معنا دارد.")
    elif opportunity:
        note = ("گواهی از بازار آزاد ارزان‌تر است؛ خرید گواهی و پوشش در بازار "
                "آزاد، با توجه به تأخیر تسویه و ریسک نقدشوندگی.")
    else:
        reasons = []
        if net <= GOLD_MIN_NET_PCT:
            reasons.append("سود خالص کمتر از ۱٫۵٪")
        if volume is None:
            reasons.append("حجم نامشخص")
        elif volume <= GOLD_MIN_VOLUME_IRR:
            reasons.append("حجم کمتر از ۱۰ میلیارد ریال")
        if stale:
            reasons.append("داده کهنه‌تر از ۵ دقیقه")
        note = "؛ ".join(reasons) or "شرط ورود برقرار نیست"
    return {
        "timestamp": now.isoformat(timespec="seconds"),
        "strategy": "GOLD",
        "instrument": "گواهی سپردهٔ شمش طلا",
        "name": "IME gold certificate",
        "opportunity": bool(opportunity),
        "direction": direction,
        "market_price": round(ime, 2),
        "fair_value": round(fair, 2),
        "gap_percent": round(gap, 4),
        "net_profit_percent": round(net, 4),
        "cost_assumption_pct": round(costs, 4),
        "risk_flags": flags,
        "execution_notes": note,
    }


def _empty(missing: list[str], errors: list[str], now: datetime,
           reason: str) -> dict:
    return {
        "ok": True,
        "ready": False,
        "generated_at": now.isoformat(timespec="seconds"),
        "items": [],
        "summary": {"opportunities": 0, "screened": 0, "stale": True},
        "data_status": {
            "as_of": None,
            "age_seconds": None,
            "stale": True,
            "threshold_seconds": int(STALE_AFTER.total_seconds()),
            "missing": missing,
            "errors": errors,
        },
        "reason": reason,
        "notice": NOTICE,
    }


def scan(path: Path | str | None = None,
         now: datetime | None = None) -> dict:
    """Read one snapshot and return screening rows. Never places an order."""
    now = (now or datetime.now(TZ))
    if now.tzinfo is None:
        now = now.replace(tzinfo=TZ)
    now = now.astimezone(TZ)

    source = Path(path) if path else INPUT_PATH
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _empty(
            ["etf_nav", "ime_gold"], [],
            now,
            f"فایل ورودی پیدا نشد: {source.name}. "
            "دادهٔ ETF/NAV و گواهی طلا باید از MCPها در این فایل نوشته شود.",
        )
    except (OSError, ValueError) as exc:
        return _empty(
            ["etf_nav", "ime_gold"], [f"{type(exc).__name__}: {exc}"],
            now, "فایل ورودی قابل خواندن نیست.",
        )
    if not isinstance(raw, dict):
        return _empty(["etf_nav", "ime_gold"], ["payload must be an object"],
                      now, "ساختار ورودی معتبر نیست.")

    as_of = _parse_as_of(raw.get("as_of"))
    stale, age = _stale(as_of, now)
    etfs = raw.get("etfs")
    etfs = etfs if isinstance(etfs, list) else []
    gold = raw.get("gold") if isinstance(raw.get("gold"), dict) else None
    missing = []
    if not etfs:
        missing.append("etf_nav")
    if not gold:
        missing.append("ime_gold")

    items = []
    errors = []
    for row in etfs:
        if not isinstance(row, dict):
            errors.append("etf row is not an object")
            continue
        item = _etf_item(row, now=now, as_of=as_of, stale=stale)
        if item is None:
            errors.append(f"etf row incomplete: {row.get('symbol') or '?'}")
        else:
            items.append(item)
    if gold:
        item = _gold_item(gold, now=now, as_of=as_of, stale=stale)
        if item is None:
            errors.append("gold row incomplete")
        else:
            items.append(item)

    return {
        "ok": True,
        "ready": bool(items),
        "generated_at": now.isoformat(timespec="seconds"),
        "items": items,
        "summary": {
            "opportunities": sum(1 for x in items if x["opportunity"]),
            "screened": len(items),
            "stale": bool(stale),
        },
        "data_status": {
            "as_of": as_of.isoformat(timespec="seconds") if as_of else None,
            "age_seconds": age,
            "stale": bool(stale),
            "threshold_seconds": int(STALE_AFTER.total_seconds()),
            "missing": missing,
            "errors": errors,
        },
        "reason": "" if items else "داده‌ای برای اسکن نبود.",
        "notice": NOTICE,
    }
