"""Breadth and the composite index, against a hand-built cross-section.

The tests build their own `bars_daily` so every number can be checked by hand.
A breadth statistic is easy to get subtly wrong: counting a name with no prior
observation as "unchanged" quietly deflates both sides, and 0/0 reported as
"0% advancing" reads as a crash rather than as no information.
"""

from __future__ import annotations

import sqlite3

import pytest

from live import breadth as B


def _db(tmp_path, rows):
    """A minimal `bars_daily` + `instruments` shaped like the real ones."""
    path = tmp_path / "paper.db"
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE instruments (ins_code TEXT, symbol TEXT, name TEXT,
                                  first_seen TEXT, last_seen TEXT);
        CREATE TABLE bars_daily (ins_code TEXT, d_even INTEGER, open REAL,
                                 high REAL, low REAL, close REAL, ref REAL,
                                 last_price REAL, volume REAL, value REAL,
                                 trade_count INTEGER);
        """
    )
    symbols = {r[0] for r in rows}
    for i, sym in enumerate(sorted(symbols)):
        con.execute("INSERT INTO instruments VALUES (?,?,?,?,?)",
                    (sym, sym, None, None, None))
    con.executemany(
        "INSERT INTO bars_daily VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.commit()
    return con


def _row(sym, d, close, ref, value=1_000_000.0):
    """One `bars_daily` row: OHLC all equal to `close`, with an explicit `ref`.

    `ref` is the exchange's reference price for the session -- the thing a move
    is measured against -- and is deliberately independent of `close` here, so
    a test can place a name exactly where it wants relative to its reference.
    """
    return (sym, d, close, close, close, close, ref, close,
            1000.0, value, 10)


def test_advancing_and_declining_are_counted_from_close_vs_prior_ref(tmp_path):
    con = _db(tmp_path, [
        # session 1 (base, establishes the prior observation)
        _row("A", 20260101, 1000, 1000),
        _row("B", 20260101, 1000, 1000),
        _row("C", 20260101, 1000, 1000),
        _row("D", 20260101, 1000, 1000),
        # session 2: two up, one down, one flat
        _row("A", 20260102, 1100, 1000),        # +10%
        _row("B", 20260102, 1050, 1000),        # +5%  -> at the band
        _row("C", 20260102, 950, 1000),         # -5%  -> at the band
        _row("D", 20260102, 1000, 1000),        # 0
    ])
    b = B.session_breadth(con, 20260102, band=0.05)
    assert (b.advancing, b.declining, b.unchanged) == (2, 1, 1)
    assert b.limit_up == 2 and b.limit_down == 1
    assert b.n_used == 4
    assert b.quorum_met is True
    assert b.as_dict()["advance_ratio"] == pytest.approx(2 / 3, abs=1e-4)


def test_a_row_without_any_reference_price_is_skipped_not_counted_flat(tmp_path):
    """A row carrying neither `ref` nor a prior close has no measurable move."""
    con = _db(tmp_path, [
        _row("A", 20260101, 1000, 1000),
        _row("A", 20260102, 1010, 1000),
        # B first appears with no ref and no prior session at all.
        _row("B", 20260102, 5000, None),
    ])
    b = B.session_breadth(con, 20260102, band=0.05)
    assert b.n_used == 1, "an unmeasurable row must not be counted"
    assert b.unchanged == 0, "it must not pad the flat count either"
    assert b.advancing == 1


def test_nothing_moved_reports_no_ratio_not_zero(tmp_path):
    con = _db(tmp_path, [
        _row("A", 20260101, 1000, 1000),
        _row("A", 20260102, 1000, 1000),
    ])
    b = B.session_breadth(con, 20260102)
    assert b.decided == 0
    assert b.ratio is None, "0/0 is no information, not 0% advancing"
    assert b.as_dict()["advance_ratio"] is None


def test_thin_session_is_marked_partial(tmp_path):
    rows = [_row(f"S{i}", 20260101, 1000, 1000) for i in range(10)]
    rows += [_row("S0", 20260102, 1010, 1000)]     # only 1 of 10 traded
    con = _db(tmp_path, rows)
    b = B.session_breadth(con, 20260102)
    assert b.n_used == 1 and b.n_total == 10
    assert b.quorum_met is False
    assert b.as_dict()["partial"] is True


def test_split_shows_up_in_both_close_and_ref_so_it_is_not_a_rally(tmp_path):
    """A 2-for-1 split halves the price; ref halves with it.

    The comparison is against the *previous session's* ref, as the exchange
    defines the move. Here the prior ref is 1000 and the post-split ref is 500,
    so the raw ratio is -50% and only the adjusted series can tell.
    `session_breadth` deliberately reports the unadjusted comparison -- the
    breadth of *this table* -- and the composite must therefore not be read as
    a split-corrected performance number. The adjusted series lives in
    `capital_actions`; keeping the two separate is the point.
    """
    con = _db(tmp_path, [
        _row("A", 20260101, 1000, 1000),
        _row("A", 20260102, 500, 500),          # split: 2-for-1
    ])
    b = B.session_breadth(con, 20260102)
    # close 500 against this session's ref 500 -> a 0% move, not -50%. The
    # exchange adjusts `ref` for the split, and that is exactly why the move
    # must be measured against it rather than against yesterday's close.
    assert (b.advancing, b.declining, b.unchanged) == (0, 0, 1)
    assert b.median_move_pct == pytest.approx(0.0)


def test_composite_is_chain_linked_and_starts_at_the_base(tmp_path):
    con = _db(tmp_path, [
        _row("A", 20260101, 1000, 1000),
        _row("B", 20260101, 1000, 1000),
        _row("A", 20260102, 1100, 1000),        # +10%
        _row("B", 20260102, 1100, 1000),        # +10%  -> mean +10%
        _row("A", 20260103, 1100, 1100),        # 0
        _row("B", 20260103, 1210, 1100),        # +10%  -> mean +5%
    ])
    out = B.composite_index(con, sessions=10)
    levels = [p["level"] for p in out["points"]]
    assert levels[0] == B.BASE_VALUE
    # The composite uses the *mean* session move, which is what makes it
    # equal-weight. Session 2: (10% + 10%) / 2 = +10%. Session 3:
    # (0% + 10%) / 2 = +5%.
    assert levels[1] == pytest.approx(1100.0, abs=0.01)
    assert levels[2] == pytest.approx(1155.0, abs=0.01)
    assert out["points"][2]["session_return_pct"] == pytest.approx(5.0, abs=0.01)
    assert out["points"][0]["session_return_pct"] is None
    assert out["weighting"] == "equal"


def test_composite_does_not_claim_to_be_the_official_index(tmp_path):
    con = _db(tmp_path, [_row("A", 20260101, 1000, 1000),
                         _row("A", 20260102, 1010, 1000)])
    out = B.composite_index(con, sessions=5)
    text = str(out["notice"])
    assert "شاخص کل" in text
    assert "نه" in text or "نه" in text.replace(" ", "")
    # No field is named after the official index.
    flat = {k.lower() for k in out}
    assert not any("official" in k or k == "tedbir" for k in flat)


def test_breadth_series_is_oldest_first(tmp_path):
    rows = []
    for i, d in enumerate((20260101, 20260102, 20260103)):
        rows.append(_row("A", d, 1000 + i * 10, 1000))
    con = _db(tmp_path, rows)
    out = B.breadth_series(con, sessions=10)
    dates = [r["d_even"] for r in out["items"]]
    assert dates == sorted(dates)
    assert out["universe"]["quorum"] == B.QUORUM


def test_breadth_series_respects_the_session_limit(tmp_path):
    rows = [_row("A", 20260100 + d, 1000, 1000) for d in range(1, 21)]
    con = _db(tmp_path, rows)
    assert B.breadth_series(con, sessions=5)["sessions"] == 5


def test_latest_reports_a_trend_window(tmp_path):
    rows = [_row("A", 20260101 + d, 1000 + d, 1000) for d in range(5)]
    con = _db(tmp_path, rows)
    out = B.latest(con)
    assert out["ok"] is True
    assert out["today"]["d_even"] == 20260105
    assert len(out["trend"]) >= 2


def test_placeholder_zero_volume_bar_is_ignored(tmp_path):
    """A pre-open quote copied into both close and ref must not read as 'flat'.

    The provisional-bar writer used to insert a bar with value=0 and
    ref=close, which breadth counted as unchanged with zero traded rials.
    Such a row has no information and must be excluded from both the
    cross-section and the session list.
    """
    con = _db(tmp_path, [
        _row("A", 20260101, 1000, 1000),
        _row("B", 20260101, 1000, 1000),
        _row("A", 20260102, 1010, 1000),        # real session: A up
        _row("B", 20260102, 990, 1000),         # real session: B down
        # placeholder session: close == ref, value == 0
        ("A", 20260103, 1010, 1010, 1010, 1010, 1010, 1010, 0, 0, 0),
        ("B", 20260103, 990, 990, 990, 990, 990, 990, 0, 0, 0),
    ])
    b = B.session_breadth(con, 20260103)
    assert b.n_used == 0 and b.unchanged == 0 and b.ratio is None
    assert B._last_sessions(con, 5)[0] == 20260102
    latest = B.latest(con)
    assert latest["today"]["date"] == "2026-01-02"
    assert (latest["today"]["advancing"], latest["today"]["declining"]) == (1, 1)
