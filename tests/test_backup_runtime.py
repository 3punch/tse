"""Runtime backup: SQLite online-backup, manifest, secret handling."""

from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

import pytest

from scripts.backup_runtime import build_backup, main


def _sqlite(path: Path, rows: int = 2) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t (x INTEGER)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    con.commit()
    con.close()
    return path


def _config_dir(tmp_path: Path) -> Path:
    cfg = tmp_path / "runtime_config"
    cfg.mkdir(parents=True)
    (cfg / "user_settings.json").write_text('{"goal": "calm"}', encoding="utf-8")
    (cfg / "session_secret").write_text("s3cret-value", encoding="utf-8")
    return cfg


def test_backup_roundtrip_with_secrets(tmp_path):
    dbp = _sqlite(tmp_path / "runtime_db" / "paper.db")
    cfg = _config_dir(tmp_path)
    dest = build_backup(tmp_path / "backups", db_path=dbp,
                        users_db_path=tmp_path / "runtime_config" / "users.db",
                        config_dir=cfg)
    assert dest.exists()
    with zipfile.ZipFile(dest) as zf:
        names = zf.namelist()
        manifest = json.loads(zf.read("manifest.json"))
        assert "runtime_db/paper.db" in names
        assert "runtime_config/user_settings.json" in names
        assert "runtime_config/session_secret" in names
        assert manifest["secrets_included"] is True
        assert manifest["db_checks"]["paper"] == "ok"
        assert manifest["db_checks"]["users"] == "missing"
        # The backed-up database is readable and holds the original rows.
        restored = tmp_path / "restored.db"
        restored.write_bytes(zf.read("runtime_db/paper.db"))
    con = sqlite3.connect(restored)
    try:
        assert con.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 2
    finally:
        con.close()


def test_backup_without_secrets_excludes_session_secret(tmp_path):
    dbp = _sqlite(tmp_path / "paper.db")
    cfg = _config_dir(tmp_path)
    dest = build_backup(tmp_path / "backups", db_path=dbp,
                        users_db_path=tmp_path / "users.db",
                        config_dir=cfg, include_secrets=False)
    with zipfile.ZipFile(dest) as zf:
        assert "runtime_config/session_secret" not in zf.namelist()
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["secrets_included"] is False


def test_explicit_missing_db_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        build_backup(tmp_path / "backups",
                     db_path=tmp_path / "nope.db",
                     users_db_path=tmp_path / "users.db",
                     config_dir=_config_dir(tmp_path), explicit_db=True)
    rc = main(["--db", str(tmp_path / "nope.db"),
               "--out", str(tmp_path / "backups"),
               "--config-dir", str(tmp_path / "runtime_config")])
    assert rc == 2


def test_main_writes_archive(tmp_path):
    dbp = _sqlite(tmp_path / "paper.db")
    rc = main(["--db", str(dbp), "--out", str(tmp_path / "out"),
               "--config-dir", str(_config_dir(tmp_path)),
               "--users-db", str(tmp_path / "users.db")])
    assert rc == 0
    assert list((tmp_path / "out").glob("tse-backup-*.zip"))
