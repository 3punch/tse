"""The user's own paper decision journal.

Why this module exists
----------------------
`live/forward.py` is a *pre-registered study*: it decides for you, on a frozen
schedule, with a frozen scorer, and records the result. That is the right tool
for testing the model, and the wrong tool for the user, because:

* it takes at most one decision every 10 sessions, and only between 20:00 and
  01:00;
* the user cannot write a decision into it at all — there is no path from the UI
  to `forward_journal`;
* every row is the protocol's verdict, not the user's reasoning.

So the product told the user "record your decision, do not trade" and then gave
them no way to record anything. This is that way.

What makes it different from a note
-----------------------------------
A journal entry is only worth keeping if the outcome is filled in **without the
user editing history**. So an entry records what was believed at the time
(price, indicator snapshot, the stated reason, the exit condition) and then the
result is computed later from stored bars, like `forward.resolve` does. Nothing
is estimated, and a row that cannot be resolved says so.

Design rules
------------
* **Paper only.** No order, no broker call, no write to orders/fills/positions.
* **The reason is required.** An entry without a stated reason is a price alert
  with extra steps; the whole value is comparing what you believed to what
  happened.
* **No "did I win".** Outcome is expressed as:
      - the position's own return, and
      - the same return minus the gold sleeve (the benchmark this project uses
        everywhere else, so the number is comparable with `forward.py`).
  A gain that lost to gold is reported as losing to gold.
* **Not-conclusive is a first-class result.** Under 10 resolved entries the
  summary says "not enough", not an encouraging number.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from live.config import ROOT, store_symbols

# Env-overridable so tests never touch runtime_config.
JOURNAL_PATH = Path(os.environ.get(
    "TSE_JOURNAL_PATH", ROOT / "runtime_config" / "journal.json"))

MAX_ENTRIES = 1000
MIN_RESOLVED_FOR_SUMMARY = 10
GOLD_SYMBOL = "عیار"

ACTIONS = {
    "watch": "زیر نظر گرفتن",
    "buy_paper": "خرید کاغذی",
    "avoid": "رد کردن",
}
DISCIPLINE_TAGS = {
    "planned": "طبق برنامه",
    "fomo": "هیجانی / FOMO",
    "revenge": "انتقامی",
    "early_exit": "خروج زودهنگام",
    "rule_break": "نقض قانون شخصی",
}
OUTCOMES = ("open", "resolved", "unresolvable")


class JournalError(ValueError):
    """A rejected entry, with a message meant for the user, in Persian."""


# --------------------------------------------------------------------------
# Storage — atomic, corrupt-tolerant, same shape as the other user files
# --------------------------------------------------------------------------
def load(path: Path | str | None = None) -> dict:
    """Read the journal. A corrupt file degrades to empty rather than raising.

    Raising here would take down the whole tab because one byte flipped. The
    caller is told via `degraded` so the UI can say so instead of silently
    showing an empty journal.
    """
    p = Path(path) if path else JOURNAL_PATH
    empty = {"version": 1, "entries": [], "degraded": False, "path": str(p)}
    if not p.exists():
        return empty
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {**empty, "degraded": True}
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        return {**empty, "degraded": True}
    data.setdefault("version", 1)
    data["degraded"] = False
    data["path"] = str(p)
    return data


def _atomic_write(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {k: v for k, v in data.items() if k not in ("degraded", "path")}
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".json.tmp")
    os.close(fd)
    try:
        Path(tmp).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save(data: dict, path: Path | str | None = None) -> dict:
    p = Path(path) if path else JOURNAL_PATH
    _atomic_write(data, p)
    return {"ok": True, "count": len(data.get("entries") or []), "path": str(p)}


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------
def _entry_id(*parts: str) -> str:
    """Stable id so a double-submit cannot create two entries."""
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def validate(raw: dict, universe: Iterable[str] | None = None) -> dict:
    """Coerce and check one entry. Raises `JournalError` with a Persian reason.

    Every rule here exists because its absence produces an entry that cannot be
    learned from: a missing reason, a forgotten exit condition, a symbol that no
    longer has data.
    """
    if not isinstance(raw, dict):
        raise JournalError("ورودی باید یک شیء باشد")
    uni = set(universe if universe is not None else store_symbols())

    symbol = str(raw.get("symbol") or "").strip()
    if not symbol:
        raise JournalError("نماد لازم است")
    if uni and symbol not in uni:
        raise JournalError("نماد در فهرست پوشش نیست")

    action = str(raw.get("action") or "watch").strip()
    if action not in ACTIONS:
        raise JournalError(f"نوع تصمیم باید یکی از {sorted(ACTIONS)} باشد")

    reason = str(raw.get("reason") or "").strip()
    if len(reason) < 10:
        # Deliberately strict. "because it looks good" is not a reason that can
        # be checked later, so it cannot teach anything later.
        raise JournalError("دلیل باید حداقل ۱۰ نویسه باشد؛ چیزی که بعداً بتوان سنجید")

    condition = raw.get("exit_condition")
    if action == "buy_paper":
        try:
            condition = float(condition)
        except (TypeError, ValueError):
            raise JournalError(
                "برای خرید کاغذی شرط خروج لازم است: قیمتی که اگر پایین تر رفت "
                "تصمیم را باطل می دانی") from None
        if condition <= 0:
            raise JournalError("شرط خروج باید عددی مثبت باشد")

    score = raw.get("score")
    if score is not None:
        try:
            score = float(score)
        except (TypeError, ValueError):
            raise JournalError("امتیاز باید عدد باشد")

    tag = str(raw.get("discipline_tag") or "planned").strip()
    if tag not in DISCIPLINE_TAGS:
        raise JournalError("تگ انضباط معتبر نیست")

    return {
        "symbol": symbol,
        "action": action,
        "reason": reason,
        "exit_condition": condition,
        "horizon_sessions": int(raw.get("horizon_sessions") or 10),
        "score": score,
        "discipline_tag": tag,
        "note": str(raw.get("note") or "")[:500],
    }


def add(data: dict, entry: dict, *, now: datetime | None = None) -> tuple[dict, dict]:
    """Append a validated entry. Returns (journal, entry). Deduplicates by id."""
    entries = list(data.get("entries") or [])
    if len(entries) >= MAX_ENTRIES:
        raise JournalError(f"ژورنال پر است (حداکثر {MAX_ENTRIES} ردیف)")
    stamp = (now or datetime.now()).isoformat(timespec="seconds")
    eid = _entry_id(entry["symbol"], entry["action"], stamp[:10], entry["reason"])
    if any(e.get("id") == eid for e in entries):
        raise JournalError("این تصمیم قبلاً امروز ثبت شده")
    row = {
        "id": eid,
        "decided_at": stamp,
        "symbol": entry["symbol"],
        "action": entry["action"],
        "reason": entry["reason"],
        "exit_condition": entry.get("exit_condition"),
        "horizon_sessions": entry.get("horizon_sessions", 10),
        "score": entry.get("score"),
        "discipline_tag": entry.get("discipline_tag") or "planned",
        "note": entry.get("note", ""),
        "entry_session": None,
        "entry_price": None,
        "exit_session": None,
        "exit_price": None,
        "return_pct": None,
        "gold_return_pct": None,
        "excess_pct": None,
        "mae_pct": None,
        "mfe_pct": None,
        "condition_broken": None,
        "status": "open",
    }
    entries.append(row)
    data = {**data, "entries": entries}
    return data, row


# --------------------------------------------------------------------------
# Resolution — from stored bars, never from an estimate
# --------------------------------------------------------------------------
def _daily_bars(bars_dir: Path, symbol: str
                ) -> tuple[list[tuple[str, float]], list[float | None]]:
    """(session, close) pairs and the session volume beside them, oldest first.

    The two lists are index-aligned by construction: a session whose close is
    missing is dropped from both, so `vols[i]` always belongs to `closes[i]`.
    Volume comes from `live.bars` for the same reason the closes do — one
    implementation of "what is a session" is how two tabs disagree.
    """
    from live import bars as B

    try:
        df = B.load(symbol, bars_dir)
        daily = B.resample(df, "1d")
    except (FileNotFoundError, ValueError):
        return [], []
    if daily is None or daily.empty:
        return [], []
    closes: list[tuple[str, float]] = []
    vols: list[float | None] = []
    for idx, row in daily.iterrows():
        close = row.get("Close")
        if close != close or close is None:          # NaN
            continue
        vol = row.get("Volume")
        closes.append((str(idx)[:10], float(close)))
        vols.append(None if vol is None or vol != vol else float(vol))
    return closes, vols


def _daily_closes(bars_dir: Path, symbol: str) -> list[tuple[str, float]]:
    """(session, close) on the daily timeframe, oldest first.

    Uses `_daily_bars`, which uses `live.bars`, so the session window, the
    06:10 reference stamp and the week anchor are handled the same way the
    rest of the product handles them. A second implementation of "what is a
    session" is how two tabs disagree.
    """
    return _daily_bars(bars_dir, symbol)[0]


def _adjusted_closes(bars_dir: Path, symbol: str
                     ) -> tuple[list[tuple[str, float]], list]:
    """`_compute_adjusted_closes`, remembered until the symbol's file changes.

    Resolving re-read and re-scanned five years of 5-minute bars for *every* open
    entry on *every* save, so saving slowed by about 0.25 s per entry. The key
    carries the file's mtime and size, so refreshed bars are picked up at once.
    Callers must not modify what they get back.
    """
    try:
        st = (Path(bars_dir) / f"{symbol}.parquet").stat()
    except OSError:
        return [], []
    return _cached_closes(str(bars_dir), symbol, st.st_mtime_ns, st.st_size)


@lru_cache(maxsize=256)
def _cached_closes(bars_dir: str, symbol: str, mtime_ns: int, size: int
                   ) -> tuple[list[tuple[str, float]], list]:
    return _compute_adjusted_closes(Path(bars_dir), symbol)


def _compute_adjusted_closes(bars_dir: Path, symbol: str
                             ) -> tuple[list[tuple[str, float]], list]:
    """Closes with detected capital increases removed, plus the moves found.

    Without this, a capital increase reads as a loss. Measured on فملی: a window
    from 2022-07-12 to 2022-08-02 crosses an 12.5% increase and the raw series
    reports **-11.94%** when the share actually returned **+1.33%** — a 13.3
    point error in the number the user is asked to believe about themselves.

    Only detected splits are adjusted. A move that does not snap to a realistic
    ratio is left alone and reported, because dividing by an unknown ratio
    invents a number. Volumes ride along so `CA.scan` can drop the 6-10%
    candidates that happen to fit 8/9 on ordinary volume (see `CA.VOL_MULT`).
    """
    from live import capital_actions as CA

    closes, vols = _daily_bars(bars_dir, symbol)
    if not closes:
        return [], []
    moves = CA.scan(closes, vols=vols)
    return CA.adjust(closes, moves), moves


def merge_resolved(data: dict, resolved: dict) -> dict:
    """Copy finished outcomes from `resolved` into a possibly newer `data`.

    Resolving is slow, so it runs on a snapshot outside the write lock. Only rows
    that are still open here are replaced: an entry added meanwhile is kept, and
    one deleted meanwhile does not come back.
    """
    done = {e.get("id"): e for e in (resolved.get("entries") or [])
            if e.get("status") == "resolved"}
    entries = [done.get(e.get("id"), e) if e.get("status") == "open" else e
               for e in (data.get("entries") or [])]
    return {**data, "entries": entries}


def resolve(data: dict, *, bars_dir: Path | str | None = None,
            today: str | None = None) -> tuple[dict, dict]:
    """Fill in outcomes for open entries using stored daily closes.

    The rule, stated once so it can be argued with:
      entry  = the first session strictly after `decided_at` that has a close
                (you cannot act on a session that already ended)
      exit   = entry + horizon_sessions, or the last available session
      return = exit/entry - 1
      excess = return - the gold sleeve's return over the same two sessions

    Gold is `عیار`, the same benchmark `forward.py` uses, so a number here can
    be compared to a number there. If gold is missing the excess is reported as
    None rather than as zero — "we could not measure" is not "no difference".
    """
    d = Path(bars_dir) if bars_dir else None
    entries = list(data.get("entries") or [])
    counts = {"resolved": 0, "waiting": 0, "unresolvable": 0}
    gold, gold_moves = _adjusted_closes(d, GOLD_SYMBOL) if d else ([], [])
    gold_map = dict(gold)
    gold_sessions = [s for s, _ in gold]

    for e in entries:
        if e.get("status") != "open":
            continue
        closes, moves = _adjusted_closes(d, e["symbol"]) if d else ([], [])
        if not closes:
            # A symbol with no store is not resolvable *yet*; do not burn it.
            counts["waiting"] += 1
            continue
        decided = str(e.get("decided_at") or "")[:10]
        after = [(s, c) for s, c in closes if s > decided]
        if not after:
            counts["waiting"] += 1
            continue
        entry_session, entry_price = after[0]
        horizon = max(1, int(e.get("horizon_sessions") or 10))
        # The window must actually elapse. Clamping the horizon to what is
        # available would report a 5-session result for a 30-session decision —
        # a number that looks like evidence and is not. Wait instead.
        if len(after) - 1 < horizon:
            counts["waiting"] += 1
            continue
        exit_session, exit_price = after[horizon]
        ret = exit_price / entry_price - 1 if entry_price else None

        gold_ret = None
        if entry_session in gold_map and exit_session in gold_map:
            g0, g1 = gold_map[entry_session], gold_map[exit_session]
            gold_ret = g1 / g0 - 1 if g0 else None

        window = after[:horizon + 1]
        win_closes = [c for _, c in window]
        mae_pct = (round((min(win_closes) / entry_price - 1) * 100, 4)
                   if entry_price and win_closes else None)
        mfe_pct = (round((max(win_closes) / entry_price - 1) * 100, 4)
                   if entry_price and win_closes else None)

        condition = e.get("exit_condition")
        broken = None
        if condition is not None:
            # Did the stated exit condition trigger anywhere in the window?
            broken = any(c <= float(condition) for _, c in window)

        e.update({
            "entry_session": entry_session,
            "entry_price": round(entry_price, 4),
            "exit_session": exit_session,
            "exit_price": round(exit_price, 4),
            "return_pct": round(ret * 100, 4) if ret is not None else None,
            "gold_return_pct": round(gold_ret * 100, 4) if gold_ret is not None else None,
            "excess_pct": round((ret - gold_ret) * 100, 4)
            if (ret is not None and gold_ret is not None) else None,
            "mae_pct": mae_pct,
            "mfe_pct": mfe_pct,
            "condition_broken": broken,
            "capital_actions_in_window": [
                m.as_dict() for m in moves
                if entry_session <= m.session <= exit_session
            ],
            "status": "resolved",
        })
        counts["resolved"] += 1

    return {**data, "entries": entries}, counts


# --------------------------------------------------------------------------
# Summary — the part a user reads
# --------------------------------------------------------------------------
def summary(data: dict) -> dict:
    """Aggregate the journal, refusing to flatter a small sample."""
    entries = list(data.get("entries") or [])
    done = [e for e in entries if e.get("status") == "resolved"]
    excess = [e["excess_pct"] for e in done if e.get("excess_pct") is not None]
    rets = [e["return_pct"] for e in done if e.get("return_pct") is not None]
    maes = [e["mae_pct"] for e in done if e.get("mae_pct") is not None]
    mfes = [e["mfe_pct"] for e in done if e.get("mfe_pct") is not None]
    broken = [e for e in done if e.get("condition_broken")]

    by_action: dict[str, dict] = {}
    for action in ACTIONS:
        rows = [e for e in done if e.get("action") == action]
        by_action[action] = {
            "label": ACTIONS[action],
            "resolved": len(rows),
            "mean_excess_pct": round(sum(
                e["excess_pct"] for e in rows if e.get("excess_pct") is not None
            ) / max(1, len([e for e in rows if e.get("excess_pct") is not None])), 3)
            if any(e.get("excess_pct") is not None for e in rows) else None,
        }

    enough = len(excess) >= MIN_RESOLVED_FOR_SUMMARY
    mean_excess = round(sum(excess) / len(excess), 3) if excess else None
    return {
        "ok": True,
        "entries": len(entries),
        "resolved": len(done),
        "open": sum(1 for e in entries if e.get("status") == "open"),
        "unresolvable": sum(1 for e in entries if e.get("status") == "unresolvable"),
        "mean_return_pct": round(sum(rets) / len(rets), 3) if rets else None,
        "mean_excess_pct": mean_excess,
        "mean_mae_pct": round(sum(maes) / len(maes), 3) if maes else None,
        "mean_mfe_pct": round(sum(mfes) / len(mfes), 3) if mfes else None,
        "beat_gold": sum(1 for x in excess if x > 0),
        "lost_to_gold": sum(1 for x in excess if x < 0),
        "conditions_broken": len(broken),
        "by_action": by_action,
        "conclusive": enough,
        "min_for_conclusion": MIN_RESOLVED_FOR_SUMMARY,
        "verdict": _verdict(mean_excess, len(excess)),
        "notice": _notice(len(excess)),
    }


def _verdict(mean_excess: float | None, n: int) -> str:
    if n < MIN_RESOLVED_FOR_SUMMARY:
        return "not_conclusive"
    if mean_excess is None:
        return "not_measurable"
    if mean_excess > 0:
        return "ahead_of_gold"
    if mean_excess < 0:
        return "behind_gold"
    return "even"


def _notice(n: int) -> str:
    if n == 0:
        return ("هنوز تصمیمی به نتیجه نرسیده است. ژورنال با گذشت زمان معنا پیدا "
                "می کند، نه در همان روز. این ابزار معامله نمی کند و سفارشی ثبت نمی کند.")
    if n < MIN_RESOLVED_FOR_SUMMARY:
        return (f"فقط {n} تصمیم به نتیجه رسیده. زیر {MIN_RESOLVED_FOR_SUMMARY} "
                f"نتیجه، هیچ میانگینی معنا ندارد و عدد اینجا فقط برای پیگیری است.")
    return ("نتیجه نسبت به طلا سنجیده می شود، نه نسبت به صفر. سودی که از طلا "
            "عقب بماند در این دفتر باخت حساب می شود. این ابزار فقط کاغذی است.")
