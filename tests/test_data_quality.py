"""Tests for scripts/data_quality.py.

Every test builds its own tiny bar store in `tmp_path`. Nothing here reads the
real `final_5min/` directory: the audit must be trusted to judge the store, so
its own tests must not depend on that store's current contents.
"""

from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest

from scripts import data_quality as dq

COLS = ["DateTime", "Open", "High", "Low", "Close", "Volume", "TradeCount", "Symbol"]


def bars(days: list[str], *, price: float = 1000.0, volume: float = 100.0,
         flat_from: int | None = None) -> pd.DataFrame:
    """A clean bar frame: four hourly bars per listed day.

    `flat_from` makes every day at or after that index a limit-locked day:
    open == high == low == close on every bar of the day, which is what a locked
    session looks like in the store.
    """
    rows = []
    px = price
    for i, day in enumerate(days):
        locked = flat_from is not None and i >= flat_from
        for h in range(4):
            if locked:
                o = h_ = l_ = c_ = px
            else:
                o, h_, l_, c_ = px, px + 2, px - 2, px + 1
            rows.append({
                "DateTime": pd.Timestamp(f"{day} 09:00") + pd.Timedelta(hours=h),
                "Open": o, "High": h_, "Low": l_, "Close": c_,
                "Volume": volume, "TradeCount": 10, "Symbol": "TEST",
            })
            if not locked:
                px += 1
    return pd.DataFrame(rows, columns=COLS)


def write(tmp_path, name: str, df: pd.DataFrame):
    p = tmp_path / f"{name}.parquet"
    df.to_parquet(p, index=False)
    return p


# --------------------------------------------------------------------------
# freshness
# --------------------------------------------------------------------------
def test_fresh_file_is_usable(tmp_path):
    df = bars(["2026-12-07", "2026-12-08", "2026-12-09"])
    p = write(tmp_path, "TEST", df)
    q = dq.audit_symbol(p, reference=date(2026, 12, 9),
                        thresholds={"min_sessions": 1})
    assert q.fresh is True
    assert q.stale_days == 0
    assert q.integrity == "ok"
    assert q.overall == "usable"


def test_stale_file_keeps_its_integrity(tmp_path):
    """The whole point of the redesign: old data is still good data.

    A file that ended in June is not corrupt. It is unusable for a decision
    today and perfectly usable for a backtest, and the report must say both.
    """
    df = bars(["2026-06-01", "2026-06-02", "2026-06-03"])
    p = write(tmp_path, "TEST", df)
    q = dq.audit_symbol(p, reference=date(2026, 12, 9),
                        thresholds={"min_sessions": 1})
    assert q.integrity == "ok"
    assert q.fresh is False
    assert q.stale_days > 100
    assert q.overall == "stale"


# --------------------------------------------------------------------------
# integrity
# --------------------------------------------------------------------------
def test_empty_file_is_broken(tmp_path):
    p = tmp_path / "EMPTY.parquet"
    pd.DataFrame(columns=COLS).to_parquet(p, index=False)
    q = dq.audit_symbol(p, reference=date(2026, 12, 9))
    assert q.integrity == "broken"
    assert q.overall == "broken"
    assert "empty" in q.integrity_reasons[0]


def test_unreadable_file_is_broken_not_an_exception(tmp_path):
    p = tmp_path / "JUNK.parquet"
    p.write_bytes(b"this is not parquet")
    q = dq.audit_symbol(p, reference=date(2026, 12, 9))
    assert q.integrity == "broken"
    assert q.overall == "broken"


def test_duplicate_rows_are_counted_and_dropped(tmp_path):
    df = bars(["2026-12-08"])
    doubled = pd.concat([df, df.iloc[[0]]], ignore_index=True)
    p = write(tmp_path, "TEST", doubled)
    q = dq.audit_symbol(p, reference=date(2026, 12, 9),
                        thresholds={"min_sessions": 1})
    assert q.duplicate_rows == 1
    assert q.rows == len(df)
    assert any("تکراری" in r for r in q.integrity_reasons)


def test_ohlc_violations_are_reported(tmp_path):
    df = bars(["2026-12-08", "2026-12-09"])
    df.loc[0, "High"] = df.loc[0, "Low"] - 50        # High below Low
    df.loc[1, "Close"] = df.loc[1, "High"] + 999     # Close above High
    p = write(tmp_path, "TEST", df)
    q = dq.audit_symbol(p, reference=date(2026, 12, 9),
                        thresholds={"min_sessions": 1})
    assert q.ohlc_violations == 2
    assert any("OHLC" in r for r in q.integrity_reasons)


def test_unadjusted_split_shows_up_as_outlier(tmp_path):
    df = bars([f"2026-12-{d:02d}" for d in range(1, 21)])
    df.loc[10:, ["Open", "High", "Low", "Close"]] *= 10   # a 10x jump
    p = write(tmp_path, "TEST", df)
    q = dq.audit_symbol(p, reference=date(2026, 12, 20),
                        thresholds={"min_sessions": 1})
    assert q.outlier_returns >= 1
    assert q.outlier_rate > 0


# --------------------------------------------------------------------------
# liquidity — the metric that used to produce false failures
# --------------------------------------------------------------------------
def test_locked_session_is_liquidity_not_corruption(tmp_path):
    """A limit-locked day has 100 % flat bars and is not a data defect."""
    df = bars(["2026-12-08", "2026-12-09", "2026-12-10"], flat_from=1)
    p = write(tmp_path, "TEST", df)
    q = dq.audit_symbol(p, reference=date(2026, 12, 10),
                        thresholds={"min_sessions": 1})
    assert q.integrity == "ok", "flat bars must not mark data broken"
    assert q.locked_sessions >= 1
    assert q.liquidity in ("thin", "illiquid")


def test_illiquid_symbol_is_thin_not_broken(tmp_path):
    df = bars([f"2026-12-{d:02d}" for d in range(1, 11)], flat_from=0)
    p = write(tmp_path, "TEST", df)
    q = dq.audit_symbol(p, reference=date(2026, 12, 10),
                        thresholds={"min_sessions": 1})
    assert q.integrity == "ok"
    assert q.liquidity == "illiquid"
    assert q.overall in ("thin", "usable")


def test_zero_volume_share_is_measured(tmp_path):
    df = bars(["2026-12-08", "2026-12-09", "2026-12-10"])
    df.loc[:3, "Volume"] = 0
    p = write(tmp_path, "TEST", df)
    q = dq.audit_symbol(p, reference=date(2026, 12, 10),
                        thresholds={"min_sessions": 1})
    assert q.zero_volume_frac == pytest.approx(4 / len(df), abs=1e-4)


# --------------------------------------------------------------------------
# calendar gaps
# --------------------------------------------------------------------------
def test_gap_run_is_consecutive_in_calendar_not_in_dates(tmp_path):
    """Two missing sessions a month apart are two gaps of 1, not one gap of 2.

    This is the bug the first implementation had: it grouped by date adjacency,
    so a long history with scattered holidays looked like one giant hole.
    """
    calendar = pd.DatetimeIndex(pd.bdate_range("2026-01-01", "2026-03-31"))
    present = calendar.difference(pd.DatetimeIndex(["2026-01-15", "2026-03-16"]))
    df = pd.DataFrame({
        "DateTime": [t + pd.Timedelta(hours=9) for t in present],
        "Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0,
        "Volume": 10.0, "TradeCount": 5, "Symbol": "TEST",
    })
    p = write(tmp_path, "TEST", df)
    q = dq.audit_symbol(p, calendar=calendar, reference=date(2026, 3, 31),
                        thresholds={"min_sessions": 1})
    assert q.missing_sessions == 2
    assert q.max_gap_run == 1
    assert q.small_gaps == 2
    assert q.large_gaps == 0
    assert q.integrity == "ok"


def test_long_hole_is_flagged(tmp_path):
    calendar = pd.DatetimeIndex(pd.bdate_range("2026-01-01", "2026-06-30"))
    present = calendar.difference(calendar[40:70])         # 30 sessions gone
    df = pd.DataFrame({
        "DateTime": [t + pd.Timedelta(hours=9) for t in present],
        "Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0,
        "Volume": 10.0, "TradeCount": 5, "Symbol": "TEST",
    })
    p = write(tmp_path, "TEST", df)
    q = dq.audit_symbol(p, calendar=calendar, reference=date(2026, 6, 30),
                        thresholds={"min_sessions": 1, "max_gap_run": 5})
    assert q.max_gap_run == 30
    assert any("شکاف" in r for r in q.integrity_reasons)


# --------------------------------------------------------------------------
# calendar selection
# --------------------------------------------------------------------------
def test_observed_calendar_beats_a_partial_stored_one(tmp_path):
    """A stored calendar covering 10 % of the span must not be used.

    `sessions.parquet` covers 2025 only while the store spans 2021-2026. Judging
    2021 data against it declared years of history missing.
    """
    cal_path = tmp_path / "sessions.parquet"
    pd.DataFrame({"session_date": pd.bdate_range("2026-11-01", "2026-11-30"),
                  "is_trading_day": True}).to_parquet(cal_path, index=False)
    df = bars(["2026-01-05", "2026-01-06", "2026-06-01"])
    write(tmp_path, "TEST", df)
    cal, source = dq.load_calendar(cal_path, tmp_path)
    assert source == "observed"
    assert pd.Timestamp("2026-01-05") in cal


def test_observed_calendar_is_the_union_of_symbols(tmp_path):
    write(tmp_path, "A", bars(["2026-12-07"]))
    write(tmp_path, "B", bars(["2026-12-08"]))
    cal = dq.derive_calendar(tmp_path)
    assert [str(t.date()) for t in cal] == ["2026-12-07", "2026-12-08"]


# --------------------------------------------------------------------------
# batch report
# --------------------------------------------------------------------------
def test_store_report_separates_breakdowns(tmp_path):
    write(tmp_path, "GOOD", bars(["2026-12-07", "2026-12-08", "2026-12-09"]))
    write(tmp_path, "OLD", bars(["2026-06-01", "2026-06-02", "2026-06-03"]))
    (tmp_path / "JUNK.parquet").write_bytes(b"nope")
    report = dq.audit_store(tmp_path, reference=date(2026, 12, 9),
                            thresholds={"min_sessions": 1})
    assert report["summary"]["symbols"] == 3
    assert report["summary"]["overall"]["broken"] == 1
    assert report["summary"]["overall"]["usable"] == 1
    assert report["summary"]["overall"]["stale"] == 1
    assert report["summary"]["integrity"]["ok"] == 2
    # the report must be JSON-serialisable: it is written to disk verbatim
    json.loads(json.dumps(report, ensure_ascii=False))


def test_report_is_written_with_persian_intact(tmp_path):
    write(tmp_path, "فولاد", bars(["2026-12-09"]))
    report = dq.audit_store(tmp_path, reference=date(2026, 12, 9),
                            thresholds={"min_sessions": 1})
    out = dq.write_report(report, tmp_path / "q.json")
    text = out.read_text(encoding="utf-8")
    assert "فولاد" in text
    assert json.loads(text)["symbols"]["فولاد"]["integrity"] == "ok"


def test_cli_exit_code_is_zero_when_nothing_is_broken(tmp_path, capsys):
    write(tmp_path, "GOOD", bars(["2026-12-09"]))
    rc = dq.main(["--bars-dir", str(tmp_path), "--reference-date", "2026-12-09",
                  "--out", str(tmp_path / "q.json"), "--min-sessions", "1"])
    assert rc == 0
    assert "usable" in capsys.readouterr().out


def test_cli_exit_code_is_nonzero_when_something_is_broken(tmp_path):
    (tmp_path / "JUNK.parquet").write_bytes(b"nope")
    rc = dq.main(["--bars-dir", str(tmp_path), "--reference-date", "2026-12-09",
                  "--out", str(tmp_path / "q.json")])
    assert rc == 1
