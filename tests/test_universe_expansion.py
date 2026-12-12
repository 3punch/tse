"""Tests for the frozen research universe vs expanded live watch universe."""

from __future__ import annotations

import pytest

from live.config import INS_CODES, NEW_SYMBOLS, RESEARCH_UNIVERSE, UNIVERSE
from scripts import phase1_features as p1


@pytest.fixture
def client(tmp_path, monkeypatch):
    """No lifespan, temp DB, temp settings, no market access.

    `with TestClient(app)` used to run the real startup: db.init() on
    live/paper.db, history.backfill(), symbols.rebuild() and a daemon
    engine.loop -> tsetmc.snapshot(). Reading the universe config needs none of
    it. Starlette runs lifespan only inside `TestClient.__enter__`, so a client
    built without `with` serves requests through the real app with no startup.
    """
    from fastapi.testclient import TestClient

    from live import db, engine, strategies
    from live.api import app
    from live.sources import tsetmc

    db_path = tmp_path / "paper.db"
    db.init(db_path)
    real_connect, real_session = db.connect, db.session
    # db.init/connect/session bind their DB_PATH default at import time, so the
    # module functions must be patched; changing the constant alone does nothing.
    monkeypatch.setattr(db, "init", lambda *a, **k: None)
    monkeypatch.setattr(db, "connect", lambda *a, **k: real_connect(db_path))
    monkeypatch.setattr(db, "session", lambda *a, **k: real_session(db_path))
    # Defaults only: the universes asserted below come from live.config, so the
    # developer's saved settings must not be able to influence this test.
    monkeypatch.setattr(strategies, "SETTINGS_PATH",
                        tmp_path / "user_settings.json")

    def _no_market(*a, **k):
        raise AssertionError("test isolation breached: live market access")

    monkeypatch.setattr(tsetmc, "snapshot", _no_market)
    engine_calls: list[tuple] = []
    monkeypatch.setattr(engine, "loop",
                        lambda *a, **k: engine_calls.append((a, k)))
    yield TestClient(app)          # no `with`: the real lifespan must not run
    assert engine_calls == [], "engine.loop was started by the test suite"


def test_research_universe_is_still_frozen_at_twenty():
    assert len(RESEARCH_UNIVERSE) == 20
    assert len(set(RESEARCH_UNIVERSE)) == 20
    assert UNIVERSE[:20] == RESEARCH_UNIVERSE


def test_new_symbols_are_watch_only_and_resolvable():
    assert len(NEW_SYMBOLS) == 13
    assert len(set(NEW_SYMBOLS)) == 13
    assert not set(NEW_SYMBOLS) & set(RESEARCH_UNIVERSE)
    for s in NEW_SYMBOLS:
        assert INS_CODES[s].isdigit(), s
        assert p1.SECTOR[s], s


def test_universe_has_no_duplicates_and_full_ins_codes():
    assert len(UNIVERSE) == 33
    assert len(set(UNIVERSE)) == 33
    assert all(s in INS_CODES for s in UNIVERSE)



def test_live_rule_hash_marks_expansion_as_unvalidated():
    """The suffix must follow the STORE, not just UNIVERSE.

    This used to assert the literal `expanded33` — the size of UNIVERSE. But
    the store can grow without UNIVERSE moving (that is the whole point of
    keeping the frozen panel frozen), and growing the cross-section from 33 to
    51 names changes the rank pool exactly as much as editing UNIVERSE would.
    Pinning the literal would have recorded 18 new symbols as the same frozen
    rule. So the test derives the expected count the same way the code does.
    """
    from live import config, scorer
    from live.config import store_symbols

    assert scorer.rule_hash("h3") == "h3_triple_barrier_v1"
    n = max(len(config.UNIVERSE), len(store_symbols()))
    assert scorer.live_rule_hash("h3") == \
        f"h3_triple_barrier_v1__expanded{n}_UNVALIDATED"



def test_config_api_exposes_frozen_and_live_universes(client):
    d = client.get("/api/config").json()
    assert d["universes"]["research"] == RESEARCH_UNIVERSE
    assert d["universes"]["new"] == NEW_SYMBOLS
    assert d["universes"]["live"] == UNIVERSE


def test_quarantined_store_is_never_offered_to_the_product(tmp_path):
    """A stored file with no trades must not become a selectable symbol."""
    from live.config import QUARANTINED, product_universe

    (tmp_path / "نوری.parquet").touch()
    (tmp_path / "وزمین.parquet").touch()
    pu = product_universe(tmp_path)
    assert "نوری" in pu
    assert "وزمین" not in pu
    assert "وزمین" in QUARANTINED
