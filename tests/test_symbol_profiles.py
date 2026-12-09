"""Every tracked symbol must have a concise, source-backed Persian profile."""

from __future__ import annotations

from live.config import UNIVERSE
from live import profiles


def test_all_universe_symbols_have_profiles():
    data = profiles.load()
    assert data.get("source") == "TSETMC Instrument/GetInstrumentInfo"
    for sym in UNIVERSE:
        prof = profiles.get(sym)
        assert prof["name"], sym
        assert prof["sector"], sym
        assert len(prof["summary"]) >= 30, sym
        assert prof["source_url"].startswith("https://cdn.tsetmc.com/api/"), sym


def test_profile_loader_is_case_safe_and_cached():
    assert profiles.get("unknown") == {}
    assert profiles.get("فولاد") == profiles.get("فولاد")


def test_symbol_detail_exposes_profile(monkeypatch, tmp_path):
    from live import api, db

    path = tmp_path / "paper.db"
    db.init(path)
    real_connect = db.connect
    monkeypatch.setattr(api.db, "connect", lambda _p=None: real_connect(path))
    with real_connect(path) as con:
        con.execute("INSERT INTO instruments (ins_code,symbol,name) VALUES (?,?,?)",
                    ("test-code", "فولاد", "فولاد مبارکه"))
        con.execute("INSERT INTO quotes (ins_code,d_even,h_even,last,close,ref) "
                    "VALUES (?,?,?,?,?,?)",
                    ("test-code", 20261208, 120000, 100, 99, 98))
    detail = api.symbol_detail("فولاد", candles=5)
    assert detail["profile"]["sector"] == "فلزات اساسی"
    assert "فولادساز" in detail["profile"]["summary"]
