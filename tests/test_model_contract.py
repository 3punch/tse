"""Model integrity contract: identity, schema, and observable fallback.

Every test that exercises verification builds its own artifact, feature list and
contract under `tmp_path`. The production model, the production databases and
`configs/frozen_rule.yaml` are never written; the one test that reads them is
explicitly named `test_repository_contract_matches_shipped_artifact` and is
read-only.
"""

from __future__ import annotations

import hashlib
import json

import pytest
import yaml

from live import db, scorer


@pytest.fixture(autouse=True)
def _reset_state():
    """Caches and runtime status are module state; isolate them per test."""
    scorer._verify_cache.update(key=None, value=None)
    scorer._contract_cache.update(key=None, value=None)
    scorer._runtime.update(status="unknown", reason="", at=None)
    yield
    scorer._verify_cache.update(key=None, value=None)
    scorer._contract_cache.update(key=None, value=None)


@pytest.fixture
def features():
    """The real ordered feature list, from the module that builds the matrix."""
    from live import features as F
    return list(F.FEATURES)


def _write_artifact(tmp_path, features, *, payload=b"fake-catboost-model",
                    contract_sha=None, contract_count=None,
                    contract_features=None):
    """Build a model + feature metadata + contract triple under tmp_path."""
    model = tmp_path / "h3.cbm"
    model.write_bytes(payload)
    sha = hashlib.sha256(payload).hexdigest()

    feat = tmp_path / "h3_features.json"
    feat.write_text(json.dumps(features), encoding="utf-8")

    contract = {
        "model": {
            "artifact_sha256": sha if contract_sha is None else contract_sha,
            "artifact_size_bytes": len(payload),
            "feature_schema": {
                "count": len(features) if contract_count is None else contract_count,
                "artifact_sha256": hashlib.sha256(feat.read_bytes()).hexdigest(),
                "features": list(features if contract_features is None
                                 else contract_features),
            },
        }
    }
    path = tmp_path / "frozen_rule.yaml"
    path.write_text(yaml.safe_dump(contract, allow_unicode=True), encoding="utf-8")
    return model, feat, path


def _verify(model, feat, contract):
    return scorer.verify_model(model_path=model, features_path=feat,
                               contract_path=contract, use_cache=False)


def _temp_db(tmp_path):
    """A minimal database in tmp_path. Never the production paper.db."""
    path = tmp_path / "paper.db"
    db.init(path)
    with db.session(path) as con:
        for code, sym in (("c1", "فولاد"), ("c2", "وبملت"), ("c3", "فارس")):
            con.execute("INSERT INTO instruments (ins_code,symbol,name)"
                        " VALUES (?,?,?)", (code, sym, sym))
            for i, d in enumerate((20260101, 20260102, 20260103,
                                   20260104, 20260105, 20260106), 1):
                con.execute(
                    "INSERT INTO bars_daily (ins_code,d_even,open,high,low,"
                    "close,volume,value,trade_count) VALUES (?,?,?,?,?,?,?,?,?)",
                    (code, d, 100 + i, 101 + i, 99 + i, 100 + i, 100, 10000, 1))
    return path


# ---------------------------------------------------------------------------
# 1. correct hash passes
# ---------------------------------------------------------------------------
def test_valid_artifact_verifies(tmp_path, features):
    model, feat, contract = _write_artifact(tmp_path, features)
    status = _verify(model, feat, contract)

    assert status["status"] == scorer.STATUS_VERIFIED
    assert status["actual_sha256"] == hashlib.sha256(
        model.read_bytes()).hexdigest()
    assert status["actual_features"] == len(features)
    assert all(c["ok"] is True for c in status["checks"] if c["ok"] is not None)
    # paths in the payload are repo-relative or bare names, never host paths
    assert status["artifact"] == "h3.cbm"
    assert ":" not in status["artifact"]


# ---------------------------------------------------------------------------
# 2. hash mismatch is detected
# ---------------------------------------------------------------------------
def test_hash_mismatch_is_detected(tmp_path, features):
    model, feat, contract = _write_artifact(
        tmp_path, features, contract_sha="0" * 64)
    status = _verify(model, feat, contract)

    assert status["status"] == scorer.STATUS_HASH_MISMATCH
    assert "does not match" in status["reason"]
    assert status["actual_sha256"] != status["expected_sha256"]
    assert [c["name"] for c in status["checks"]] == ["exists", "sha256"]
    assert status["checks"][-1]["ok"] is False


# ---------------------------------------------------------------------------
# 3. missing model file is handled, not raised
# ---------------------------------------------------------------------------
def test_missing_model_is_reported(tmp_path, features):
    model, feat, contract = _write_artifact(tmp_path, features)
    model.unlink()

    status = _verify(model, feat, contract)
    assert status["status"] == scorer.STATUS_MISSING
    assert status["checks"][0] == {"name": "exists", "ok": False,
                                   "detail": "artifact not found"}
    assert status["size_bytes"] is None


def test_missing_contract_never_passes(tmp_path, features):
    """No expected hash must not be read as "nothing to check"."""
    model, feat, contract = _write_artifact(tmp_path, features)
    contract.unlink()

    status = _verify(model, feat, contract)
    assert status["status"] == scorer.STATUS_CONTRACT_MISSING
    assert status["expected_sha256"] is None


# ---------------------------------------------------------------------------
# 4. corrupt model falls back safely
# ---------------------------------------------------------------------------
def test_corrupt_model_falls_back(tmp_path, features, monkeypatch):
    catboost = pytest.importorskip("catboost")
    from catboost import CatBoostClassifier

    # The contract is updated to the corrupt bytes, so identity passes and the
    # failure happens at load time — the case verification cannot catch.
    model, feat, contract = _write_artifact(
        tmp_path, features, payload=b"this is not a catboost model")
    assert _verify(model, feat, contract)["status"] == scorer.STATUS_VERIFIED

    with pytest.raises(catboost.CatBoostError):
        CatBoostClassifier().load_model(str(model))

    # The engine must degrade to momentum, not raise.
    monkeypatch.setattr(scorer, "MODEL_PATH", model)
    monkeypatch.setattr(scorer, "FEATURES_PATH", feat)
    monkeypatch.setattr(scorer, "CONTRACT_PATH", contract)

    def _boom(con, as_of=None):
        raise RuntimeError("CatBoostError: incomplete model data")

    monkeypatch.setattr(scorer, "score_h3", _boom)

    with db.connect(_temp_db(tmp_path)) as con:
        scores, name = scorer.score(con, prefer="h3")

    assert name == "momentum"
    assert list(scores.columns) == ["symbol", "score", "detail"]
    runtime = scorer.model_status()["runtime"]
    assert runtime["status"] == scorer.STATUS_LOAD_EXCEPTION
    assert "CatBoostError" in runtime["reason"]


# ---------------------------------------------------------------------------
# 5 + 6. feature count and feature ordering
# ---------------------------------------------------------------------------
def test_feature_count_mismatch_is_detected(tmp_path, features):
    model, feat, contract = _write_artifact(
        tmp_path, features, contract_count=len(features) - 1)
    status = _verify(model, feat, contract)

    assert status["status"] == scorer.STATUS_SCHEMA_MISMATCH
    assert "feature count" in status["reason"]
    assert status["actual_features"] == len(features)
    assert status["expected_features"] == len(features) - 1


def test_feature_ordering_mismatch_is_detected(tmp_path, features):
    swapped = list(features)
    swapped[0], swapped[1] = swapped[1], swapped[0]

    model, feat, contract = _write_artifact(
        tmp_path, features, contract_features=swapped)
    status = _verify(model, feat, contract)

    # Same count, different meaning: this must still fail.
    assert status["actual_features"] == len(features)
    assert status["status"] == scorer.STATUS_SCHEMA_MISMATCH
    assert "order" in status["reason"]
    assert "index 0" in status["reason"]


def test_recorded_list_differs_from_live_features_module(tmp_path, features):
    """The artifact's list can agree with the contract yet disagree with code."""
    reordered = list(features)
    reordered.append(reordered.pop(0))

    model = tmp_path / "h3.cbm"
    model.write_bytes(b"fake")
    feat = tmp_path / "h3_features.json"
    feat.write_text(json.dumps(reordered), encoding="utf-8")
    contract = tmp_path / "frozen_rule.yaml"
    contract.write_text(yaml.safe_dump({"model": {
        "artifact_sha256": hashlib.sha256(b"fake").hexdigest(),
        "feature_schema": {"count": len(reordered),
                           "features": reordered}}}), encoding="utf-8")

    status = _verify(model, feat, contract)
    assert status["status"] == scorer.STATUS_SCHEMA_MISMATCH
    assert "live/features.FEATURES" in status["reason"]


# ---------------------------------------------------------------------------
# 7. momentum fallback is observable
# ---------------------------------------------------------------------------
def test_momentum_fallback_is_observable(tmp_path, monkeypatch):
    monkeypatch.setattr(scorer, "MODEL_PATH", tmp_path / "absent.cbm")

    with db.connect(_temp_db(tmp_path)) as con:
        scores, name = scorer.score(con, prefer="h3")

    assert name == "momentum"
    assert scorer.rule_hash(name) == "baseline_momentum_v1"
    assert not scores.empty

    status = scorer.model_status()
    assert status["status"] == scorer.STATUS_MISSING
    assert status["runtime"]["status"] == scorer.STATUS_MOMENTUM_ACTIVE
    assert "requested=h3" in status["runtime"]["reason"]
    assert "verification=missing" in status["runtime"]["reason"]


def test_hash_mismatch_is_observable_at_runtime(tmp_path, features, monkeypatch):
    model, feat, contract = _write_artifact(
        tmp_path, features, contract_sha="0" * 64)
    monkeypatch.setattr(scorer, "MODEL_PATH", model)
    monkeypatch.setattr(scorer, "FEATURES_PATH", feat)
    monkeypatch.setattr(scorer, "CONTRACT_PATH", contract)

    with db.connect(_temp_db(tmp_path)) as con:
        _, name = scorer.score(con, prefer="h3")

    assert name == "momentum"
    status = scorer.model_status()
    assert status["status"] == scorer.STATUS_HASH_MISMATCH
    assert status["runtime"]["status"] == scorer.STATUS_MOMENTUM_ACTIVE


# ---------------------------------------------------------------------------
# 8. scoring behaviour is unchanged when a valid model is used
# ---------------------------------------------------------------------------
def test_valid_model_dispatch_is_unchanged(tmp_path, features, monkeypatch):
    import pandas as pd

    model, feat, contract = _write_artifact(tmp_path, features)
    monkeypatch.setattr(scorer, "MODEL_PATH", model)
    monkeypatch.setattr(scorer, "FEATURES_PATH", feat)
    monkeypatch.setattr(scorer, "CONTRACT_PATH", contract)

    sentinel = pd.DataFrame({"symbol": ["فولاد"], "score": [1.0],
                             "proba": [0.9], "detail": ["p=0.900 rank=1.00"]})
    monkeypatch.setattr(scorer, "score_h3",
                        lambda con, as_of=None: sentinel)

    with db.connect(_temp_db(tmp_path)) as con:
        scores, name = scorer.score(con, prefer="h3")

    assert name == "h3"
    # Dispatch must pass the frame through untouched — no re-ranking, no copy.
    assert scores is sentinel
    assert scorer.rule_hash(name) == "h3_triple_barrier_v1"
    assert scorer.model_status()["runtime"]["status"] == scorer.STATUS_H3_USED


# ---------------------------------------------------------------------------
# The shipped artifact must satisfy the shipped contract (read-only)
# ---------------------------------------------------------------------------
def test_repository_contract_matches_shipped_artifact():
    status = scorer.verify_model(use_cache=False)

    assert status["status"] == scorer.STATUS_VERIFIED, status["reason"]
    assert status["artifact"] == "models/h3.cbm"
    assert status["size_bytes"] == 156936
    assert status["actual_features"] == 22
    assert status["actual_sha256"] == (
        "b49b61e56fbb47abed66a4bf8d8ff8110f17f302e6660583717395a4ee4146f7")
