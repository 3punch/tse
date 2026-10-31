"""Manifest writer/reader for every processed stage.

A manifest records: input hashes, config hash, git commit, row count,
min/max keys.  Manifests are written as <table>.manifest.json next to each
Parquet output.  Hashes are stable across runs for identical inputs.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd


def hash_file(path: str | Path) -> str:
    """SHA-256 of a file's contents."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def hash_dataframe(df) -> str:
    """Stable hash of a DataFrame: uses column dtypes, shape, and a sample."""
    h = hashlib.sha256()
    h.update(str(df.shape).encode())
    h.update(str(list(df.dtypes)).encode())
    h.update(str(df.columns.tolist()).encode())
    # Hash a small sample of values for content stability
    sample = df.head(min(100, len(df)))
    h.update(pd.util.hash_pandas_object(sample, index=False).values.tobytes())
    return h.hexdigest()


def git_commit() -> str | None:
    """Short git commit hash, or None if not a git repo."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return None


def write_manifest(
    table: str,
    path: str | Path,
    input_files: list[str],
    config_hash: str,
    row_count: int,
    key_min: Any,
    key_max: Any,
    git_commit_hash: str | None = None,
) -> dict[str, Any]:
    """Write a manifest JSON file and return its contents."""
    manifest: dict[str, Any] = {
        "table": table,
        "path": str(path),
        "created_at": datetime.now(UTC).isoformat(),
        "input_hashes": {f: hash_file(f) for f in input_files},
        "config_hash": config_hash,
        "git_commit": git_commit_hash or git_commit(),
        "row_count": row_count,
        "key_min": str(key_min),
        "key_max": str(key_max),
    }
    manifest_path = Path(path).with_suffix(".manifest.json")
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
    return manifest


def read_manifest(path: str | Path) -> dict[str, Any]:
    """Read a manifest JSON file."""
    with open(path) as f:
        return json.load(f)


def manifest_hash(manifest: dict[str, Any]) -> str:
    """Stable hash of a manifest's contents (excluding created_at)."""
    m = {k: v for k, v in manifest.items() if k != "created_at"}
    h = hashlib.sha256()
    h.update(json.dumps(m, sort_keys=True).encode())
    return h.hexdigest()