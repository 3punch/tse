"""A0 audit trail: isolated tests for schema, chain, recovery and locking.

Every test writes under ``tmp_path`` via ``TSE_AUDIT_PATH``. The global safety
guard in ``conftest.py`` refuses the real ``reports/`` directory, so a mistake
here cannot touch the production audit log, settings or paper book.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest

from live import audit

ROOT = audit.DEFAULT_PATH.parents[1]


@pytest.fixture
def audit_file(tmp_path, monkeypatch):
    path = tmp_path / "audit" / "config_audit.jsonl"
    monkeypatch.setenv(audit.ENV_PATH, str(path))
    return path


def event(**overrides) -> dict:
    base = {
        "event_type": "config.updated",
        "actor": audit.local_actor(),
        "source": "api",
        "action": "save",
        "target": "quantile",
        "result": "success",
        "severity": "info",
        "metadata": {"changed_keys": ["quantile"]},
    }
    base.update(overrides)
    return base


def lines(path):
    return path.read_bytes().splitlines()


def rechain(records: list[dict]) -> list[dict]:
    """Recompute a valid chain over already-valid records (for tamper tests)."""
    out = []
    previous = audit.GENESIS_HASH
    for seq, record in enumerate(records, 1):
        item = dict(record)
        item["seq"] = seq
        item["prev_hash"] = previous
        item["entry_hash"] = audit.entry_hash(
            {k: v for k, v in item.items() if k != "entry_hash"})
        out.append(item)
        previous = item["entry_hash"]
    return out


def write_records(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(audit.canonical_bytes(r) + b"\n" for r in records))


# ---------------------------------------------------------------------------
# Empty chain, writes, schema
# ---------------------------------------------------------------------------
def test_empty_chain_initialization(audit_file):
    result = audit.verify(audit_file)
    assert result.valid is True
    assert result.record_count == 0
    assert result.last_seq == 0
    assert result.last_hash == audit.GENESIS_HASH
    assert result.errors == ()
    assert not audit_file.exists()


def test_single_event_write(audit_file):
    record = audit.append_event(event(), audit_file)
    assert record["seq"] == 1
    assert record["prev_hash"] == audit.GENESIS_HASH
    assert record["schema_version"] == audit.SCHEMA_VERSION
    assert json.loads(lines(audit_file)[0]) == record
    assert audit.verify(audit_file).valid is True


def test_multiple_event_writes(audit_file):
    records = [audit.append_event(event(target=f"k{i}"), audit_file)
               for i in range(4)]
    assert [r["seq"] for r in records] == [1, 2, 3, 4]
    assert records[1]["prev_hash"] == records[0]["entry_hash"]
    assert audit.verify(audit_file).record_count == 4


def test_uuid_uniqueness(audit_file):
    records = [audit.append_event(event(), audit_file) for _ in range(60)]
    assert len({r["event_id"] for r in records}) == 60
    assert all(len(r["event_id"]) == 32 for r in records)


def test_utc_timestamps(audit_file):
    record = audit.append_event(event(), audit_file)
    stamp = record["timestamp_utc"]
    assert stamp.endswith("Z")
    parsed = datetime.fromisoformat(stamp)
    assert parsed.utcoffset().total_seconds() == 0
    assert parsed.tzinfo is UTC or str(parsed.tzinfo) == "UTC"


def test_schema_validation(audit_file):
    record = audit.append_event(event(), audit_file)
    assert all(k in record for k in audit.REQUIRED_FIELDS)
    assert set(record) - set(audit.REQUIRED_FIELDS) <= set(audit.OPTIONAL_FIELDS)
    assert audit.verify(audit_file).valid is True


@pytest.mark.parametrize("bad", [
    {"event_type": "not_a_type"},
    {"result": "maybe"},
    {"severity": "debug"},
    {"source": "web"},
    {"metadata": []},
    {"actor": "human"},
    {"action": ""},
    {"target": ""},
    {"seq": 1},
    {"event_id": "a" * 32},
    {"timestamp_utc": "2026-01-01T00:00:00Z"},
    {"reason": "x" * 400},
    {"metadata": {"api_token": "abc"}},
    {"metadata": {"nested": {"password": "abc"}}},
    {"metadata": {"bad_float": float("nan")}},
])
def test_invalid_event_rejection(audit_file, bad):
    with pytest.raises(audit.AuditValidationError):
        audit.append_event(event(**bad), audit_file)
    assert not audit_file.exists()


def test_missing_required_field_rejection(audit_file):
    payload = event()
    del payload["severity"]
    with pytest.raises(audit.AuditValidationError, match="severity"):
        audit.append_event(payload, audit_file)
    assert not audit_file.exists()


def test_metadata_json_compatibility(audit_file):
    metadata = {"changed_keys": ["quantile", "سهم"], "n": 3, "ok": True,
                "nested": {"values": [1, 2.5, None]}}
    record = audit.append_event(event(metadata=metadata), audit_file)
    assert record["metadata"] == metadata
    assert json.loads(lines(audit_file)[0])["metadata"] == metadata


# ---------------------------------------------------------------------------
# Canonical serialisation and hashing
# ---------------------------------------------------------------------------
def test_deterministic_serialization():
    first = {"b": 1, "a": "管理的", "c": [1, 2]}
    second = {"c": [1, 2], "a": "管理的", "b": 1}
    assert audit.canonical_bytes(first) == audit.canonical_bytes(second)
    assert b", " not in audit.canonical_bytes(first)
    assert "管理的".encode() in audit.canonical_bytes(first)


def test_hash_correctness(audit_file):
    record = audit.append_event(event(), audit_file)
    without = {k: v for k, v in record.items() if k != "entry_hash"}
    assert record["entry_hash"] == hashlib.sha256(
        audit.canonical_bytes(without)).hexdigest()
    assert audit.entry_hash(without) == record["entry_hash"]


def test_sequence_continuity(audit_file):
    for i in range(5):
        record = audit.append_event(event(), audit_file)
        assert record["seq"] == i + 1
    result = audit.verify(audit_file)
    assert result.last_seq == 5
    assert result.errors == ()


def test_chain_verification_success_is_read_only(audit_file):
    audit.append_event(event(), audit_file)
    audit.append_event(event(), audit_file)
    before = audit_file.read_bytes()
    result = audit.verify(audit_file)
    assert result.valid is True
    assert result.record_count == 2
    assert result.partial_tail is False
    assert audit_file.read_bytes() == before


# ---------------------------------------------------------------------------
# Tamper evidence
# ---------------------------------------------------------------------------
def test_modified_event_detection(audit_file):
    for _ in range(2):
        audit.append_event(event(), audit_file)
    raw = lines(audit_file)
    first = json.loads(raw[0])
    first["action"] = "tampered"
    write_records(audit_file, [first, json.loads(raw[1])])
    before = audit_file.read_bytes()
    result = audit.verify(audit_file)
    assert result.valid is False
    assert result.errors[0]["line"] == 1
    assert "entry_hash" in result.errors[0]["reason"]
    with pytest.raises(audit.AuditIntegrityError):
        audit.append_event(event(), audit_file)
    assert audit_file.read_bytes() == before


def test_modified_hash_detection(audit_file):
    audit.append_event(event(), audit_file)
    damaged = json.loads(lines(audit_file)[0])
    damaged["entry_hash"] = "0" * 64
    write_records(audit_file, [damaged])
    before = audit_file.read_bytes()
    result = audit.verify(audit_file)
    assert result.valid is False
    assert "entry_hash" in result.errors[0]["reason"]
    with pytest.raises(audit.AuditIntegrityError):
        audit.append_event(event(), audit_file)
    assert audit_file.read_bytes() == before


def test_append_refuses_tampered_chain_without_writing(audit_file):
    for _ in range(2):
        audit.append_event(event(), audit_file)
    raw = lines(audit_file)
    first = json.loads(raw[0])
    first["entry_hash"] = "f" * 64
    write_records(audit_file, [first, json.loads(raw[1])])
    before = audit_file.read_bytes()
    with pytest.raises(audit.AuditIntegrityError):
        audit.append_event(event(), audit_file)
    assert audit_file.read_bytes() == before


def test_deleted_record_detection(audit_file):
    for _ in range(3):
        audit.append_event(event(), audit_file)
    raw = lines(audit_file)
    write_records(audit_file, [json.loads(raw[0]), json.loads(raw[2])])
    result = audit.verify(audit_file)
    assert result.valid is False
    assert any("seq" in e["reason"] or "prev_hash" in e["reason"]
               for e in result.errors)


def test_reordered_record_detection(audit_file):
    for i in range(2):
        audit.append_event(event(target=f"k{i}"), audit_file)
    raw = [json.loads(line) for line in lines(audit_file)]
    write_records(audit_file, list(reversed(raw)))
    assert audit.verify(audit_file).valid is False


def test_duplicate_event_id_detection(audit_file):
    for _ in range(2):
        audit.append_event(event(), audit_file)
    records = [json.loads(line) for line in lines(audit_file)]
    records[1]["event_id"] = records[0]["event_id"]
    write_records(audit_file, rechain(records))
    result = audit.verify(audit_file)
    assert result.valid is False
    assert any("duplicate event_id" == e["reason"] for e in result.errors)


# ---------------------------------------------------------------------------
# Recovery
# ---------------------------------------------------------------------------
def test_partial_final_record_recovery(audit_file, tmp_path):
    first = audit.append_event(event(), audit_file)
    partial = b'{"event_id":"deadbeef"'
    audit_file.write_bytes(audit.canonical_bytes(first) + b"\n" + partial)
    assert audit.verify(audit_file).partial_tail is True

    record = audit.append_event(event(), audit_file)
    assert record["seq"] == 2
    assert record["prev_hash"] == first["entry_hash"]
    quarantine = list(audit_file.parent.glob("*.partial-*.jsonl"))
    assert len(quarantine) == 1
    assert quarantine[0].read_bytes() == partial
    assert len(lines(audit_file)) == 2
    assert audit.verify(audit_file).valid is True


def test_corrupt_middle_record_rejection(audit_file):
    for _ in range(3):
        audit.append_event(event(), audit_file)
    raw = lines(audit_file)
    bad = json.loads(raw[1])
    bad["action"] = "corrupt"
    audit_file.write_bytes(raw[0] + b"\n" + audit.canonical_bytes(bad)
                           + b"\n" + raw[2])
    before = audit_file.read_bytes()
    assert audit.verify(audit_file).valid is False
    with pytest.raises(audit.AuditIntegrityError):
        audit.append_event(event(), audit_file)
    assert audit_file.read_bytes() == before
    assert list(audit_file.parent.glob("*.partial-*.jsonl")) == []


def test_recovery_idempotence(audit_file):
    first = audit.append_event(event(), audit_file)
    audit_file.write_bytes(audit.canonical_bytes(first) + b"\n" + b'{"cut')
    audit.append_event(event(), audit_file)
    audit.append_event(event(), audit_file)
    assert len(list(audit_file.parent.glob("*.partial-*.jsonl"))) == 1
    assert audit.verify(audit_file).record_count == 3
    assert audit.verify(audit_file).valid is True


# ---------------------------------------------------------------------------
# Concurrency, paths, import safety
# ---------------------------------------------------------------------------
def test_concurrent_thread_appends(audit_file):
    def one(i):
        return audit.append_event(event(action="probe", target=f"k{i}"), audit_file)

    with ThreadPoolExecutor(max_workers=8) as pool:
        records = list(pool.map(one, range(80)))
    assert len({r["event_id"] for r in records}) == 80
    assert sorted(r["seq"] for r in records) == list(range(1, 81))
    result = audit.verify(audit_file)
    assert result.valid is True and result.record_count == 80


def test_path_override(audit_file, tmp_path, monkeypatch):
    assert audit.audit_path() == audit_file
    other = tmp_path / "other" / "events.jsonl"
    audit.append_event(event(), other)
    assert other.exists()
    assert not audit_file.exists()


def test_no_file_creation_at_import(audit_file):
    code = ("import live.audit as a; "
            "assert not a.audit_path().exists(); print(a.audit_path())")
    env = os.environ.copy()
    env["TSE_AUDIT_PATH"] = str(audit_file)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    run = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                         capture_output=True, text=True, check=True)
    assert run.stdout.strip() == str(audit_file)
    assert not audit_file.exists()
    assert not audit_file.with_name(audit_file.name + ".lock").exists()


def test_cross_process_appends(audit_file):
    code = (
        "from live.audit import append_event\n"
        "for i in range(5):\n"
        "    append_event({'event_type': 'config.updated', "
        "'actor': {'kind': 'unauthenticated'}, 'source': 'api', "
        "'action': 'probe', 'target': 'p' + str(i), 'result': 'success', "
        "'severity': 'info', 'metadata': {}})\n"
    )
    env = os.environ.copy()
    env["TSE_AUDIT_PATH"] = str(audit_file)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    for _ in range(2):
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                       capture_output=True, text=True, check=True)
    result = audit.verify(audit_file)
    assert result.valid is True
    assert result.record_count == 10
    assert result.last_seq == 10


def test_no_modification_of_unrelated_files(audit_file, tmp_path):
    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_text("unchanged", encoding="utf-8")
    audit.append_event(event(), audit_file)
    assert sentinel.read_text(encoding="utf-8") == "unchanged"
    created = {p.name for p in tmp_path.iterdir()}
    assert created == {"audit", "sentinel.txt"}


# ---------------------------------------------------------------------------
# Phase 2D-3K — interoperable lock directory (F-2)
#
# The Windows host and the Linux container share this bind mount; msvcrt and
# flock do not coordinate. An atomic directory is the common primitive.
# True host/container cross-platform behaviour cannot be exercised in one
# pytest process, so these tests cover the portable primitive, release paths
# and stale-lock refusal.
# ---------------------------------------------------------------------------
def test_lock_directory_released_after_success(audit_file):
    audit.append_event(event(), audit_file)
    assert not audit._lock_dir_for(audit_file).exists()


def test_lock_directory_released_after_exception(audit_file, monkeypatch):
    def boom(_fd):
        raise OSError("injected")

    monkeypatch.setattr(audit.os, "fsync", boom)
    with pytest.raises(OSError):
        audit.append_event(event(), audit_file)
    assert not audit._lock_dir_for(audit_file).exists()


def test_repeated_lock_acquisition(audit_file):
    for _ in range(5):
        with audit._file_lock(audit_file, timeout=0.2):
            assert audit._lock_dir_for(audit_file).is_dir()
        assert not audit._lock_dir_for(audit_file).exists()
    audit.append_event(event(), audit_file)
    assert audit.verify(audit_file).valid is True


def test_stale_lock_is_never_stolen_or_removed(audit_file):
    lock_dir = audit._lock_dir_for(audit_file)
    lock_dir.mkdir(parents=True)
    token = lock_dir / "foreign-token"
    token.write_text("foreign", encoding="utf-8")
    with pytest.raises(audit.AuditError, match="busy"), \
            audit._file_lock(audit_file, timeout=0.05):
        pass
    assert token.read_text(encoding="utf-8") == "foreign"
    assert lock_dir.is_dir()


@pytest.mark.parametrize("field", ["event_type", "result", "severity", "source"])
@pytest.mark.parametrize("bad", [[], {}, 7, None])
def test_malformed_enum_field_reported_not_raised(audit_file, field, bad):
    record = audit.append_event(event(), audit_file)
    record[field] = bad
    write_records(audit_file, [record])
    result = audit.verify(audit_file)
    assert result.valid is False
    assert any(field in e["reason"] for e in result.errors)
