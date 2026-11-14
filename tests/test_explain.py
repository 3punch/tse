"""Tests for the plain-language / adviser layer (live/explain.py).

The point of these tests is regression protection: a new knob, a new strategy
or a new number must not appear in the UI without an explanation or a source.

Run: pytest tests/test_explain.py -q
"""

from __future__ import annotations

import json

import pytest

from live import explain, strategies


def test_every_tunable_has_a_full_plain_language_block():
    assert explain.missing_param_explanations() == []
    for key in strategies.TUNABLES:
        block = explain.PARAM_EXPLAIN[key]
        for field in ("title", "plain", "low", "high", "measured",
                      "risk", "example"):
            assert block.get(field), (key, field)
        # "lower" and "higher" must actually say different things
        assert block["low"] != block["high"], key


def test_glossary_is_complete_and_grouped():
    c = explain.catalogue()
    assert c["term_count"] == len(explain.GLOSSARY) >= 20
    assert c["missing_param_explanations"] == []
    assert c["groups"]
    for g in explain.GLOSSARY:
        for field in ("term", "group", "plain", "example", "why"):
            assert g.get(field), (g.get("term"), field)
        assert g["group"] in c["groups"]
    # no half-translated leftovers
    assert not any("\u4e00" <= ch <= "\u9fff"
                   for g in explain.GLOSSARY for ch in g["plain"])


def test_every_strategy_has_a_plain_language_summary():
    plain = explain.STRATEGY_PLAIN
    ids = {s["id"] for s in strategies.catalogue()["strategies"]}
    assert set(plain) == ids
    enriched = explain.enriched_strategies()
    assert len(enriched) == len(ids)
    assert all(s["plain"] for s in enriched)


def test_enriched_tunables_keep_the_original_spec():
    raw = strategies.TUNABLES
    enriched = explain.enriched_tunables()
    assert set(raw) == set(enriched)
    for k, t in raw.items():
        assert enriched[k]["type"] == t["type"]
        assert enriched[k]["label"] == t["label"]
        assert enriched[k]["explain"]


def test_advisor_numbers_are_all_sourced_and_real():
    a = explain.advisor()
    assert a["ok"] and a["headline"]
    assert len(a["sections"]) >= 4
    assert all(s.get("title") and s.get("source") for s in a["sections"])
    assert len(a["checklist"]) >= 4
    for n in a["numbers"]:
        assert n["source"], n["label"]
        assert n["value"] is not None, n["label"]
        assert isinstance(n["value"], (int, float)), n["label"]
    json.dumps(a, ensure_ascii=False, allow_nan=False)


def test_advisor_reads_the_allocator_number_from_the_report():
    parsed = explain._final_number_allocator_cagr()
    assert parsed == pytest.approx(4.5, abs=1e-9)
    a = explain.advisor()
    row = next(n for n in a["numbers"] if "تخصیص" in n["label"])
    assert row["value"] == parsed
    assert "FINAL_NUMBER.md" in row["source"]


def test_advisor_only_flags_the_measured_best_as_profitable():
    a = explain.advisor()
    assert a["profitable_strategies"] == ["gold_hold"]
    assert a["warnings"] and a["disclaimer"] and a["sources"]
    assert "مشاور" in a["disclaimer"] and "توصیه" in a["disclaimer"]


def test_advisor_survives_missing_verdict_file(tmp_path, monkeypatch):
    monkeypatch.setattr(explain, "VERDICT_PATH", tmp_path / "missing.json")
    a = explain.advisor()
    assert a["ok"]
    assert not any("رژیم" in n["label"] for n in a["numbers"])
