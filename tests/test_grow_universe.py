"""Growing the universe: batch import into the store, and what UNIVERSE means.

Two separate questions, kept separate on purpose:

* `import_bars` adds symbols the store does not have yet.
* `config.product_universe()` decides which symbols the *product* offers —
  which is not the same as `UNIVERSE` (the frozen research panel) and must not
  become it.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import import_bars as ib                                      # noqa: E402
from live import config                                        # noqa: E402


def frame(symbols=("فولاد", "عیار"), n=40, start="2024-01-01"):
    out = []
    for sym in symbols:
        out.append(pd.DataFrame({
            "Date": pd.date_range(start, periods=n, freq="B"),
            "Symbol": sym,
            "Open": range(1000, 1000 + n),
            "High": range(1010, 1010 + n),
            "Low": range(990, 990 + n),
            "Close": range(1005, 1005 + n),
            "Volume": 1000,
            "TradeCount": 10,
        }))
    return pd.concat(out, ignore_index=True)


# ---------------------------------------------------------------------------
# importing
# ---------------------------------------------------------------------------
def test_a_batch_creates_one_store_per_symbol(tmp_path):
    rep = ib.import_frame(frame(), bars_dir=tmp_path, min_rows=20)
    assert rep.added == ["عیار", "فولاد"] or set(rep.added) == {"عیار", "فولاد"}
    assert not rep.failed
    for sym in ("فولاد", "عیار"):
        stored = pd.read_parquet(tmp_path / f"{sym}.parquet")
        assert list(stored.columns) == ib.COLS
        assert (stored["Symbol"] == sym).all()
        assert len(stored) == 40


def test_store_schema_is_exactly_what_the_readers_expect(tmp_path):
    """live.bars / features_ta / screener all read this column list."""
    ib.import_frame(frame(), bars_dir=tmp_path, min_rows=20)
    stored = pd.read_parquet(tmp_path / "فولاد.parquet")
    assert list(stored.columns) == ["DateTime", "Open", "High", "Low", "Close",
                                    "Volume", "TradeCount", "Symbol"]
    assert stored["DateTime"].dt.tz is None, "naive local time, or the store shifts"


def test_reimporting_the_same_batch_does_not_duplicate(tmp_path):
    ib.import_frame(frame(), bars_dir=tmp_path, min_rows=20)
    rep = ib.import_frame(frame(), bars_dir=tmp_path, min_rows=20)
    assert set(rep.merged) == {"فولاد", "عیار"}
    assert len(pd.read_parquet(tmp_path / "فولاد.parquet")) == 40


def test_a_late_batch_extends_the_store_rather_than_replacing_it(tmp_path):
    ib.import_frame(frame(n=40), bars_dir=tmp_path, min_rows=20)
    later = frame(n=20, start="2024-03-01")     # overlaps the tail, adds new days
    ib.import_frame(later, bars_dir=tmp_path, min_rows=20)
    stored = pd.read_parquet(tmp_path / "فولاد.parquet")
    assert len(stored) > 40
    assert stored["DateTime"].is_monotonic_increasing
    assert not stored["DateTime"].duplicated().any()


def test_a_batch_that_would_drop_rows_leaves_the_store_alone(tmp_path):
    """The dangerous case: a short refetch silently truncating years."""
    ib.import_frame(frame(n=40), bars_dir=tmp_path, min_rows=20)
    before = pd.read_parquet(tmp_path / "فولاد.parquet")
    ib.import_frame(frame(n=3), bars_dir=tmp_path, min_rows=20)
    after = pd.read_parquet(tmp_path / "فولاد.parquet")
    assert len(after) == len(before) == 40


def test_one_bad_symbol_does_not_take_the_batch_with_it(tmp_path):
    bad = frame(("سالم",))
    broken = pd.DataFrame({"Date": ["2024-01-01"], "Symbol": ["خراب"],
                           "Open": [1], "High": [1], "Low": [1],
                           "Close": [None], "Volume": [0]})
    rep = ib.import_frame(pd.concat([bad, broken], ignore_index=True),
                          bars_dir=tmp_path, min_rows=5)
    assert "سالم" in rep.added
    assert "خراب" in rep.skipped or "خراب" in rep.failed
    assert (tmp_path / "سالم.parquet").exists()


def test_rows_with_a_bad_price_are_dropped_not_filled(tmp_path):
    df = frame(("فولاد",), n=10)
    df.loc[3, "Close"] = None
    df.loc[4, "Close"] = -5
    df.loc[5, "High"] = 1          # high < low
    rep = ib.import_frame(df, bars_dir=tmp_path, min_rows=1)
    assert rep.added == ["فولاد"]
    stored = pd.read_parquet(tmp_path / "فولاد.parquet")
    assert len(stored) == 7
    assert (stored["Close"] > 0).all()


def test_a_file_without_a_symbol_column_fails_loudly(tmp_path):
    path = tmp_path / "nope.csv"
    pd.DataFrame({"Date": ["2024-01-01"], "Close": [1]}).to_csv(path, index=False)
    with pytest.raises(ib.BatchError) as exc:
        ib.read_batch(path)
    assert "Symbol" in str(exc.value)


def test_column_aliases_are_accepted(tmp_path):
    df = frame(("فولاد",), n=5).rename(columns={"Date": "datetime",
                                                "Volume": "vol",
                                                "TradeCount": "trades"})
    csv = tmp_path / "b.csv"
    df.to_csv(csv, index=False)
    got = ib.read_batch(csv)
    assert {"DateTime", "Volume", "TradeCount"} <= set(got.columns)


def test_missing_trade_count_is_a_gap_not_an_error(tmp_path):
    df = frame(("فولاد",), n=5).drop(columns=["TradeCount"])
    rep = ib.import_frame(df, bars_dir=tmp_path, min_rows=1)
    assert rep.added == ["فولاد"]
    assert (pd.read_parquet(tmp_path / "فولاد.parquet")["TradeCount"] == 0).all()


def test_dry_run_writes_nothing(tmp_path):
    rep = ib.import_frame(frame(), bars_dir=tmp_path, min_rows=20, dry_run=True)
    assert set(rep.added) == {"فولاد", "عیار"}
    assert not list(tmp_path.glob("*.parquet"))


def test_csv_parquet_and_json_all_read(tmp_path):
    df = frame(("فولاد",), n=5)
    csv, pq, js = tmp_path / "a.csv", tmp_path / "a.parquet", tmp_path / "a.json"
    df.to_csv(csv, index=False)
    df.to_parquet(pq, index=False)
    js.write_text(df.to_json(orient="records", date_format="iso"), encoding="utf-8")
    for path in (csv, pq, js):
        assert len(ib.read_batch(path)) == 5, path


# ---------------------------------------------------------------------------
# what the product offers
# ---------------------------------------------------------------------------
def test_product_universe_is_the_frozen_list_plus_the_store(tmp_path):
    for sym in ("فولاد", "نمادتازه"):
        (tmp_path / f"{sym}.parquet").write_bytes(b"")
    got = config.product_universe(tmp_path)
    assert got[:len(config.UNIVERSE)] == config.UNIVERSE, "frozen order must hold"
    assert "نمادتازه" in got


def test_the_frozen_universe_is_not_widened_by_data(tmp_path):
    """Growing the store must not change what the research panel means."""
    assert len(config.UNIVERSE) == 33
    assert len(config.RESEARCH_UNIVERSE) == 20
    (tmp_path / "چیزی.parquet").write_bytes(b"")
    config.product_universe(tmp_path)
    assert len(config.UNIVERSE) == 33


def test_a_missing_store_directory_is_empty_not_fatal(tmp_path):
    assert config.store_symbols(tmp_path / "does-not-exist") == []
    assert config.product_universe(tmp_path / "does-not-exist") == config.UNIVERSE


def test_product_universe_has_no_duplicates(tmp_path):
    (tmp_path / "فولاد.parquet").write_bytes(b"")
    got = config.product_universe(tmp_path)
    assert len(got) == len(set(got))


# ---------------------------------------------------------------------------
# the export bundle
# ---------------------------------------------------------------------------
sys.path.insert(0, str(ROOT / "scripts"))
import export_bundle as eb                                    # noqa: E402


def _store(tmp_path, symbols=("فولاد", "عیار")):
    ib.import_frame(frame(symbols, n=12), bars_dir=tmp_path, min_rows=1)
    return tmp_path


def test_bundle_carries_a_manifest_for_every_symbol(tmp_path):
    d = _store(tmp_path)
    res = eb.export(d, tmp_path / "b.zip")
    assert res["symbol_count"] == 2
    assert set(res["manifest"]["symbols"]) == {"فولاد", "عیار"}
    for entry in res["manifest"]["symbols"].values():
        assert entry["rows"] == 12
        assert len(entry["sha256"]) == 64
        assert entry["first"] and entry["last"]


def test_a_bundle_verifies_against_itself(tmp_path):
    d = _store(tmp_path)
    res = eb.export(d, tmp_path / "b.zip")
    assert eb.verify(res["bundle"])["ok"] is True


def test_verification_notices_a_tampered_member(tmp_path):
    import zipfile
    d = _store(tmp_path)
    res = eb.export(d, tmp_path / "b.zip")
    tampered = tmp_path / "t.zip"
    with zipfile.ZipFile(res["bundle"]) as src, zipfile.ZipFile(tampered, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name.startswith("bars/"):
                data = data + b"x"        # same name, different bytes
            dst.writestr(name, data)
    out = eb.verify(tampered)
    assert out["ok"] is False and len(out["mismatched"]) == 2


def test_exporting_an_empty_directory_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        eb.export(tmp_path, tmp_path / "b.zip")


# ---------------------------------------------------------------------------
# the validation label: growth must be visible, not silent
# ---------------------------------------------------------------------------
def test_every_screener_row_says_whether_it_is_inside_the_frozen_panel(tmp_path):
    from live import screener

    ib.import_frame(frame(("فولاد", "نمادتازه"), n=60, start="2024-01-01"),
                    bars_dir=tmp_path, min_rows=1)
    rows, _ = screener.build(bars_dir=tmp_path, timeframe="1w")
    by_sym = {r["symbol"]: r["outside_research_panel"] for r in rows}
    assert by_sym["فولاد"] is False, "فولاد is in the research panel"
    assert by_sym["نمادتازه"] is True, "a new symbol is outside the panel"


def test_market_summary_counts_the_symbols_that_are_outside_the_panel(tmp_path):
    from live import screener

    ib.import_frame(frame(("فولاد", "تازه۱", "تازه۲"), n=60), bars_dir=tmp_path, min_rows=1)
    rows, _ = screener.build(bars_dir=tmp_path, timeframe="1w")
    assert screener.summary(rows)["outside_research_panel"] == 2


def test_rule_hash_changes_when_only_the_store_grows(tmp_path, monkeypatch):
    """The suffix must key off the store, or 18 new symbols record as frozen."""
    from live import config, scorer

    base = scorer.rule_hash(scorer.usable()) if hasattr(scorer, "rule_hash") else None
    monkeypatch.setattr(config, "store_symbols",
                        lambda bars_dir=None: [f"s{i}" for i in range(20)])
    small = scorer.live_rule_hash("momentum")
    monkeypatch.setattr(config, "store_symbols",
                        lambda bars_dir=None: [f"s{i}" for i in range(51)])
    big = scorer.live_rule_hash("momentum")
    assert small != big, "growing the store must change the recorded rule hash"
    assert "UNVALIDATED" in big and "expanded51" in big


def test_rule_hash_is_unchanged_at_the_frozen_panel_size(monkeypatch):
    from live import config, scorer

    monkeypatch.setattr(config, "UNIVERSE", list(config.RESEARCH_UNIVERSE))
    monkeypatch.setattr(config, "store_symbols",
                        lambda bars_dir=None: list(config.RESEARCH_UNIVERSE))
    assert scorer.live_rule_hash("momentum") == scorer.rule_hash("momentum")


# ---------------------------------------------------------------------------
# the candidate list
# ---------------------------------------------------------------------------
def test_candidate_list_is_a_plan_and_never_leaks_into_the_universe():
    import json
    cfg = json.loads((ROOT / "configs" / "candidate_symbols.json")
                     .read_text(encoding="utf-8"))
    names = [r["symbol"] for k in ("stage_1_most_liquid", "stage_2_sector_coverage",
                                   "optional_wider") for r in cfg[k]]
    assert len(names) == len(set(names)) == 18
    # a candidate is a plan, not data: none may be in the product universe
    assert not (set(names) & set(config.product_universe()))


def test_stage_one_is_ordered_by_liquidity():
    import json
    cfg = json.loads((ROOT / "configs" / "candidate_symbols.json")
                     .read_text(encoding="utf-8"))
    vals = [r["value_bn"] for r in cfg["stage_1_most_liquid"]]
    assert vals == sorted(vals, reverse=True)
    assert all(all({"symbol", "value_bn", "why"} <= set(r) for r in cfg[k])
               for k in ("stage_1_most_liquid", "stage_2_sector_coverage"))
