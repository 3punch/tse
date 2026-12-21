"""Tests for scripts/refresh_bars.py.

The refresh path is the one place where a bug can destroy history, so the tests
here are written against the refusals as much as the successes. No test touches
the network: fetchers are fakes, which is precisely why the module takes one as
an argument.
"""

from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest

from scripts import refresh_bars as rb

COLS = rb.COLS

# Test fixtures are 1-3 sessions long; the production default (60) would call
# every one of them broken and short-circuit the behaviour under test.
SMALL = {"min_sessions": 1}


def frame(days: list[str], *, start_price: float = 1000.0,
          source_col: str = "DateTime") -> pd.DataFrame:
    rows = []
    px = start_price
    for day in days:
        for h in range(3):
            rows.append({
                "DateTime": pd.Timestamp(f"{day} 09:00") + pd.Timedelta(hours=h),
                "Open": px, "High": px + 2, "Low": px - 2, "Close": px + 1,
                "Volume": 500.0, "TradeCount": 7, "Symbol": "TEST",
            })
            px += 1
    return pd.DataFrame(rows).rename(columns={"DateTime": source_col})


def stored(tmp_path, days: list[str], name: str = "TEST") -> "pd.DataFrame":
    df = frame(days)
    df[COLS].to_parquet(tmp_path / f"{name}.parquet", index=False)
    return df


def fake_fetcher(days: list[str], *, calls: list | None = None,
                 price: float = 1000.0):
    """A fetcher that always returns `days`, recording how it was called."""
    def fetch(ins_code: str, symbol: str, start: pd.Timestamp, end: pd.Timestamp):
        if calls is not None:
            calls.append({"ins_code": ins_code, "symbol": symbol,
                          "start": start, "end": end})
        return frame(days, start_price=price)
    fetch.__name__ = "fake_fetcher"
    return fetch


# --------------------------------------------------------------------------
# normalization
# --------------------------------------------------------------------------
def test_normalize_accepts_a_datetime_index():
    df = frame(["2026-12-08"]).set_index("DateTime")
    out = rb._normalize(df, "TEST")
    assert list(out.columns) == COLS
    assert len(out) == 3


def test_normalize_renames_a_date_column():
    df = frame(["2026-12-08"], source_col="date")
    out = rb._normalize(df, "TEST")
    assert "DateTime" in out.columns


def test_normalize_rejects_a_frame_without_prices():
    with pytest.raises(ValueError, match="missing columns"):
        rb._normalize(pd.DataFrame({"DateTime": ["2026-12-08"], "x": [1]}), "TEST")


def test_normalize_fills_a_missing_trade_count():
    df = frame(["2026-12-08"]).drop(columns=["TradeCount"])
    out = rb._normalize(df, "TEST")
    assert (out["TradeCount"] == 0).all()


def test_normalize_dedupes_keeping_the_last_row():
    df = frame(["2026-12-08"])
    dupe = pd.concat([df, df.iloc[[0]].assign(Close=9999.0)], ignore_index=True)
    out = rb._normalize(dupe, "TEST")
    assert len(out) == len(df)
    assert out.iloc[0]["Close"] == 9999.0


# --------------------------------------------------------------------------
# incremental merge
# --------------------------------------------------------------------------
def test_merge_appends_only_new_bars(tmp_path):
    stored(tmp_path, ["2026-12-07", "2026-12-08"])
    incoming = frame(["2026-12-08", "2026-12-09"])       # one day overlaps
    merged, warns = rb.merge_incremental(tmp_path / "TEST.parquet", incoming,
                                         symbol="TEST")
    assert warns == []
    days = merged["DateTime"].dt.normalize().unique()
    assert len(days) == 3                                # 7, 8, 9 — no duplicate 8
    assert len(merged) == 9


def test_merge_overlap_corrects_a_truncated_last_session(tmp_path):
    """The reason `overlap_days` exists.

    A last session captured mid-day has 1 bar where a full one has 3. A refresh
    that re-fetches that day must replace it, not keep the truncated version.
    """
    full = frame(["2026-12-08"])
    truncated = full.iloc[:1]
    truncated[COLS].to_parquet(tmp_path / "TEST.parquet", index=False)

    merged, _ = rb.merge_incremental(tmp_path / "TEST.parquet", full, symbol="TEST")
    assert len(merged) == len(full)


def test_merge_refuses_to_shrink(tmp_path, monkeypatch):
    """A merge that loses a distinct timestamp must refuse, not write.

    No honest fetch produces this, which is exactly why it needs a forced test:
    the guard is the last line of defence against a broken fetch silently
    rewriting history.
    """
    stored(tmp_path, ["2026-12-07", "2026-12-08", "2026-12-09"])
    real_concat = pd.concat

    def lossy(frames, **kw):
        out = real_concat(frames, **kw)
        return out.iloc[:2]

    monkeypatch.setattr(pd, "concat", lossy)
    with pytest.raises(ValueError, match="کم می کرد"):
        rb.merge_incremental(tmp_path / "TEST.parquet",
                             frame(["2026-12-09"]), symbol="TEST", allow_gap=True)


def test_merge_refuses_a_non_overlapping_window(tmp_path):
    stored(tmp_path, ["2026-06-01", "2026-06-02"])
    incoming = frame(["2026-12-08", "2026-12-09"])
    with pytest.raises(ValueError, match="بدون همپوشانی"):
        rb.merge_incremental(tmp_path / "TEST.parquet", incoming, symbol="TEST")


def test_merge_can_accept_a_gap_when_explicitly_allowed(tmp_path):
    stored(tmp_path, ["2026-06-01", "2026-06-02"])
    incoming = frame(["2026-12-08", "2026-12-09"])
    merged, warns = rb.merge_incremental(tmp_path / "TEST.parquet", incoming,
                                         symbol="TEST", allow_gap=True)
    assert warns and "شکاف" in warns[0]
    assert len(merged) == 12


def test_merge_of_an_empty_fetch_is_a_no_op(tmp_path):
    stored(tmp_path, ["2026-12-08"])
    merged, warns = rb.merge_incremental(tmp_path / "TEST.parquet",
                                         pd.DataFrame(columns=COLS), symbol="TEST")
    assert len(merged) == 3
    assert warns == []


def test_merge_creates_the_file_when_absent(tmp_path):
    merged, _ = rb.merge_incremental(tmp_path / "NEW.parquet",
                                     frame(["2026-12-08"]), symbol="NEW")
    assert len(merged) == 3
    assert (merged["Symbol"] == "NEW").all()


# --------------------------------------------------------------------------
# atomic write
# --------------------------------------------------------------------------
def test_atomic_write_leaves_no_temp_file(tmp_path):
    p = tmp_path / "X.parquet"
    rb._atomic_write(frame(["2026-12-08"])[COLS], p)
    assert p.exists()
    assert not list(tmp_path.glob("*.tmp"))


def test_atomic_write_does_not_truncate_on_failure(tmp_path, monkeypatch):
    """If serialisation explodes, the existing file must be exactly as it was."""
    p = tmp_path / "X.parquet"
    rb._atomic_write(frame(["2026-12-08"])[COLS], p)
    before = p.read_bytes()

    def boom(*a, **k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(pd.DataFrame, "to_parquet", boom)
    with pytest.raises(RuntimeError):
        rb._atomic_write(frame(["2026-12-09"])[COLS], p)
    assert p.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))


# --------------------------------------------------------------------------
# planning
# --------------------------------------------------------------------------
def test_plan_skips_a_fresh_file(tmp_path):
    stored(tmp_path, ["2026-12-09"])
    plans = rb.plan_refresh(["TEST"], bars_dir=tmp_path,
                            ins_codes={"TEST": "123"}, quality_thresholds=SMALL,
                            reference=date(2026, 12, 9))
    assert plans[0].action == "skip"
    assert "به روز" in plans[0].reason


def test_plan_fetches_from_last_bar_minus_overlap(tmp_path):
    stored(tmp_path, ["2026-11-01", "2026-11-02"])
    plans = rb.plan_refresh(["TEST"], bars_dir=tmp_path,
                            ins_codes={"TEST": "123"}, quality_thresholds=SMALL,
                            reference=date(2026, 12, 9), overlap_days=3)
    p = plans[0]
    assert p.action == "fetch"
    assert p.last == pd.Timestamp("2026-11-02 11:00")
    assert p.start == pd.Timestamp("2026-10-30")     # last day - 3
    assert p.end == pd.Timestamp("2026-12-09")


def test_plan_skips_a_symbol_without_an_ins_code(tmp_path):
    stored(tmp_path, ["2026-12-01"])
    plans = rb.plan_refresh(["TEST"], bars_dir=tmp_path, ins_codes={}, quality_thresholds=SMALL,
                            reference=date(2026, 12, 9))
    assert plans[0].action == "skip"
    assert "ins_code" in plans[0].reason


def test_plan_skips_a_broken_file_instead_of_patching_it(tmp_path):
    # a file with a real date on disk but corrupt contents: `_last_timestamp`
    # returns None for unreadable files, so the defect must survive that path too
    (tmp_path / "TEST.parquet").write_bytes(b"garbage")
    assert rb._last_timestamp(tmp_path / "TEST.parquet") is None
    plans = rb.plan_refresh(["TEST"], bars_dir=tmp_path,
                            ins_codes={"TEST": "123"}, quality_thresholds=SMALL,
                            reference=date(2026, 12, 9))
    assert plans[0].action == "skip"
    assert "خراب" in plans[0].reason


def test_plan_fetches_a_missing_file_over_the_gap_window(tmp_path):
    plans = rb.plan_refresh(["NEW"], bars_dir=tmp_path,
                            ins_codes={"NEW": "123"}, quality_thresholds=SMALL,
                            reference=date(2026, 12, 9), fetch_gap_days=30)
    p = plans[0]
    assert p.action == "fetch"
    assert p.start == pd.Timestamp("2026-11-09")


# --------------------------------------------------------------------------
# apply + run
# --------------------------------------------------------------------------
def test_apply_updates_the_file_and_reports_the_new_last_bar(tmp_path):
    stored(tmp_path, ["2026-12-07", "2026-12-08"])
    plan = rb.plan_refresh(["TEST"], bars_dir=tmp_path, ins_codes={"TEST": "1"}, quality_thresholds=SMALL,
                           reference=date(2026, 12, 9))[0]
    res = rb.apply_plan(plan, fake_fetcher(["2026-12-08", "2026-12-09"]))
    assert res.status == "updated"
    assert res.rows_before == 6
    assert res.rows_after == 9
    assert res.new_last.startswith("2026-12-09")
    assert len(res.sha256) == 64


def test_apply_reports_unchanged_when_the_fetch_adds_nothing(tmp_path):
    stored(tmp_path, ["2026-12-08", "2026-12-09"])       # up to date as of ref
    plan = rb.plan_refresh(["TEST"], bars_dir=tmp_path, ins_codes={"TEST": "1"},
                           quality_thresholds=SMALL,
                           reference=date(2026, 12, 10))[0]
    res = rb.apply_plan(plan, fake_fetcher(["2026-12-09"]))
    assert res.status == "unchanged"
    assert res.added_rows == 0


def test_apply_turns_a_fetcher_failure_into_an_error_result_not_a_raise(tmp_path):
    stored(tmp_path, ["2026-12-08"])
    plan = rb.plan_refresh(["TEST"], bars_dir=tmp_path, ins_codes={"TEST": "1"}, quality_thresholds=SMALL,
                           reference=date(2026, 12, 9))[0]

    def broken(*a, **k):
        raise ConnectionError("TLS reset")

    res = rb.apply_plan(plan, broken)
    assert res.status == "error"
    assert "TLS reset" in res.detail
    # and the stored file is untouched
    assert len(pd.read_parquet(tmp_path / "TEST.parquet")) == 3


def test_apply_in_dry_run_writes_nothing(tmp_path):
    stored(tmp_path, ["2026-12-08"])
    before = (tmp_path / "TEST.parquet").read_bytes()
    plan = rb.plan_refresh(["TEST"], bars_dir=tmp_path, ins_codes={"TEST": "1"}, quality_thresholds=SMALL,
                           reference=date(2026, 12, 9))[0]
    res = rb.apply_plan(plan, fake_fetcher(["2026-12-09"]), dry_run=True)
    assert res.status == "planned"
    assert (tmp_path / "TEST.parquet").read_bytes() == before


def test_refresh_writes_a_manifest(tmp_path):
    stored(tmp_path, ["2026-12-08"])
    mpath = tmp_path / "m.json"
    m = rb.refresh(["TEST"], bars_dir=tmp_path, ins_codes={"TEST": "1"}, quality_thresholds=SMALL,
                   fetcher=fake_fetcher(["2026-12-08", "2026-12-09"]),
                   reference=date(2026, 12, 9), workers=1,
                   manifest_path=mpath)
    assert m["summary"]["statuses"]["updated"] == 1
    on_disk = json.loads(mpath.read_text(encoding="utf-8"))
    assert on_disk["summary"] == m["summary"]
    assert on_disk["history"]                       # rolling history started


def test_refresh_manifest_keeps_a_bounded_history(tmp_path):
    mpath = tmp_path / "m.json"
    mpath.write_text(json.dumps({"history": [{"n": i} for i in range(50)]}),
                     encoding="utf-8")
    stored(tmp_path, ["2026-12-08"])
    rb.refresh(["TEST"], bars_dir=tmp_path, ins_codes={"TEST": "1"}, quality_thresholds=SMALL,
               fetcher=fake_fetcher(["2026-12-09"]), reference=date(2026, 12, 9),
               workers=1, manifest_path=mpath)
    assert len(json.loads(mpath.read_text(encoding="utf-8"))["history"]) == 30


def test_refresh_does_not_write_a_manifest_on_dry_run(tmp_path):
    stored(tmp_path, ["2026-12-08"])
    mpath = tmp_path / "m.json"
    rb.refresh(["TEST"], bars_dir=tmp_path, ins_codes={"TEST": "1"}, quality_thresholds=SMALL,
               fetcher=fake_fetcher(["2026-12-09"]), reference=date(2026, 12, 9),
               workers=1, dry_run=True, manifest_path=mpath)
    assert not mpath.exists()


def test_refresh_survives_one_symbol_failing(tmp_path):
    # both files are outdated relative to ref, so both must be planned
    stored(tmp_path, ["2026-12-01"], name="A")
    stored(tmp_path, ["2026-12-01"], name="B")

    def flaky(ins_code, symbol, start, end):
        if symbol == "B":
            raise TimeoutError("slow")
        return frame(["2026-12-01", "2026-12-09"])   # adds a session to A

    m = rb.refresh(["A", "B"], bars_dir=tmp_path,
                   ins_codes={"A": "1", "B": "2"}, quality_thresholds=SMALL, fetcher=flaky,
                   reference=date(2026, 12, 9), workers=2, manifest_path=False)
    assert m["summary"]["statuses"]["updated"] == 1
    assert m["summary"]["statuses"]["error"] == 1


def test_refresh_passes_the_planned_window_to_the_fetcher(tmp_path):
    stored(tmp_path, ["2026-11-20"])
    calls: list = []
    rb.refresh(["TEST"], bars_dir=tmp_path, ins_codes={"TEST": "42"}, quality_thresholds=SMALL,
               fetcher=fake_fetcher(["2026-12-09"], calls=calls),
               reference=date(2026, 12, 9), workers=1, manifest_path=False)
    assert calls[0]["ins_code"] == "42"
    assert calls[0]["start"] == pd.Timestamp("2026-11-17")
    assert calls[0]["end"] == pd.Timestamp("2026-12-09")


# --------------------------------------------------------------------------
# probe — shape only; the real call needs the network
# --------------------------------------------------------------------------
def test_probe_reports_unreachable_instead_of_raising(monkeypatch):
    from live.sources import tsetmc

    def dead(*a, **k):
        raise OSError("TLS reset")

    monkeypatch.setattr(tsetmc, "_get", dead)
    out = rb.probe("123")
    assert out["reachable"] is False
    assert out["recommended_source"] == "none"
    assert len(out["endpoints"]) == len(rb.PROBE_CASES)


def test_probe_recommends_intraday_when_it_answers(monkeypatch):
    from live.sources import tsetmc

    def only_intraday(path, **k):
        if "GetTradeHistory" in path:
            return {"tradeHistory": [{"pDrCotVal": 1000}]}
        return {}

    monkeypatch.setattr(tsetmc, "_get", only_intraday)
    out = rb.probe("123")
    assert out["reachable"] is True
    assert out["recommended_source"] == "cdn-intraday"


def test_cdn_fetcher_rejects_a_non_numeric_ins_code():
    f = rb.cdn_fetcher()
    with pytest.raises(ValueError, match="invalid ins_code"):
        f("", "TEST", pd.Timestamp("2026-12-08"), pd.Timestamp("2026-12-09"))


def test_cdn_fetcher_groups_pdrcotval_payload(monkeypatch):
    """The live CDN uses pDrCotVal, not a literal 'price' column."""
    from live.sources import tsetmc

    rows = [
        {"dEven": 0, "hEven": 93000, "pDrCotVal": 1000, "qTotTran5J": 10},
        {"dEven": 0, "hEven": 93300, "pDrCotVal": 1010, "qTotTran5J": 20},
    ]

    def fake_get(path, **kwargs):
        return {"tradeHistory": rows} if "GetTradeHistory" in path else {}

    monkeypatch.setattr(tsetmc, "_get", fake_get)
    f = rb.cdn_fetcher()
    out = f("123456789", "TEST", pd.Timestamp("2026-12-15"),
            pd.Timestamp("2026-12-15"))
    assert not out.empty
    assert float(out["Open"].iloc[0]) == 1000
    assert float(out["Close"].iloc[-1]) == 1010
    assert str(out["DateTime"].iloc[0])[:10] == "2026-12-15"


def test_cdn_fetcher_queries_tehran_sat_wed_not_thu_fri(monkeypatch):
    """TSE trades Saturday..Wednesday; Thu/Fri are the weekend."""
    from live.sources import tsetmc

    requested_dates: list[str] = []

    def fake_get(path, **kwargs):
        if "GetTradeHistory" in path:
            requested_dates.append(path.split("/")[3])
            return {"tradeHistory": [
                {"dEven": 0, "hEven": 93000, "pDrCotVal": 1000, "qTotTran5J": 10},
            ]}
        return {}

    monkeypatch.setattr(tsetmc, "_get", fake_get)
    f = rb.cdn_fetcher()
    # 2026-12-10 is Thursday, 11 Friday, 12 Saturday, 13 Sunday, 14 Monday
    out = f("123456789", "TEST", pd.Timestamp("2026-12-10"),
            pd.Timestamp("2026-12-14"))
    assert requested_dates == ["20261212", "20261213", "20261214"]
    assert len(out) == 3


def test_cdn_fetcher_sorts_reverse_trades_and_accepts_seconds_heven(monkeypatch):
    """Reverse-chronological tradeHistory must not invert Open/Close, and
    seconds-from-midnight hEven (e.g. 34200 = 09:30) must bin identically."""
    from live.sources import tsetmc

    rows = [
        {"dEven": 0, "hEven": 34320, "pDrCotVal": 1020, "qTotTran5J": 5},  # 09:32:00
        {"dEven": 0, "hEven": 34200, "pDrCotVal": 1000, "qTotTran5J": 10},  # 09:30:00
    ]

    def fake_get(path, **kwargs):
        return {"tradeHistory": rows} if "GetTradeHistory" in path else {}

    monkeypatch.setattr(tsetmc, "_get", fake_get)
    f = rb.cdn_fetcher()
    out = f("123456789", "TEST", pd.Timestamp("2026-12-14"),
            pd.Timestamp("2026-12-14"))
    assert len(out) == 1
    assert out["DateTime"].iloc[0] == pd.Timestamp("2026-12-14 09:30:00")
    assert float(out["Open"].iloc[0]) == 1000
    assert float(out["Close"].iloc[0]) == 1020
    assert float(out["Volume"].iloc[0]) == 15

