#!/usr/bin/env python3
"""Back up the workbench runtime state into a timestamped zip.

The product's entire user state lives outside the code tree:
``runtime_db/paper.db`` (market + paper book), ``runtime_config/users.db``
(accounts, in multi-user mode), user settings/profile and the session
secret. None of it is in git, so this script is the difference between a
lost disk and a lost product.

    python scripts/backup_runtime.py                 # -> backups/tse-backup-<stamp>.zip
    python scripts/backup_runtime.py --no-secrets    # exclude session_secret
    python scripts/backup_runtime.py --prune-days 30 # drop older archives in the out dir

SQLite files are copied with the online-backup API (safe under WAL and
while the web process holds the DB), never with a raw file copy. Every
archive embeds a ``manifest.json`` with per-file sizes, an integrity
check of each database and a list of anything that was missing, so a
restore (unzip over runtime_db/ + runtime_config/, then restart) can be
verified before the service comes back.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_FILES = ("user_settings.json", "product_profile.json")


def _quick_check(path: Path) -> str:
    try:
        con = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
        try:
            return str(con.execute("PRAGMA quick_check").fetchone()[0])
        finally:
            con.close()
    except Exception as exc:                                 # noqa: BLE001
        return f"error: {type(exc).__name__}"


def _sqlite_backup(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f"{src.as_uri()}?mode=ro", uri=True)
    try:
        target = sqlite3.connect(dst)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def build_backup(out: Path, *, db_path: Path, users_db_path: Path,
                 config_dir: Path, include_secrets: bool = True,
                 prune_days: int = 0, explicit_db: bool = False) -> Path:
    """Create one archive in ``out`` and return its path."""
    manifest: dict = {
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "secrets_included": include_secrets,
        "files": [],
        "missing": [],
        "db_checks": {},
    }
    with tempfile.TemporaryDirectory(prefix="tse-backup-") as tmp:
        stage = Path(tmp)

        def stage_sqlite(src: Path, arcname: str, label: str) -> None:
            if not src.exists():
                manifest["missing"].append(str(src))
                manifest["db_checks"][label] = "missing"
                return
            manifest["db_checks"][label] = _quick_check(src)
            _sqlite_backup(src, stage / arcname)

        def stage_file(src: Path, arcname: str) -> None:
            if not src.exists():
                manifest["missing"].append(str(src))
                return
            dst = stage / arcname
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

        if explicit_db and not db_path.exists():
            raise FileNotFoundError(f"--db not found: {db_path}")
        stage_sqlite(db_path, "runtime_db/paper.db", "paper")
        stage_sqlite(users_db_path, "runtime_config/users.db", "users")
        for name in CONFIG_FILES:
            stage_file(config_dir / name, f"runtime_config/{name}")
        if include_secrets:
            stage_file(config_dir / "session_secret",
                       "runtime_config/session_secret")

        for path in sorted(stage.rglob("*")):
            if path.is_file():
                manifest["files"].append(
                    {"path": path.relative_to(stage).as_posix(),
                     "size": path.stat().st_size})

        out.mkdir(parents=True, exist_ok=True)
        now = datetime.now()
        name = (f"tse-backup-{now.strftime('%Y%m%d-%H%M%S')}"
                f"-{now.microsecond // 1000:03d}.zip")
        dest = out / name
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(stage.rglob("*")):
                if path.is_file():
                    zf.write(path, path.relative_to(stage).as_posix())
            zf.writestr("manifest.json",
                        json.dumps(manifest, indent=2, ensure_ascii=False))

    if prune_days and prune_days > 0:
        cutoff = datetime.now(UTC).timestamp() - prune_days * 86400
        for old in out.glob("tse-backup-*.zip"):
            if old != dest and old.stat().st_mtime < cutoff:
                old.unlink()
    return dest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Back up TSE runtime state")
    ap.add_argument("--out", type=Path, default=ROOT / "backups",
                    help="output directory (default: %(default)s)")
    ap.add_argument("--db", type=Path,
                    default=Path(os.environ.get(
                        "TSE_DB_PATH", ROOT / "runtime_db" / "paper.db")),
                    help="paper/book SQLite file")
    ap.add_argument("--users-db", type=Path,
                    default=Path(os.environ.get(
                        "TSE_USERS_DB_PATH",
                        ROOT / "runtime_config" / "users.db")),
                    help="multi-user accounts SQLite file (optional)")
    ap.add_argument("--config-dir", type=Path,
                    default=ROOT / "runtime_config",
                    help="directory holding user settings/profile/secret")
    ap.add_argument("--no-secrets", action="store_true",
                    help="exclude session_secret from the archive")
    ap.add_argument("--prune-days", type=int, default=0,
                    help="delete tse-backup-*.zip older than N days in --out")
    args = ap.parse_args(argv)
    explicit_db = any(a == "--db" or a.startswith("--db=") for a in (argv or []))
    try:
        dest = build_backup(
            args.out, db_path=args.db, users_db_path=args.users_db,
            config_dir=args.config_dir,
            include_secrets=not args.no_secrets,
            prune_days=args.prune_days, explicit_db=explicit_db)
    except FileNotFoundError as exc:
        print(f"backup failed: {exc}", file=sys.stderr)
        return 2
    print(f"backup written: {dest} ({dest.stat().st_size:,} bytes)")
    print("restore: unzip over runtime_db/ and runtime_config/, then "
          "docker compose restart web")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
