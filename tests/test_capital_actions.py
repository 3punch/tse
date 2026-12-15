"""Detecting capital increases, and refusing to invent them.

The numbers in this file are real, taken from `final_5min`, because the whole
point of the module is a claim about this data. A synthesised "1/2 split" test
would pass against a broken detector.

The two properties worth defending:

* a real split is detected at the right date and ratio
* an unexplained jump is reported as unexplained — never as a split, and never
  silently treated as a loss
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from live import capital_actions as CA                  # noqa: E402

BARS = ROOT / "final_5min"


def _closes(symbol: str) -> list[tuple[str, float]]:
    import pyarrow.parquet as pq

    df = pq.read_table(BARS / f"{symbol}.parquet",
                       columns=["DateTime", "Close", "Volume"]).to_pandas()
    traded = df[df["Volume"] > 0]
    daily = traded.groupby(traded["DateTime"].dt.date)["Close"].last()
    return [(str(k), float(v)) for k, v in daily.items()]


needs_data = pytest.mark.skipif(not BARS.exists(), reason="needs the gitignored bar store")


# ---------------------------------------------------------------------------
# The arithmetic
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(("prev", "close", "fraction"), [
    (101_381, 53_240, "1/2"),      # بپاس 2021-07-19, +5.0% same day
    (122_000, 25_700, "1/5"),      # شبصیر 2023-03-19, +5.3% same day
    (166_450, 53_100, "1/3"),      # مارون 2025-07-28, -4.3% same day
    (79_400, 19_040, "1/4"),       # زنگان 2024-03-26, -4.1% same day
])
def test_known_splits_are_detected(prev, close, fraction):
    move = CA.classify(prev, close, "2021-01-01")
    assert move is not None
    assert move.is_split, f"missed a real split (ratio {close/prev:.4f})"
    assert move.fraction == fraction


def test_the_same_day_move_is_reported_not_hidden():
    """`observed = split_ratio * (1 + same_day_move)` — the residual must appear."""
    move = CA.classify(101_381, 53_240, "2021-07-19")
    assert move.same_day_pct is not None
    assert abs(move.same_day_pct) <= 5.5, "residual must sit inside the daily band"


def test_an_ordinary_day_is_not_a_split():
    # -4%, inside the 5% band: never even considered.
    assert CA.classify(10_000, 9_600, "2024-01-01") is None
    assert CA.classify(10_000, 10_400, "2024-01-01") is None


def test_a_move_too_big_for_the_band_must_be_a_restructuring():
    """-35% cannot be a legal single-session move, so a split is the only reading.

    The daily band is 5% (configs/default.yaml). A close-to-close move far
    outside it is not a "big loss", it is not a price move at all — something
    changed the share count. Hence 2/3 is the correct answer here, not
    "unexplained".
    """
    move = CA.classify(10_000, 6_500, "2024-01-01")
    assert move is not None
    assert move.is_split and move.fraction == "2/3"
    assert abs(move.same_day_pct) <= 5.5, "the residual must stay inside the band"


def test_a_moderate_drop_that_fits_no_ratio_stays_unexplained():
    """-43% (ratio 0.57) sits between 1/2 and 2/3 and must not be fitted to one."""
    move = CA.classify(100_000, 57_000, "2024-01-01")
    assert move is not None
    assert not move.is_split, f"fitted {move.fraction} to an unrelated drop"
    assert move.kind == "unexplained" and move.fraction is None


def test_a_rise_is_never_a_split():
    """Capital increases lower the price. A jump up is not one."""
    move = CA.classify(10_000, 14_000, "2024-01-01")
    assert move is not None and not move.is_split


@pytest.mark.parametrize("bad", [(0, 100), (100, 0), (-5, 100), (None, 100)])
def test_degenerate_prices_do_not_raise(bad):
    assert CA.classify(*bad, "2024-01-01") is None


def test_the_fraction_set_is_closed_and_justified():
    """Only announced percentages. A fraction that fits anything proves nothing."""
    assert len(CA.REALISTIC) == 11
    for frac in CA.REALISTIC:
        assert 0 < float(frac) < 1
        assert frac in CA.PCT_BY_FRACTION
    # 7/8 was the old false positive; it must stay out.
    from fractions import Fraction

    assert Fraction(7, 8) not in CA.REALISTIC


# ---------------------------------------------------------------------------
# Adjustment
# ---------------------------------------------------------------------------

def test_adjustment_removes_the_discontinuity():
    closes = [("d1", 100.0), ("d2", 100.0), ("d3", 50.0), ("d4", 52.0)]
    adjusted = dict(CA.adjust(closes))
    # After a 1-for-2 split the whole series must be continuous.
    assert adjusted["d2"] / adjusted["d1"] == pytest.approx(1.0)
    assert adjusted["d3"] / adjusted["d2"] == pytest.approx(1.0)
    assert adjusted["d4"] / adjusted["d3"] == pytest.approx(1.04)


def test_adjustment_leaves_the_latest_price_unchanged():
    closes = [("d1", 100.0), ("d2", 50.0), ("d3", 51.0)]
    assert CA.adjust(closes)[-1][1] == pytest.approx(51.0)


def test_unexplained_moves_are_not_adjusted():
    """Dividing by an unknown ratio invents a number."""
    closes = [("d1", 100.0), ("d2", 57.0), ("d3", 58.0)]   # -43%, no clean ratio
    assert all(m.kind == "unexplained" for m in CA.scan(closes))
    assert CA.adjust(closes) == closes


def test_scan_is_ordered_and_complete():
    moves = CA.scan([("d1", 100.0), ("d2", 50.0), ("d3", 51.0), ("d4", 26.0)])
    assert [m.session for m in moves] == ["d2", "d4"]
    assert all(m.is_split for m in moves)


# ---------------------------------------------------------------------------
# Against the real store
# ---------------------------------------------------------------------------

@needs_data
def test_the_store_really_does_contain_splits():
    """If this ever finds none, the detector has broken silently."""
    found = 0
    for path in sorted(BARS.glob("*.parquet"))[:12]:
        found += sum(1 for m in CA.scan(_closes(path.stem)) if m.is_split)
    assert found >= 20, f"only {found} splits in 12 symbols — detector regressed"


@needs_data
def test_fmeli_split_is_found_at_the_right_session():
    moves = [m for m in CA.scan(_closes("فملی")) if m.is_split]
    assert any(m.session == "2022-07-26" and m.fraction == "8/9" for m in moves), \
        [(m.session, m.fraction) for m in moves]


@needs_data
def test_adjustment_turns_a_fictional_loss_into_a_gain():
    """The bug this module was written for.

    A window from 2022-07-12 to 2022-08-02 crosses فملی's 12.5% increase. Raw
    closes report -11.94%; the share actually returned +1.33%.
    """
    closes = _closes("فملی")
    raw = dict(closes)
    adjusted = dict(CA.adjust(closes))
    entry, exit_ = "2022-07-12", "2022-08-02"

    raw_ret = raw[exit_] / raw[entry] - 1
    adj_ret = adjusted[exit_] / adjusted[entry] - 1

    assert raw_ret < -0.10, f"expected the raw series to look like a loss, got {raw_ret:.4f}"
    assert adj_ret > 0, f"the adjusted return should be positive, got {adj_ret:.4f}"
    assert (adj_ret - raw_ret) > 0.10, "adjustment must move the number by >10 points"


@needs_data
def test_most_symbols_carry_at_least_one_capital_increase():
    """32 of 33 have one. This is a market-wide phenomenon, not an edge case."""
    with_splits = 0
    total = 0
    for path in sorted(BARS.glob("*.parquet")):
        closes = _closes(path.stem)
        if not closes:
            continue
        total += 1
        if any(m.is_split for m in CA.scan(closes)):
            with_splits += 1
    assert total > 0
    assert with_splits / total > 0.8, f"only {with_splits}/{total} symbols have a split"


# ---------------------------------------------------------------------------
# Summary shape
# ---------------------------------------------------------------------------

def test_summary_separates_splits_from_unknowns():
    moves = [CA.classify(100.0, 50.0, "d2"), CA.classify(100.0, 57.0, "d3")]
    out = CA.summary([m for m in moves if m])
    assert out["splits"] == 1 and out["unexplained"] == 1
    assert len(out["unexplained_items"]) == 1
    assert out["notice"]


def test_move_serialises_persian_labels():
    move = CA.classify(101_381, 53_240, "2021-07-19")
    row = move.as_dict()
    assert row["label_fa"].startswith("افزایش سرمایه")
    assert not any("0" <= ch <= "9" for ch in row["label_fa"]), \
        "latin digits in a user-facing label"
    assert "٪" in row["label_fa"]
    # Exactly 2, not 1/0.5251 = 1.904: the exact factor is the announced one.
    assert row["implied_factor"] == 2.0


def test_twelve_and_half_percent_blind_spot_is_reported_not_adjusted():
    """8/9 split + 5% same-day move is a 6.67% drop; do not silently adjust it."""
    move = CA.classify(100.0, 100.0 * (8 / 9) * 1.05, "2024-01-02")
    assert move is not None and not move.is_split
    assert move.fraction is None
    assert "۱۲٫۵" in move.label_fa

    closes = [("2024-01-01", 100.0), ("2024-01-02", 93.3333333333)]
    assert CA.adjust(closes, [move]) == closes


def test_ordinary_six_percent_drop_is_still_ignored():
    assert CA.classify(100.0, 94.0, "2024-01-02") is None


# ---------------------------------------------------------------------------
# The volume gate on 6-10% candidates
# ---------------------------------------------------------------------------

# The 8/9 candidate is a -6.67% day that fits "12.5% increase" exactly. On the
# store, 68 of the 132 candidates were ordinary slides on ordinary volume; the
# gate below removes those and keeps the rest, verified or honestly unverified.

def _candidate_close(prev: float = 100.0) -> float:
    """A close that reads as an 8/9 split on a +5% same-day move."""
    return prev * (8 / 9) * 1.05


def test_quiet_8_9_candidate_is_dropped_as_an_ordinary_slide():
    move = CA.classify(100.0, _candidate_close(), "2024-01-02",
                       vol=1_000_000.0, vol_ref=1_100_000.0)
    assert move is None, "a routine down day on routine volume is not a raise"


def test_loud_8_9_candidate_is_kept_with_its_volume_ratio():
    move = CA.classify(100.0, _candidate_close(), "2024-01-02",
                       vol=3_000_000.0, vol_ref=1_000_000.0)
    assert move is not None and not move.is_split
    assert move.vol_ratio == 3.0
    assert "۱۲٫۵" in move.label_fa
    assert move.as_dict()["vol_ratio"] == 3.0


def test_candidate_without_volume_data_is_kept_and_marked_unverified():
    move = CA.classify(100.0, _candidate_close(), "2024-01-02")
    assert move is not None and not move.is_split
    assert move.vol_ratio is None, "missing volume must not mute a real raise"
    assert move.as_dict()["vol_ratio"] is None


def test_a_split_is_never_gated_by_volume():
    # فملی's 1/2 split detected even on a dead-volume session.
    move = CA.classify(100.0, 50.0, "2024-01-02",
                       vol=100.0, vol_ref=1_000_000.0)
    assert move is not None and move.is_split
    assert move.vol_ratio == 0.0001


def test_scan_gates_candidates_with_parallel_volumes():
    closes = [(f"2024-01-{i + 1:02d}", 100.0) for i in range(10)]
    closes[-1] = ("2024-01-10", _candidate_close())
    quiet = [1_000_000.0] * 9 + [1_000_000.0]
    loud = [1_000_000.0] * 9 + [3_000_000.0]
    assert CA.scan(closes, vols=quiet) == []
    kept = CA.scan(closes, vols=loud)
    assert len(kept) == 1
    assert kept[0].vol_ratio == 3.0
    # No volumes supplied: the candidate stays (the pre-gate behaviour).
    assert len(CA.scan(closes)) == 1


def test_scan_keeps_a_candidate_that_has_no_volume_history_yet():
    # Fewer than VOL_MIN_REF_SESSIONS prior sessions: no reference exists, so
    # the candidate is kept as unverified rather than silently dropped.
    closes = [(f"2024-01-{i + 1:02d}", 100.0) for i in range(5)]
    closes[-1] = ("2024-01-05", _candidate_close())
    vols = [1_000_000.0] * 4 + [1_000_000.0]
    kept = CA.scan(closes, vols=vols)
    assert len(kept) == 1 and kept[0].vol_ratio is None


def test_scan_rejects_a_volume_list_that_does_not_align():
    closes = [("d1", 100.0), ("d2", 50.0)]
    with pytest.raises(ValueError, match="align"):
        CA.scan(closes, vols=[1.0])
