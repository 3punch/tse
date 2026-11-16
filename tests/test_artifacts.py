"""Hermetic tests for the user-artifact store and audit log."""

from __future__ import annotations

import pytest

from live import artifacts


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("TSE_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setenv("TSE_AUDIT_LOG", str(tmp_path / "audit" / "audit.jsonl"))
    return tmp_path


def test_crud_roundtrip_forces_research_labels(store):
    meta = artifacts.put_artifact("my-rule_1", "dsl", " My rule ", "{}", "json")
    assert meta["id"] == "my-rule_1"
    assert meta["name"] == "My rule"
    assert meta["status"] == "research"
    assert meta["verdict"] == "UNVALIDATED"
    assert "content" not in meta

    got = artifacts.get_artifact("my-rule_1")
    assert got["content"] == "{}"
    assert got["rule_hash"].startswith("user-dsl-")
    assert [a["id"] for a in artifacts.list_artifacts()] == ["my-rule_1"]
    assert len(artifacts.list_artifacts("python")) == 0

    # updating keeps created_at, bumps updated_at and can carry a canonical hash
    updated = artifacts.put_artifact("my-rule_1", "dsl", "New", "[]", "json",
                                     rule_hash="user-dsl-abc")
    assert updated["created_at"] == meta["created_at"]
    assert updated["rule_hash"] == "user-dsl-abc"
    assert artifacts.delete_artifact("my-rule_1")
    assert artifacts.get_artifact("my-rule_1") is None
    assert not artifacts.delete_artifact("my-rule_1")


def test_slug_and_kind_validation(store):
    for bad in ("../escape", "a b", "", "x" * 65, "a/b", "ünïcode"):
        with pytest.raises(ValueError):
            artifacts.put_artifact(bad, "dsl", "x", "{}", "json")
    with pytest.raises(ValueError):
        artifacts.put_artifact("ok", "verdict", "x", "{}", "json")
    with pytest.raises(ValueError):
        artifacts.put_artifact("ok", "dsl", "x", "{}", "exe")
    with pytest.raises(ValueError):
        artifacts.put_artifact("ok", "dsl", "", "{}", "json")


def test_content_size_cap(store, monkeypatch):
    monkeypatch.setattr(artifacts, "MAX_SCRIPT_BYTES", 32)
    with pytest.raises(ValueError, match="exceeds"):
        artifacts.put_artifact("big", "python", "big", "x" * 40, "py")


def test_audit_is_append_only_and_cannot_be_forged(store):
    first = artifacts.append_audit({
        "artifact_id": "r1", "ok": True, "kind": "dsl",
        "status": "live", "verdict": "BEST MEASURED",
        "evidence": {"profit": 999}, "source": "fake",
        "metrics_summary": {"trades": 3},
    })
    assert first["status"] == "research"
    assert first["verdict"] == "UNVALIDATED"
    assert "evidence" not in first and "source" not in first
    assert first["ok"] is True

    artifacts.append_audit({"artifact_id": "r2", "ok": False,
                            "error": {"type": "ValueError", "message": "bad"}})
    rows = artifacts.read_audit(10)
    assert [r["artifact_id"] for r in rows] == ["r2", "r1"]  # newest first
    assert len(artifacts.read_audit(1)) == 1

    raw = (store / "audit" / "audit.jsonl").read_text(encoding="utf-8")
    assert len(raw.strip().splitlines()) == 2
    assert "BEST MEASURED" not in raw


def test_audit_descriptor_forces_the_honest_shape(store):
    d = artifacts.audit_descriptor(
        {"id": "x", "kind": "dsl", "name": "n", "status": "live"}, "user-dsl-1")
    assert d == {
        "artifact_id": "x", "kind": "dsl", "name": "n",
        "rule_hash": "user-dsl-1", "status": "research",
        "verdict": "UNVALIDATED", "source": "user-artifact",
    }


def test_corrupt_artifact_file_is_skipped(store):
    root = store / "artifacts"
    root.mkdir(parents=True)
    (root / "broken.json").write_text("{not json", encoding="utf-8")
    artifacts.put_artifact("good", "dsl", "ok", "{}", "json")
    assert [a["id"] for a in artifacts.list_artifacts()] == ["good"]
    assert artifacts.get_artifact("broken") is None
