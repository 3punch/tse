"""Behavioural tests for the global pytest safety guard (tests/conftest.py).

Every denial test performs the real operation and asserts the real exception;
every permission test performs the real operation and asserts that it succeeds.
The guard itself is never mocked.

No protected file is modified by these tests. Each destructive probe first
asserts that the path is classified as protected -- a pure decision that
performs no I/O -- so a broken guard fails the test *before* the write can
happen. The size/mtime assertions afterwards prove the filesystem was untouched.
"""

from __future__ import annotations

import io
import json
import os
import socket
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Denials -- database
# ---------------------------------------------------------------------------
def test_production_db_open_is_rejected(safety_guard):
    target = ROOT / "live" / "paper.db"
    assert safety_guard.db_denial(target) is not None
    with pytest.raises(safety_guard.violation, match="protected production database"):
        sqlite3.connect(target)


def test_db_connect_default_is_rejected(safety_guard):
    """db.connect() with no argument resolves to the import-time default."""
    from live import db

    assert safety_guard.db_denial(db.DB_PATH) is not None
    with pytest.raises(safety_guard.violation, match="protected production database"):
        db.connect()


def test_db_init_default_is_rejected(safety_guard):
    """db.init() must not be able to bypass the guard either."""
    from live import db

    with pytest.raises(safety_guard.violation, match="protected production database"):
        db.init()


def test_runtime_db_open_is_rejected(safety_guard):
    target = ROOT / "runtime_db" / "paper.db"
    assert safety_guard.db_denial(target) is not None
    with pytest.raises(safety_guard.violation, match="protected production database"):
        sqlite3.connect(target)


def test_readonly_uri_is_approved_only_for_the_known_books(safety_guard):
    """A read-only URI is not a general licence: it is approved per file.

    Two files are approved, and only these two:

    * `live/paper.db` -- the host book the realdata tests grew up on;
    * `runtime_db/paper.db` -- the same book after `docs/DOCKER.md` copies it
      for deployment, which is where `TSE_DB_PATH` points in the container.

    Everything else stays refused, and *any* writable URI is refused.
    """
    for approved_path in (ROOT / "live" / "paper.db",
                          ROOT / "runtime_db" / "paper.db"):
        approved = approved_path.as_uri() + "?mode=ro"
        assert safety_guard.db_denial(approved, uri=True) is None, approved_path

    # Read-only is granted per *file*, not per directory: an unlisted .db is
    # not protected in the first place, and a listed one stays protected when
    # the mode is anything but "ro" (checked below).
    unlisted = (ROOT / "models" / "scratch.db").as_uri() + "?mode=ro"
    assert safety_guard.db_denial(unlisted, uri=True) is None

    # Read-only is the licence; writable is not, on either approved file.
    for approved_path in (ROOT / "live" / "paper.db",
                          ROOT / "runtime_db" / "paper.db"):
        writable = approved_path.as_uri() + "?mode=rwc"
        assert safety_guard.db_denial(writable, uri=True) is not None


# ---------------------------------------------------------------------------
# Denials -- filesystem
# ---------------------------------------------------------------------------
def test_production_config_write_is_rejected(safety_guard):
    target = ROOT / "configs" / "user_settings.json"
    assert safety_guard.write_denial(target) is not None
    before = target.stat()
    with pytest.raises(safety_guard.violation, match="protected production location"):
        target.write_text("{}", encoding="utf-8")
    after = target.stat()
    assert (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)


def test_production_settings_save_is_rejected(safety_guard):
    from live import strategies

    assert safety_guard.write_denial(strategies.SETTINGS_PATH) is not None
    before = strategies.SETTINGS_PATH.read_bytes()
    with pytest.raises(safety_guard.violation, match="protected production location"):
        strategies.save_settings({"quantile": 0.91})
    assert strategies.SETTINGS_PATH.read_bytes() == before


def test_protected_cache_write_is_rejected(safety_guard):
    from live import features

    target = features.DAILY_CACHE
    assert safety_guard.write_denial(target) is not None
    before = target.stat()
    with pytest.raises(safety_guard.violation, match="protected production location"):
        target.write_text("x", encoding="utf-8")
    assert target.stat().st_size == before.st_size


def test_protected_report_write_is_rejected(safety_guard):
    from live import trials
    from live.config import AUDIT_LOG

    for target in (trials.TRIAL_LOG, AUDIT_LOG):
        assert safety_guard.write_denial(target) is not None, target
        before = target.stat()
        with pytest.raises(safety_guard.violation, match="protected production location"):
            target.write_text("{}\n", encoding="utf-8")
        assert target.stat().st_size == before.st_size, target


def test_atomic_replace_into_protected_path_is_rejected(tmp_path, safety_guard):
    """os.replace is how the cache and artifacts land in place."""
    staged = tmp_path / "staged.parquet"
    staged.write_bytes(b"x")
    target = ROOT / "data" / "processed" / "daily_from_bars_cache.parquet"
    assert safety_guard.write_denial(target) is not None
    with pytest.raises(safety_guard.violation, match="protected production location"):
        os.replace(staged, target)
    assert staged.exists()


def test_path_traversal_cannot_bypass(safety_guard):
    sneaky = ROOT / "data" / ".." / "configs" / "user_settings.json"
    assert safety_guard.write_denial(sneaky) is not None

    nested = ROOT / "configs" / "user_artifacts" / ".." / ".." / "reports" / "x.jsonl"
    assert safety_guard.write_denial(nested) is not None


def test_symlink_to_protected_path_is_rejected(tmp_path, safety_guard):
    link = tmp_path / "sneaky.json"
    try:
        link.symlink_to(ROOT / "configs" / "user_settings.json")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not permitted for this user on this platform")
    assert safety_guard.write_denial(link) is not None
    with pytest.raises(safety_guard.violation, match="protected production location"):
        link.write_text("{}", encoding="utf-8")


# ---------------------------------------------------------------------------
# Denials -- runtime boundaries
# ---------------------------------------------------------------------------
def test_engine_loop_is_rejected(safety_guard):
    from live import engine

    with pytest.raises(safety_guard.violation, match=r"engine\.loop"):
        engine.loop(None)


def test_tsetmc_snapshot_is_rejected(safety_guard):
    from live.sources import tsetmc

    with pytest.raises(safety_guard.violation, match=r"tsetmc\.snapshot"):
        tsetmc.snapshot(["فولاد"])


# ---------------------------------------------------------------------------
# Denials -- network
# ---------------------------------------------------------------------------
def test_external_network_is_rejected(safety_guard):
    """192.0.2.0/24 is TEST-NET-1 (RFC 5737): reserved and never routed."""
    assert safety_guard.net_denial("192.0.2.1") is not None
    with pytest.raises(safety_guard.violation, match="external network access"):
        socket.create_connection(("192.0.2.1", 80), timeout=0.5)


def test_external_dns_is_rejected(safety_guard):
    """`.invalid` is reserved (RFC 2606) and can never resolve."""
    assert safety_guard.net_denial("example.invalid") is not None
    with pytest.raises(safety_guard.violation, match="external network access"):
        socket.getaddrinfo("example.invalid", 80)


def test_raw_socket_connect_is_rejected(safety_guard):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(safety_guard.violation, match="external network access"):
            sock.connect(("192.0.2.1", 80))
    finally:
        sock.close()


# ---------------------------------------------------------------------------
# Permissions -- network
# ---------------------------------------------------------------------------
def test_loopback_is_permitted(safety_guard):
    assert safety_guard.net_denial("127.0.0.1") is None
    assert safety_guard.net_denial("::1") is None
    assert safety_guard.net_denial("localhost") is None

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(2)
    try:
        with pytest.raises(OSError) as caught:
            sock.connect(("127.0.0.1", 1))     # nothing listens on port 1
        assert not isinstance(caught.value, safety_guard.violation)
    finally:
        sock.close()


# ---------------------------------------------------------------------------
# Permissions -- filesystem and database
# ---------------------------------------------------------------------------
def test_temp_database_is_permitted(tmp_path):
    from live import db

    path = tmp_path / "paper.db"
    db.init(path)
    with db.connect(path) as con:
        con.execute("INSERT INTO account (id, cash, start_cash) VALUES (1, 10, 10)")
    with db.connect(path) as con:
        assert con.execute("SELECT cash FROM account").fetchone()[0] == 10


def test_in_memory_database_is_permitted():
    con = sqlite3.connect(":memory:")
    try:
        con.execute("CREATE TABLE t (x INTEGER)")
        con.execute("INSERT INTO t VALUES (7)")
        assert con.execute("SELECT x FROM t").fetchone()[0] == 7
    finally:
        con.close()


def test_temp_config_write_is_permitted(tmp_path, monkeypatch):
    from live import strategies

    target = tmp_path / "user_settings.json"
    monkeypatch.setattr(strategies, "SETTINGS_PATH", target)
    saved, errors = strategies.save_settings({"quantile": 0.95})
    assert errors == []
    assert saved["quantile"] == 0.95
    assert json.loads(target.read_text(encoding="utf-8"))["quantile"] == 0.95


def test_temp_artifact_write_is_permitted(tmp_path, monkeypatch):
    from live import artifacts

    monkeypatch.setenv("TSE_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setenv("TSE_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    meta = artifacts.put_artifact("guard_probe", "python", "probe", "result = 1", "py")
    assert meta["id"] == "guard_probe"
    assert (tmp_path / "artifacts" / "guard_probe.json").exists()
    artifacts.append_audit({"artifact_id": "guard_probe", "ok": True})
    assert (tmp_path / "audit.jsonl").exists()


def test_read_of_write_protected_file_is_permitted(safety_guard):
    """Reading is not blocked: only writes are."""
    target = ROOT / "configs" / "frozen_rule.yaml"
    assert safety_guard.write_denial(target) is not None
    assert "model:" in target.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------
def test_guard_is_installed_for_the_session(safety_guard):
    assert safety_guard.installed is True
    assert sqlite3.connect is not safety_guard.originals["sqlite3.connect"]


def test_install_is_idempotent(safety_guard):
    before = sqlite3.connect
    safety_guard.install()
    safety_guard.install()
    assert safety_guard.installed is True
    assert sqlite3.connect is before              # not wrapped twice


def test_uninstall_restores_originals(safety_guard):
    originals = dict(safety_guard.originals)
    assert originals
    try:
        safety_guard.uninstall()
        assert safety_guard.installed is False
        assert sqlite3.connect is originals["sqlite3.connect"]
        assert socket.create_connection is originals["socket.create_connection"]
        assert socket.getaddrinfo is originals["socket.getaddrinfo"]
        assert os.replace is originals["os.replace"]
        assert open is originals["builtins.open"]
        assert io.open is originals["io.open"]
    finally:
        safety_guard.install()
    assert safety_guard.installed is True
