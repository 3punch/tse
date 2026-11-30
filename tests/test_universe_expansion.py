"""Tests for the frozen research universe vs expanded live watch universe."""

from __future__ import annotations

from live.config import INS_CODES, NEW_SYMBOLS, RESEARCH_UNIVERSE, UNIVERSE
from scripts import phase1_features as p1


def test_research_universe_is_still_frozen_at_twenty():
    assert len(RESEARCH_UNIVERSE) == 20
    assert len(set(RESEARCH_UNIVERSE)) == 20
    assert UNIVERSE[:20] == RESEARCH_UNIVERSE


def test_new_symbols_are_watch_only_and_resolvable():
    assert len(NEW_SYMBOLS) == 14
    assert len(set(NEW_SYMBOLS)) == 14
    assert not set(NEW_SYMBOLS) & set(RESEARCH_UNIVERSE)
    for s in NEW_SYMBOLS:
        assert INS_CODES[s].isdigit(), s
        assert p1.SECTOR[s], s


def test_universe_has_no_duplicates_and_full_ins_codes():
    assert len(UNIVERSE) == 34
    assert len(set(UNIVERSE)) == 34
    assert all(s in INS_CODES for s in UNIVERSE)



def test_live_rule_hash_marks_expansion_as_unvalidated():
    from live import scorer
    assert scorer.rule_hash("h3") == "h3_triple_barrier_v1"
    assert scorer.live_rule_hash("h3") == \
        "h3_triple_barrier_v1__expanded34_UNVALIDATED"



def test_config_api_exposes_frozen_and_live_universes():
    from fastapi.testclient import TestClient

    from live.api import app
    with TestClient(app) as c:
        d = c.get("/api/config").json()
    assert d["universes"]["research"] == RESEARCH_UNIVERSE
    assert d["universes"]["new"] == NEW_SYMBOLS
    assert d["universes"]["live"] == UNIVERSE
