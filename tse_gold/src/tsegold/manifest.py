"""Stage manifests (BLUEPRINT §7, G10).

Each output table gets `<table>.manifest.json` with input hashes, config hash,
git commit, row count and key min/max. Re-running a stage is safe because the
manifest lets you check whether inputs changed.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

import polars as pl


def file_sha256(path: str | Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def git_commit(repo: str | Path = ".") -> str | None:
    """Return the current git commit, or None outside a git repo."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            check=True,
        )
        return out.stdout.strip() or None
    except (OSError, subprocess.CalledProcessError):
        return None


def manifest_path(table_path: str | Path) -> Path:
    p = Path(table_path)
    return p.with_name(p.name + ".manifest.json")


def _key_bounds(df: pl.DataFrame, key: list[str]) -> dict[str, dict[str, Any]]:
    bounds: dict[str, dict[str, Any]] = {}
    if df.height == 0:
        return bounds
    for col in key:
        s = df.get_column(col)
        bounds[col] = {"min": str(s.min()), "max": str(s.max())}
    return bounds


def write_manifest(
    table_path: str | Path,
    *,
    input_paths: list[str | Path],
    config_hash: str,
    df: pl.DataFrame,
    key: list[str],
    repo: str | Path = ".",
) -> dict[str, Any]:
    """Write `<table>.manifest.json` next to the table and return its contents."""
    inputs = {str(p): file_sha256(p) for p in input_paths}
    manifest: dict[str, Any] = {
        "table": Path(table_path).name,
        "input_hashes": inputs,
        "config_hash": config_hash,
        "git_commit": git_commit(repo),
        "row_count": df.height,
        "key": key,
        "key_bounds": _key_bounds(df, key),
    }
    out = manifest_path(table_path)
    out.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return manifest


def read_manifest(table_path: str | Path) -> dict[str, Any]:
    return json.loads(manifest_path(table_path).read_text(encoding="utf-8"))
