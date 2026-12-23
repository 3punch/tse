"""Market breadth and a self-built index from the symbols we actually hold.

Why this exists
---------------
The product could show a symbol's price but not answer "is the whole market
going up today, or is this one name swimming against it?". Every comparable
product answers that from a licensed index feed. We do not have one, and the
honest response is not to scrape somebody else's number -- it is to compute the
statistic from our own constituency and say exactly which one it is.

Two rules keep this honest:

1. **Say what the universe is.** Breadth is computed over the symbols with a
   usable bar on that session, carried in the payload as `n_used` / `n_total`.
   A breadth of 70% over 20 of 34 names is not the same claim as over 34.
2. **Never imply the official index.** The composite here is an *equal-weight*
   index of our own constituents, chain-linked from 1000. It answers "how did
   our coverage move", not "what did شاخص کل do". The field names and the
   Persian labels say so, and `official_index` is deliberately absent.

Everything is computed from `bars_daily`, which stores the exchange's `ref`
(reference) price alongside the close. Using the traded close against the
previous `ref` is what makes the session move comparable across symbols: a
split shows up in both, so an unadjusted jump cannot masquerade as a rally.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: A session needs at least this share of the universe to be reported as a
#: whole-market reading. Below it the payload is marked `partial` and the UI is
#: expected to say so rather than present a thin day as the market.
QUORUM = 0.5

#: The index is chain-linked from this value on its first session, like a
#: conventional price index. Arbitrary but conventional, and stated in the DDL.
BASE_VALUE = 1000.0


@dataclass(frozen=True)
class SessionBreadth:
    """One session's cross-section."""

    date: int                      # YYYYMMDD, the exchange's own d_even
    advancing: int
    declining: int
    unchanged: int
    limit_up: int
    limit_down: int
    median_move_pct: float | None
    mean_move_pct: float | None
    traded_value_rial: float
    n_used: int
    n_total: int

    @property
    def decided(self) -> int:
        """Names that moved either way; unchanged names carry no signal."""
        return self.advancing + self.declining

    @property
    def ratio(self) -> float | None:
        """Advancing share of the names that actually moved.

        None when nothing moved: 0/0 is not "0% advancing", it is "no
        information", and reporting it as 0% would read as a crash.
        """
        return round(self.advancing / self.decided, 4) if self.decided else None

    @property
    def quorum_met(self) -> bool:
        return self.n_total > 0 and self.n_used / self.n_total >= QUORUM

    def as_dict(self) -> dict[str, Any]:
        return {
            "date": _iso(self.date),
            "d_even": self.date,
            "advancing": self.advancing,
            "declining": self.declining,
            "unchanged": self.unchanged,
            "limit_up": self.limit_up,
            "limit_down": self.limit_down,
            "advance_ratio": self.ratio,
            "median_move_pct": self.median_move_pct,
            "mean_move_pct": self.mean_move_pct,
            "traded_value_rial": self.traded_value_rial,
            "n_used": self.n_used,
            "n_total": self.n_total,
            "quorum_met": self.quorum_met,
            "partial": not self.quorum_met,
        }


def _iso(d_even: int) -> str:
    s = str(int(d_even))
    return f"{s[:4]}-{s[4:6]}-{s[6:]}" if len(s) == 8 else s


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return round(ordered[mid], 2)
    return round((ordered[mid - 1] + ordered[mid]) / 2.0, 2)


def _limit_pct(symbol_band: float) -> float:
    return symbol_band


def session_breadth(con, d_even: int, *, band: float = 0.05,
                    n_total: int | None = None) -> SessionBreadth:
    """Cross-section for one `d_even`, computed from `bars_daily`.

    `close` against the *previous session's* `ref` is the move. When `ref` is
    missing on the row (some backfilled sessions) the previous close is used,
    and the row is still counted -- but a name with no prior observation at all
    is skipped rather than counted as unchanged.
    """
    # The session's own `ref` IS the reference price for that session -- the
    # previous close, already adjusted by the exchange for any split. Comparing
    # close against it is the definition of the day's move, and it is the only
    # comparison that survives a corporate action: after a 2-for-1 split both
    # `close` and `ref` halve, so the move reads 0% rather than -50%.
    #
    # Using the *previous row's* ref instead (the first version here) shifted
    # every move by one session and inflated the whole series.
    #
    # `prev_close` is only a fallback for rows that carry no ref at all.
    rows = con.execute(
        "WITH cur AS ("
        "  SELECT ins_code, close, ref, value FROM bars_daily WHERE d_even = ?"
        "), prev AS ("
        "  SELECT ins_code, MAX(prior_d) AS d FROM ("
        "    SELECT ins_code, d_even AS prior_d FROM bars_daily WHERE d_even < ?"
        "  ) GROUP BY ins_code"
        "), prior AS ("
        "  SELECT b.ins_code, b.close AS prev_close"
        "  FROM bars_daily b JOIN prev p"
        "    ON p.ins_code = b.ins_code AND p.d = b.d_even"
        ")"
        " SELECT c.close, c.ref, c.value, p.prev_close"
        " FROM cur c LEFT JOIN prior p ON p.ins_code = c.ins_code"
        " WHERE COALESCE(c.value,0) > 0 OR COALESCE(c.close,0) <> COALESCE(c.ref,0)",
        (d_even, d_even)).fetchall()

    if n_total is None:
        n_total = con.execute(
            "SELECT COUNT(*) FROM instruments").fetchone()[0]

    advancing = declining = unchanged = 0
    limit_up = limit_down = 0
    moves: list[float] = []
    traded = 0.0
    used = 0

    for close, ref, value, prev_close in rows:
        traded += float(value or 0.0)
        # Prefer the session's own reference price; fall back to the previous
        # close only when it is missing.
        base = ref if ref else prev_close
        if not close or not base or base <= 0:
            continue                       # no prior observation: not "flat"
        move = float(close) / float(base) - 1.0
        used += 1
        moves.append(move * 100.0)
        if move > 0:
            advancing += 1
        elif move < 0:
            declining += 1
        else:
            unchanged += 1
        if move >= band - 1e-9:
            limit_up += 1
        elif move <= -band + 1e-9:
            limit_down += 1

    mean = round(sum(moves) / len(moves), 2) if moves else None
    return SessionBreadth(
        date=int(d_even), advancing=advancing, declining=declining,
        unchanged=unchanged, limit_up=limit_up, limit_down=limit_down,
        median_move_pct=_median(moves), mean_move_pct=mean,
        traded_value_rial=round(traded, 2), n_used=used, n_total=int(n_total),
    )


def _last_sessions(con, limit: int) -> list[int]:
    """Sessions with at least one usable (traded) row, newest first."""
    return [r[0] for r in con.execute(
        "SELECT d_even FROM bars_daily"
        " WHERE COALESCE(value,0) > 0 OR COALESCE(close,0) <> COALESCE(ref,0)"
        " GROUP BY d_even ORDER BY d_even DESC LIMIT ?", (max(1, int(limit)),))]


def breadth_series(con, sessions: int = 60, *, band: float = 0.05) -> dict:
    """Breadth for the last `sessions` sessions, oldest first."""
    days = sorted(_last_sessions(con, sessions))
    n_total = con.execute("SELECT COUNT(*) FROM instruments").fetchone()[0]
    series = [session_breadth(con, d, band=band, n_total=n_total) for d in days]
    return {
        "ok": True,
        "sessions": len(series),
        "items": [s.as_dict() for s in series],
        "universe": {"n_total": int(n_total), "quorum": QUORUM,
                     "source": "bars_daily", "band": band},
        "notice": "پهنا از همان نمادهایی محاسبه می‌شود که داده داریم؛ "
                  "تعدادشان در n_used/n_total آمده است.",
    }


def composite_index(con, sessions: int = 250, *,
                    band: float = 0.05) -> dict:
    """Equal-weight, chain-linked index of our own constituents.

    Each session's return is the mean of its members' moves, applied to the
    running level. Chain-linking (rather than dividing by a base mean price)
    keeps the series continuous when a member changes, which is the one thing
    a naive average of prices would break on a split.

    This is NOT شاخص کل. It is the market as our coverage saw it.
    """
    days = sorted(_last_sessions(con, sessions))
    n_total = con.execute("SELECT COUNT(*) FROM instruments").fetchone()[0]

    level = BASE_VALUE
    points: list[dict[str, Any]] = []
    for i, d in enumerate(days):
        b = session_breadth(con, d, band=band, n_total=n_total)
        ret = (b.mean_move_pct or 0.0) / 100.0
        # The first session sets the base; it contributes no return to itself.
        if i == 0:
            points.append({"date": _iso(d), "d_even": d, "level": level,
                           "session_return_pct": None, "n_used": b.n_used,
                           "partial": not b.quorum_met})
            continue
        level *= (1.0 + ret)
        points.append({"date": _iso(d), "d_even": d, "level": round(level, 2),
                       "session_return_pct": round(ret * 100, 3),
                       "n_used": b.n_used, "partial": not b.quorum_met})

    first, last = (points[0], points[-1]) if points else (None, None)
    total = (None if not first or not last or first["level"] == 0
             else round((last["level"] / first["level"] - 1.0) * 100, 2))
    return {
        "ok": True,
        "points": points,
        "base_value": BASE_VALUE,
        "sessions": len(points),
        "period_return_pct": total,
        "universe": {"n_total": int(n_total), "quorum": QUORUM},
        "weighting": "equal",
        "notice": "شاخص هم‌وزن از نمادهای تحت پوشش ماست، نه شاخص کل بورس. "
                  "شاخص کل داده رسمی می‌خواهد که در دست نیست.",
    }


def latest(con, *, band: float = 0.05) -> dict:
    """Today's (or the last available) breadth, for a header badge."""
    days = _last_sessions(con, 1)
    if not days:
        return {"ok": False, "error": "no sessions in bars_daily"}
    n_total = con.execute("SELECT COUNT(*) FROM instruments").fetchone()[0]
    today = session_breadth(con, days[0], band=band, n_total=n_total)
    prior = _last_sessions(con, 5)
    trend = []
    for d in sorted(prior):
        b = session_breadth(con, d, band=band, n_total=n_total)
        trend.append({"date": _iso(d), "advance_ratio": b.ratio,
                      "n_used": b.n_used})
    return {"ok": True, "today": today.as_dict(), "trend": trend,
            "universe": {"n_total": int(n_total), "quorum": QUORUM}}
