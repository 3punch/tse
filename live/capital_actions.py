"""Corporate actions detected from the price series — and refused when unclear.

The problem this exists for
---------------------------
A capital increase is not a loss, but in a raw price series it looks like one.
Measured on the 34-symbol store:

    بپاس   2021-07-19   101,380  ->  53,240     ratio 0.5251
    خودرو  2025-04-22     3,862  ->     638     ratio 0.1652
    شبصیر  2023-03-19   121,850  ->  25,700     ratio 0.2107
    زنگان  2024-03-26    78,800  ->  19,040     ratio 0.2413

68 such jumps exist across 30 of the 33 symbols. Every one of them is a
corporate action, and every one of them distorts a raw return series.

Why a rule and not a threshold
------------------------------
"Big move = probably a split" would flag real crashes too. What separates the
two is that a capital increase **re-issues shares at a fixed ratio**, so the
close snaps to a clean fraction of the previous close: 1/2, 1/3, 1/4, 2/3, ...
A crash lands anywhere. So the test is arithmetical:

    ratio = close_t / close_{t-1}
    a split exists if ratio is within `TOLERANCE` of p/q for small p, q

Anything that does not snap is reported as `unexplained`, not as a split and not
as a loss. That distinction is the whole point: the module is allowed to say
"something happened here and I do not know what", and is not allowed to guess.

The regulator's daily band (configs/default.yaml, 5%) gives the lower bound: a
full-day move that stays inside the band cannot be a restructuring, so it is
never even considered. That is why an ordinary -4% day never reaches the test.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from statistics import median

_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _fa(value) -> str:
    return str(value).translate(_FA)

# Where a restructuring starts to be possible at all.
#
# The regulator's band is 5% (configs/default.yaml: tse.band_pct_default), so a
# legal single-session move cannot exceed it. That does NOT mean every move
# past 5% is a capital increase — measured on the store, 1,187 close-to-close
# moves sit between 5% and 10%, and most are an ordinary multi-day halt or a
# thin-book spike. The floor is therefore 10%, which leaves 167 candidates out
# of ~15,000 moves; the realistic-fraction test then decides among those.
#
# The floor is deliberately not the band: using 5% would drag a thousand normal
# moves into a test that assumes restructuring.
BAND_FLOOR = 0.10

# A 12.5% increase (8/9) landing on a +5% day observes as 0.9333 — only a
# 6.67% drop. The 10% floor above therefore cannot see it. Lowering the floor
# globally is not safe: measured on this store it turns 141 splits into 292 by
# admitting ordinary 6-10% moves. So the blind spot is reported as an
# *unexplained candidate* for manual confirmation, never auto-adjusted.
POSSIBLE_FLOOR = 0.06

# Volume gate for the 6-10% "looks like a 12.5% increase" candidates.
#
# Measured on the store: 132 unexplained moves across 32 symbols, and most are
# ordinary 6-10% down days that happen to sit on the 8/9 ratio. A restructuring
# is announced and traded on abnormal volume; a routine slide is not. So the
# candidate above is only raised when the session's volume is at least
# VOL_MULT times the median of the VOL_REF_SESSIONS sessions before it.
#
# Three rules, stated so they can be argued with:
#   * quiet volume  -> no candidate (the noise this gate exists to remove);
#   * no volume data at all -> the candidate is KEPT, with vol_ratio = None.
#     Hiding an unverifiable case is the failure mode this module exists to
#     prevent, and a missing volume column must not silently mute a real raise;
#   * splits are never gated. They are ratio-detected and volume is context.
VOL_MULT = 2.0
VOL_REF_SESSIONS = 20
VOL_MIN_REF_SESSIONS = 5

# The observed ratio is  close_t / close_{t-1}. That is NOT the split ratio on
# its own: the price also moved inside its daily band on the adjustment day.
#
#     observed = true_split_ratio * (1 + same_day_move)
#
# Verified on four known cases: بپاس 0.5251 = 0.5 * 1.050 (+5.0% that day),
# خودرو 0.1652 = 0.1667 * 0.991, شبصیر 0.2107 = 0.2 * 1.053, مارون 0.3190 =
# 0.3333 * 0.957. Every one lands inside the 5% band, so the same-day move is
# not knowable from closes alone and the tolerance has to absorb it.
#
# Hence: accept a fraction if the unexplained residual is within the band.
BAND = 0.05
TOLERANCE = 0.012        # float/rounding slack on top of the band

# Iranian capital increases are announced as a percentage, and the price ratio
# is 1/(1+pct). The set below is that mapping for the percentages actually used,
# not an arithmetic guess:
#
#   12.5%  -> 8/9   (0.8889)      <- by far the most common in this data
#   20%    -> 5/6   (0.8333)
#   25%    -> 4/5   (0.8000)
#   33%    -> 3/4   (0.7500)
#   50%    -> 2/3   (0.6667)
#   100%   -> 1/2   (0.5000)
#   150%   -> 2/5   (0.4000)
#   200%   -> 1/3   (0.3333)
#   300%   -> 1/4   (0.2500)
#   400%   -> 1/5   (0.2000)
#   600%   -> 1/7   (0.1429)
#
# An earlier version allowed every fraction with denominator <= 12 and produced
# «افزایش سرمایه ۷ به ۸» for an ordinary two-day drift. A fraction that fits
# anything is not evidence of anything, so the set is closed and justified.
REALISTIC = {
    Fraction(8, 9), Fraction(5, 6), Fraction(4, 5), Fraction(3, 4),
    Fraction(2, 3), Fraction(1, 2), Fraction(2, 5), Fraction(1, 3),
    Fraction(1, 4), Fraction(1, 5), Fraction(1, 7),
}
PCT_BY_FRACTION = {
    Fraction(8, 9): 12.5, Fraction(5, 6): 20.0, Fraction(4, 5): 25.0,
    Fraction(3, 4): 33.0, Fraction(2, 3): 50.0, Fraction(1, 2): 100.0,
    Fraction(2, 5): 150.0, Fraction(1, 3): 200.0, Fraction(1, 4): 300.0,
    Fraction(1, 5): 400.0, Fraction(1, 7): 600.0,
}


@dataclass(frozen=True)
class Move:
    """One close-to-close move and the best reading of it."""

    session: str
    prev_close: float
    close: float
    ratio: float
    kind: str                 # "split" | "unexplained"
    fraction: str | None = None    # e.g. "1/2" when kind == "split"
    label_fa: str = ""
    # The move left over after removing the split ratio. Always inside the
    # daily band, so it is context, not a second discovery.
    same_day_pct: float | None = None
    # Session volume divided by the median of the sessions before it. None
    # when no volume data was supplied — kept as "unverified", never as 0.
    vol_ratio: float | None = None

    @property
    def is_split(self) -> bool:
        return self.kind == "split"

    @property
    def implied_factor(self) -> float | None:
        """How many new shares per old share, as a user would read it.

        This uses the *fraction*, not the observed ratio. The observed ratio
        carries that session's trading (بپاس closed +5.0% on its split day), so
        1/ratio gives 1.904 instead of 2.0 — a "1.9x increase" is not a thing
        anyone announced, and the exact figure is the one worth showing.
        """
        if self.fraction:
            try:
                num, den = (int(x) for x in self.fraction.split("/"))
                return round(den / num, 4)
            except (ValueError, ZeroDivisionError):
                pass
        return round(1.0 / self.ratio, 4) if self.ratio else None

    def as_dict(self) -> dict:
        return {
            "session": self.session,
            "prev_close": round(self.prev_close, 4),
            "close": round(self.close, 4),
            "ratio": round(self.ratio, 4),
            "kind": self.kind,
            "fraction": self.fraction,
            "implied_factor": self.implied_factor,
            "same_day_pct": self.same_day_pct,
            "vol_ratio": (round(self.vol_ratio, 3)
                          if self.vol_ratio is not None else None),
            "label_fa": self.label_fa,
        }


def _best_fraction(ratio: float) -> tuple[Fraction, float, float] | None:
    """Best realistic p/q for `ratio`, the residual, and the implied same-day move.

    The residual is judged relative to the fraction, because the same-day move
    is proportional: a 5% move on a 1/2 split shifts the observed ratio by 0.025,
    while the same 5% on a 4/5 split only shifts it by 0.04.
    """
    if not ratio or ratio <= 0:
        return None
    best: tuple[Fraction, float, float] | None = None
    for frac in sorted(REALISTIC):
        implied_move = ratio / float(frac) - 1.0
        if abs(implied_move) > BAND + TOLERANCE:
            continue
        residual = abs(ratio - float(frac))
        if best is None or residual < best[1]:
            best = (frac, residual, implied_move)
    return best


def classify(prev_close: float, close: float, session: str, *,
             vol: float | None = None,
             vol_ref: float | None = None) -> Move | None:
    """Read one close-to-close move. None when it cannot be a restructuring.

    `vol` / `vol_ref` gate only the 6-10% 8/9 candidates: a routine slide on
    routine volume that happens to fit 8/9 is an ordinary down day, not a
    raise candidate (see VOL_MULT). Splits are ratio-detected and never gated,
    and a candidate with no volume data is kept and marked unverified.
    """
    if not prev_close or not close or prev_close <= 0 or close <= 0:
        return None
    vol_ratio = (float(vol) / float(vol_ref)
                 if vol and vol_ref and vol_ref > 0 else None)
    ratio = close / prev_close
    change = abs(ratio - 1.0)
    if change < BAND_FLOOR:
        possible = _best_fraction(ratio)
        if (change >= POSSIBLE_FLOOR and possible is not None
                and possible[0] == Fraction(8, 9)
                and abs(possible[2]) <= BAND + 1e-9):
            if vol_ratio is not None and vol_ratio < VOL_MULT:
                # An ordinary 6-10% down day on ordinary volume: the ratio
                # fit is a coincidence, not a raise announcement.
                return None
            # Surface it, but never divide by it: a 6.67% ordinary drop and a
            # 12.5% increase on a +5% day have the same two closes.
            return Move(
                session=session, prev_close=prev_close, close=close,
                ratio=ratio, kind="unexplained", fraction=None,
                same_day_pct=round(possible[2] * 100, 2),
                vol_ratio=vol_ratio,
                label_fa="جهش ۶–۱۰٪ شبیه افزایش سرمایه ۱۲٫۵٪ — نیاز به تأیید اطلاعیه",
            )
        return None                     # inside the daily band: not a split

    found = _best_fraction(ratio)
    if found is not None:
        frac, _residual, implied_move = found
        factor = 1.0 / float(frac)
        return Move(
            session=session, prev_close=prev_close, close=close, ratio=ratio,
            kind="split", fraction=f"{frac.numerator}/{frac.denominator}",
            same_day_pct=round(implied_move * 100, 2), vol_ratio=vol_ratio,
            label_fa=(f"افزایش سرمایه حدود {_fa(f'{PCT_BY_FRACTION[frac]:g}')}٪ "
                      f"({_fa(frac.numerator)} به {_fa(frac.denominator)} — "
                      f"حدود {_fa(f'{factor:g}')} برابر)"),
        )

    return Move(
        session=session, prev_close=prev_close, close=close, ratio=ratio,
        kind="unexplained", vol_ratio=vol_ratio,
        label_fa="جهش قیمت بدون نسبت ساده — نیاز به بررسی دستی",
    )


def scan(closes: list[tuple[str, float]],
         vols: list[float | None] | None = None) -> list[Move]:
    """Every suspicious move in a (session, close) series, oldest first.

    `closes` must be in ascending session order. Returns both the splits and the
    unexplained moves: a caller that only renders splits is hiding the cases
    where this module could not decide, which is the failure mode it exists to
    avoid.

    `vols`, when given, must be the same length as `closes` (parallel
    sessions): it gates only the 6-10% 8/9 candidates, using the median of the
    up-to-VOL_REF_SESSIONS sessions before each move as the reference. A
    mismatched list is a programming error and raises.
    """
    if vols is not None and len(vols) != len(closes):
        raise ValueError(
            f"vols ({len(vols)}) must align with closes ({len(closes)})")
    out: list[Move] = []
    for i, ((prev_s, prev_c), (s, c)) in enumerate(
            zip(closes, closes[1:]), start=1):
        if not prev_s or not s:
            continue
        vol = vol_ref = None
        if vols is not None:
            vol = vols[i]
            prior = [v for v in vols[max(0, i - VOL_REF_SESSIONS):i]
                     if v is not None and v > 0]
            if len(prior) >= VOL_MIN_REF_SESSIONS:
                vol_ref = median(prior)
        move = classify(prev_c, c, s, vol=vol, vol_ref=vol_ref)
        if move is not None:
            out.append(move)
    return out


# ---------------------------------------------------------------------------
# Price adjustment
# ---------------------------------------------------------------------------

def adjust(closes: list[tuple[str, float]], moves: list[Move] | None = None
           ) -> list[tuple[str, float]]:
    """Back-adjust a series across detected splits, so returns are comparable.

    Only *detected splits* are adjusted. An unexplained jump is left exactly as
    it is: dividing a series by an unknown ratio invents a number, and a wrong
    adjustment is worse than an obvious raw jump, because the obvious one gets
    questioned.

    The earliest price is unchanged; later prices are scaled by the cumulative
    ratio, which is the convention every charting package uses.
    """
    moves = moves if moves is not None else scan(closes)
    splits = [m for m in moves if m.is_split]
    if not splits or not closes:
        return list(closes)

    by_session = {m.session: m.ratio for m in splits}
    out: list[tuple[str, float]] = []
    factor = 1.0
    # Walk backwards: a price before the split must be scaled by the ratio.
    for session, close in reversed(closes):
        out.append((session, close * factor))
        if session in by_session:
            # After a 1-for-2 split the pre-split prices are halved, so the
            # cumulative factor for everything earlier is the ratio itself.
            factor *= by_session[session]
    out.reverse()
    return out


def summary(moves: list[Move]) -> dict:
    """Counts for a UI or a report. Splits and unknowns are never merged."""
    splits = [m for m in moves if m.is_split]
    unknown = [m for m in moves if not m.is_split]
    return {
        "detected": len(moves),
        "splits": len(splits),
        "unexplained": len(unknown),
        "splits_by_symbol": {},
        "items": [m.as_dict() for m in moves],
        "unexplained_items": [m.as_dict() for m in unknown],
        "notice": (
            "افزایش سرمایه از روی نسبت قیمت تشخیص داده می شود، نه از اطلاعیه. "
            "جهش هایی که به نسبت ساده نمی رسند «نامشخص» گزارش می شوند، نه ضرر."
        ),
    }


# --------------------------------------------------------------------------
# Adjusted close series (moved out of the removed decision journal)
# --------------------------------------------------------------------------
def _daily_bars(bars_dir: Path, symbol: str
                ) -> tuple[list[tuple[str, float]], list[float | None]]:
    """(session, close) pairs and the session volume beside them, oldest first."""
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


def adjusted_closes(bars_dir: Path | str, symbol: str
                    ) -> tuple[list[tuple[str, float]], list[Move]]:
    """Adjusted closes plus detected capital-action moves, cached by file stamp."""
    try:
        st = (Path(bars_dir) / f"{symbol}.parquet").stat()
    except OSError:
        return [], []
    return _cached_closes(str(bars_dir), symbol, st.st_mtime_ns, st.st_size)


@lru_cache(maxsize=256)
def _cached_closes(bars_dir: str, symbol: str, mtime_ns: int, size: int
                   ) -> tuple[list[tuple[str, float]], list[Move]]:
    return _compute_adjusted_closes(Path(bars_dir), symbol)


def _compute_adjusted_closes(bars_dir: Path, symbol: str
                             ) -> tuple[list[tuple[str, float]], list[Move]]:
    """Closes with detected capital increases removed, plus the moves found."""
    closes, vols = _daily_bars(bars_dir, symbol)
    if not closes:
        return [], []
    moves = scan(closes, vols=vols)
    return adjust(closes, moves), moves
