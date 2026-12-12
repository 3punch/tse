"""Universe discovery and planning — tested without a network.

The sandbox cannot reach TSETMC, so the fetcher is injected. What these tests
pin is the part that decides *which* symbols to fetch, because a wrong list is
the expensive mistake: it costs hours of download and poisons every number
downstream.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts import fetch_universe as fu                      # noqa: E402
from scripts import expand_universe as eu                    # noqa: E402


# ---------------------------------------------------------------------------
# discovery
# ---------------------------------------------------------------------------
def _client(payload_by_path: dict):
    def client(path):
        for key, payload in payload_by_path.items():
            if key in path:
                if isinstance(payload, Exception):
                    raise payload
                return payload
        raise RuntimeError(f"404 {path}")
    return client


def test_discovery_finds_a_list_and_ranks_by_traded_value():
    payload = {"indexBff": {"indexPortfolio": [
        {"lVal30": "کم‌معامله", "insCode": "1", "qTotCap": 100},
        {"lVal30": "پرمعامله", "insCode": "2", "qTotCap": 9_000},
        {"lVal30": "میانه", "insCode": "3", "qTotCap": 500},
    ]}}
    res = fu.discover(client=_client({"Index": payload}))
    assert res["ok"] is True
    assert [r["symbol"] for r in res["rows"]] == ["پرمعامله", "میانه", "کم‌معامله"]
    assert res["rows"][0]["ins_code"] == "2"


def test_discovery_tries_the_next_endpoint_when_one_404s():
    payload = {"marketWatch": [{"lVal30": "فولاد", "qTotCap": 10}]}
    client = _client({"Index/GetIndexPortfolioList": RuntimeError("404"),
                      "MarketWatch": payload})
    res = fu.discover(client=client)
    assert res["ok"] is True and res["rows"][0]["symbol"] == "فولاد"


def test_discovery_fails_rather_than_inventing_a_list():
    """No list must never become 'here are some names I know'."""
    res = fu.discover(client=_client({}))
    assert res["ok"] is False
    assert res["rows"] == [] and res["count"] == 0


def test_discovery_survives_a_payload_shape_it_does_not_know():
    res = fu.discover(client=_client({"Index": {"somethingElse": [1, 2, 3]}}))
    assert res["ok"] is False


def test_rows_without_a_symbol_are_dropped():
    payload = {"indexPortfolio": [
        {"lVal30": "فولاد", "qTotCap": 5},
        {"insCode": "9", "qTotCap": 99},          # no symbol name at all
    ]}
    res = fu.discover(client=_client({"Index": payload}))
    assert [r["symbol"] for r in res["rows"]] == ["فولاد"]


def test_names_are_stripped_so_a_stray_space_is_not_a_different_symbol():
    payload = {"indexPortfolio": [{"lVal30": " فولاد ", "qTotCap": 5}]}
    res = fu.discover(client=_client({"Index": payload}))
    assert res["rows"][0]["symbol"] == "فولاد"


# ---------------------------------------------------------------------------
# planning
# ---------------------------------------------------------------------------
def test_plan_skips_symbols_already_on_disk():
    rows = [{"symbol": s, "value": v}
            for s, v in [("فولاد", 900), ("تازه۱", 800), ("عیار", 700), ("تازه۲", 600)]]
    p = fu.plan(rows, top=10, existing=["فولاد", "عیار"])
    assert p["target"] == ["تازه۱", "تازه۲"]
    assert set(p["skipped_existing"]) == {"فولاد", "عیار"}


def test_plan_honours_top_and_reports_a_shortfall():
    rows = [{"symbol": f"s{i}", "value": 100 - i} for i in range(10)]
    p = fu.plan(rows, top=3, existing=[])
    assert len(p["target"]) == 3
    # ranking order must survive: the most liquid three, not an arbitrary three
    assert p["target"] == ["s0", "s1", "s2"]
    assert fu.plan(rows, top=50, existing=[])["shortfall"] == 40


def test_plan_is_empty_when_everything_is_already_held():
    rows = [{"symbol": "فولاد", "value": 1}]
    p = fu.plan(rows, top=5, existing=["فولاد"])
    assert p["target"] == [] and p["shortfall"] == 5


# ---------------------------------------------------------------------------
# the downloader's two old bugs
# ---------------------------------------------------------------------------
def test_a_stored_year_with_no_rows_is_refetched_not_frozen(tmp_path, monkeypatch):
    """`if out.exists(): return 'exists'` made an empty year permanent."""
    monkeypatch.setattr(eu, "RAW", tmp_path)
    monkeypatch.setattr(eu, "ROOT", tmp_path)
    sym_dir = tmp_path / "فولاد"
    sym_dir.mkdir(parents=True)
    # a year file exists but holds nothing usable
    pd.DataFrame(columns=eu.COLS).to_parquet(sym_dir / "1402.parquet", index=False)

    called = {"n": 0}

    class FakeAtt:
        @staticmethod
        def get_intraday(*a, **k):
            called["n"] += 1
            return pd.DataFrame({
                "DateTime": pd.date_range("2023-01-01", periods=5, freq="B"),
                "Open": 1, "High": 2, "Low": 1, "Close": 1,
                "Volume": 10, "TradeCount": 1})

    monkeypatch.setitem(sys.modules, "algotik_tse", FakeAtt)
    r = eu.download_one("فولاد", 1402)
    assert called["n"] == 1, "an empty stored year must be downloaded again"
    assert r["status"] == "ok" and r["rows"] == 5


def test_a_good_stored_year_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(eu, "RAW", tmp_path)
    monkeypatch.setattr(eu, "ROOT", tmp_path)
    sym_dir = tmp_path / "فولاد"
    sym_dir.mkdir(parents=True)
    pd.DataFrame({"DateTime": pd.date_range("2023-01-01", periods=3),
                  "Open": 1, "High": 1, "Low": 1, "Close": 1,
                  "Volume": 1, "TradeCount": 1, "Symbol": "فولاد"}
                 ).to_parquet(sym_dir / "1402.parquet", index=False)

    class Boom:
        @staticmethod
        def get_intraday(*a, **k):
            raise AssertionError("must not re-download a good year")

    monkeypatch.setitem(sys.modules, "algotik_tse", Boom)
    r = eu.download_one("فولاد", 1402)
    assert r["status"] == "exists" and r["rows"] == 3


def test_merge_writes_the_store_schema(tmp_path, monkeypatch):
    monkeypatch.setattr(eu, "RAW", tmp_path / "raw")
    monkeypatch.setattr(eu, "FINAL", tmp_path / "final")
    monkeypatch.setattr(eu, "ROOT", tmp_path)
    (tmp_path / "final").mkdir(parents=True)
    d = tmp_path / "raw" / "نماد"
    d.mkdir(parents=True)
    for yr in (1402, 1403):
        pd.DataFrame({"DateTime": pd.date_range(f"{yr - 1379 + 2000}-01-01", periods=3),
                      "Open": 1, "High": 1, "Low": 1, "Close": 1,
                      "Volume": 1, "TradeCount": 1, "Symbol": "نماد"}
                     ).to_parquet(d / f"{yr}.parquet", index=False)
    monkeypatch.setattr(eu, "ROOT", tmp_path)
    m = eu.merge_one("نماد")
    assert m["status"] == "ok" and m["years"] == 2
    stored = pd.read_parquet(tmp_path / "final" / "نماد.parquet")
    assert list(stored.columns) == eu.COLS
    assert stored["DateTime"].is_monotonic_increasing


def test_run_returns_a_manifest_not_just_prints(tmp_path, monkeypatch):
    monkeypatch.setattr(eu, "RAW", tmp_path / "raw")
    monkeypatch.setattr(eu, "FINAL", tmp_path / "final")
    monkeypatch.setattr(eu, "MANIFEST", tmp_path / "manifest.json")
    m = eu.run(["نماد"], merge_only=True)
    assert "merged" in m and m["merged"][0]["symbol"] == "نماد"
    assert json.loads((tmp_path / "manifest.json").read_text())["merged"]


def test_discovery_falls_back_to_working_market_watch(monkeypatch):
    """The index views can 404 while the live market tab still works."""
    from live import bourse
    from live.sources import tsetmc

    def _dead(path):
        raise RuntimeError("404")

    monkeypatch.setattr(tsetmc, "_get", _dead)
    monkeypatch.setattr(bourse, "_watch_rows", lambda: [
        {"symbol": "ومعادن", "name": "توسعه معادن", "value": 100},
        {"symbol": "صندوق", "name": "صندوق س. آوند", "value": 999},
        {"symbol": "اراد", "name": "مرابحه عام دولت", "value": 998},
    ])
    res = fu.discover()
    assert res["ok"] and res["source"] == "market_watch"
    assert [r["symbol"] for r in res["rows"]] == ["ومعادن"]
