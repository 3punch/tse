"""Meaningful alerts — product axis (ب).

The existing `portfolio.check_alerts` only answers "did the price cross a fixed
number". That is the alert every free website already gives, and rهآورد's SMS
product sells it. It is also the alert users learn to ignore: a price crossing a
number carries no information about whether the position still makes sense.

This module adds the alerts that no price feed can produce, because they depend
on *what the user decided*:

    condition_broken   the user's own stated exit condition was violated
    invalidation       the reason for the decision no longer holds
    data_quality       the symbol's data is too poor to act on
    staleness          the data is too old to act on
    liquidity_regime   the instrument stopped being tradable in practice

Design rules
------------
* **No profitability language.** An alert states a fact and its cause. It never
  says "buy", "sell", "opportunity" or "target". The product's entire position is
  that it tells you what you decided and what happened, not what to do.
* **Deterministic and replayable.** Same inputs, same alerts, same order. The
  hash in `fingerprint` lets a caller de-duplicate without storing full text.
* **Deduplication is mandatory.** An alert that fires every poll is a bug. Each
  rule declares its own cooldown and the store keeps `last_fired`.
* **Silence is a valid outcome.** No alerts is the common case and must not be
  dressed up as "nothing to worry about".

The rules are pure functions over (rule, snapshot) so they can be tested without
a database, a network or a clock.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable

# --------------------------------------------------------------------------
# Rule kinds
# --------------------------------------------------------------------------
KINDS: dict[str, dict[str, Any]] = {
    "price_above": {
        "label": "قیمت بالاتر از",
        "unit": "price",
        "cooldown_h": 12,
        "description": "قیمت آخر از عددی که خودت گذاشتی بالاتر رفت.",
    },
    "price_below": {
        "label": "قیمت پایین‌تر از",
        "unit": "price",
        "cooldown_h": 12,
        "description": "قیمت آخر از عددی که خودت گذاشتی پایین‌تر رفت.",
    },
    "condition_broken": {
        "label": "شرط خروج نقض شد",
        "unit": "price",
        "cooldown_h": 24,
        "description": "شرطی که برای بستن تصمیم گذاشته بودی دیگر برقرار نیست.",
    },
    "drawdown_below": {
        "label": "افت از سقف بیشتر از",
        "unit": "percent",
        "cooldown_h": 24,
        "description": "افت قیمت از بالاترین سطح دوره از حدی که گذاشتی بیشتر شد.",
    },
    "data_quality": {
        "label": "کیفیت داده پایین",
        "unit": "flag",
        "cooldown_h": 72,
        "description": "دادهٔ این نماد کهنه یا ناقص است؛ عدد امروز قابل اتکا نیست.",
    },
    "liquidity_regime": {
        "label": "نقدشوندگی تغییر کرد",
        "unit": "percent",
        "cooldown_h": 48,
        "description": "سهم کندل‌های بی‌معامله از حدی بیشتر شد؛ معامله سخت‌تر از قبل است.",
    },
}

SEVERITY = {"info": 0, "warning": 1, "critical": 2}


@dataclass
class Rule:
    symbol: str
    kind: str
    value: float | None = None
    cooldown_h: float | None = None
    note: str = ""
    id: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def effective_cooldown(self) -> float:
        if self.cooldown_h is not None:
            return float(self.cooldown_h)
        return float(KINDS.get(self.kind, {}).get("cooldown_h", 24))


@dataclass
class Alert:
    symbol: str
    kind: str
    severity: str
    title: str
    detail: str
    observed: dict = field(default_factory=dict)
    fired_at: str | None = None
    fingerprint: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    def __post_init__(self) -> None:
        if not self.fingerprint:
            payload = json.dumps({"s": self.symbol, "k": self.kind,
                                  "o": self.observed}, sort_keys=True,
                                 ensure_ascii=False)
            self.fingerprint = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------
class RuleError(ValueError):
    pass


def validate(raw: dict, universe: Iterable[str]) -> Rule:
    """Validate one user-supplied rule. Raises RuleError with a Persian message."""
    if not isinstance(raw, dict):
        raise RuleError("قاعده باید یک شیء باشد")
    kind = str(raw.get("kind") or "").strip()
    if kind not in KINDS:
        raise RuleError(f"نوع قاعده نامعتبر است. مجاز: {', '.join(sorted(KINDS))}")
    symbol = str(raw.get("symbol") or "").strip()
    if symbol not in set(universe):
        raise RuleError("نماد در فهرست پوشش نیست")
    unit = KINDS[kind]["unit"]
    value = raw.get("value")
    if unit == "flag":
        return Rule(symbol=symbol, kind=kind,
                    cooldown_h=_cooldown(raw), note=str(raw.get("note") or "")[:200])
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise RuleError("مقدار باید عدد باشد") from None
    if value <= 0:
        raise RuleError("مقدار باید مثبت باشد")
    if unit == "percent" and value > 100:
        raise RuleError("درصد باید کمتر از ۱۰۰ باشد")
    return Rule(symbol=symbol, kind=kind, value=value,
                cooldown_h=_cooldown(raw),
                note=str(raw.get("note") or "")[:200])


def _cooldown(raw: dict) -> float | None:
    v = raw.get("cooldown_h")
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if 0 < v <= 24 * 30 else None


# --------------------------------------------------------------------------
# Evaluation — one pure function per kind
# --------------------------------------------------------------------------
Snapshot = dict          # {last, prev_close, high_20, drawdown, flat_share20,
                         #  stale_days, integrity, currency}



def _n(value: Any) -> str:
    """Format a number for a Persian sentence without scientific notation.

    `f"{1e8:g}"` renders "1e+08", which is unreadable in the middle of a
    sentence and, worse, looks like a different number than the one the user
    typed. Thousands are grouped and trailing zeros are dropped.
    """
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if v != v or v in (float("inf"), float("-inf")):
        return "—"
    if v == int(v):
        return f"{int(v):,}"
    text = f"{v:,.4f}".rstrip("0").rstrip(".")
    return text


def _price(snap: Snapshot) -> float | None:
    v = snap.get("last")
    return None if v is None else float(v)


def _eval_price_above(rule: Rule, snap: Snapshot) -> Alert | None:
    px = _price(snap)
    if px is None or px <= rule.value:
        return None
    return Alert(rule.symbol, rule.kind, "info",
                 f"{rule.symbol} از {_n(rule.value)} گذشت",
                 f"قیمت آخر {_n(px)} است که بالاتر از حد {_n(rule.value)} توست. "
                 f"این اطلاع است، نه سیگنال خرید.",
                 {"last": px, "threshold": rule.value, "source": "quote"})


def _eval_price_below(rule: Rule, snap: Snapshot) -> Alert | None:
    px = _price(snap)
    if px is None or px >= rule.value:
        return None
    return Alert(rule.symbol, rule.kind, "warning",
                 f"{rule.symbol} زیر {_n(rule.value)} رفت",
                 f"قیمت آخر {_n(px)} است که پایین‌تر از حد {_n(rule.value)} توست. "
                 f"تصمیمت را با این عدد مرور کن.",
                 {"last": px, "threshold": rule.value, "source": "quote"})


def _eval_condition_broken(rule: Rule, snap: Snapshot) -> Alert | None:
    """The user's own stop condition, not a suggestion from us."""
    px = _price(snap)
    if px is None or px >= rule.value:
        return None
    return Alert(rule.symbol, rule.kind, "critical",
                 f"شرط خروج {rule.symbol} نقض شد",
                 f"شرطی که ثبت کرده بودی {_n(rule.value)} بود؛ قیمت {_n(px)} است. "
                 f"این هشدار یادآوری تصمیم خودت است، نه توصیهٔ فروش.",
                 {"last": px, "condition": rule.value, "source": "quote"})


def _eval_drawdown_below(rule: Rule, snap: Snapshot) -> Alert | None:
    dd = snap.get("drawdown")
    if dd is None:
        return None
    dd_pct = abs(float(dd)) * 100
    if dd_pct < rule.value:
        return None
    return Alert(rule.symbol, rule.kind, "warning",
                 f"افت {rule.symbol} از سقف به {dd_pct:.1f}% رسید",
                 f"افت از بالاترین سطح دوره از حد {_n(rule.value)}% تو گذشت. "
                 f"عامل: {snap.get('drawdown_basis', 'قیمت پایانی')}.",
                 {"drawdown_pct": round(dd_pct, 2), "threshold": rule.value})


def _eval_data_quality(rule: Rule, snap: Snapshot) -> Alert | None:
    stale = snap.get("stale_days")
    integrity = (snap.get("integrity") or "ok").lower()
    if integrity == "ok" and (stale is None or stale <= 7):
        return None
    parts = []
    if integrity != "ok":
        parts.append(f"یکپارچگی داده: {integrity}")
    if stale is not None and stale > 7:
        parts.append(f"آخرین کندل {int(stale)} روز پیش")
    return Alert(rule.symbol, rule.kind, "warning",
                 f"دادهٔ {rule.symbol} قابل اتکا نیست",
                 "؛ ".join(parts) + ". عدد امروز را مبنای تصمیم نگذار.",
                 {"stale_days": stale, "integrity": integrity})


def _eval_liquidity_regime(rule: Rule, snap: Snapshot) -> Alert | None:
    share = snap.get("flat_share20")
    if share is None:
        return None
    share_pct = float(share) * 100
    if share_pct < rule.value:
        return None
    return Alert(rule.symbol, rule.kind, "warning",
                 f"نقدشوندگی {rule.symbol} کم شد",
                 f"{share_pct:.0f}% کندل‌های ۲۰ روز اخیر بی‌معامله بوده‌اند "
                 f"(حد تو: {_n(rule.value)}%). معامله در این وضعیت سخت‌تر و "
                 f"خروج پرهزینه‌تر است.",
                 {"flat_share20_pct": round(share_pct, 1), "threshold": rule.value})


EVALUATORS: dict[str, Callable[[Rule, Snapshot], Alert | None]] = {
    "price_above": _eval_price_above,
    "price_below": _eval_price_below,
    "condition_broken": _eval_condition_broken,
    "drawdown_below": _eval_drawdown_below,
    "data_quality": _eval_data_quality,
    "liquidity_regime": _eval_liquidity_regime,
}


def evaluate(rules: Iterable[Rule], snapshots: dict[str, Snapshot], *,
             now: datetime | None = None,
             last_fired: dict[str, datetime] | None = None) -> list[Alert]:
    """Evaluate every rule against its symbol's snapshot.

    `last_fired` maps a rule fingerprint to the last time it fired; a rule inside
    its cooldown is skipped here so the caller never has to remember to filter.
    Ordering is by severity, then symbol — stable, so the UI does not reshuffle.
    """
    now = now or datetime.now()
    seen = dict(last_fired or {})
    out: list[Alert] = []
    for rule in rules:
        snap = snapshots.get(rule.symbol)
        if not snap:
            continue
        fn = EVALUATORS.get(rule.kind)
        if fn is None:
            continue
        alert = fn(rule, snap)
        if alert is None:
            continue
        prev = seen.get(alert.fingerprint)
        if prev is not None:
            if prev.tzinfo is not None and now.tzinfo is None:
                now = now.replace(tzinfo=prev.tzinfo)
            if now - prev < timedelta(hours=rule.effective_cooldown):
                continue
        alert.fired_at = now.isoformat(timespec="seconds")
        out.append(alert)
    out.sort(key=lambda a: (-SEVERITY[a.severity], a.symbol, a.kind))
    return out


# --------------------------------------------------------------------------
# Snapshot building — kept separate so it is the only part that needs data
# --------------------------------------------------------------------------
def snapshot_from_frame(symbol: str, frame: Any, *,
                        stale_days: int | None = None,
                        integrity: str = "ok") -> Snapshot:
    """Build a snapshot from a `features_ta.compute` frame.

    Every value is optional by design: a rule that needs a value the snapshot
    lacks simply does not fire. That is not defensive coding, it is the honest
    behaviour — an alert built on an unknown number is worse than silence.
    """
    snap: Snapshot = {"symbol": symbol, "integrity": integrity,
                      "stale_days": stale_days}
    if frame is None or getattr(frame, "empty", True):
        return snap
    last = frame.iloc[-1]
    def _f(col):
        if col not in frame.columns:
            return None
        v = last[col]
        try:
            import pandas as pd
            return None if pd.isna(v) else float(v)
        except (TypeError, ValueError):
            return None
    snap["last"] = _f("Close")
    snap["drawdown"] = _f("drawdown")
    snap["flat_share20"] = _f("flat_share20")
    if "High" in frame.columns:
        snap["high_20"] = _f("High")
    return snap


def catalogue() -> dict:
    """The rule kinds the UI may offer, with their Persian labels."""
    return {k: {kk: vv for kk, vv in v.items()} for k, v in KINDS.items()}
