"""Stable logging, seeding and timing (G5, G9)."""

from __future__ import annotations

import json
import logging
import os
import random
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

LOG = logging.getLogger("tsegold")


class JsonLineFormatter(logging.Formatter):
    """One JSON object per line, UTF-8 safe (Persian text)."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonLineFormatter())
    LOG.handlers[:] = [handler]
    LOG.setLevel(level)
    LOG.propagate = False


def seed_everything(seed: int) -> None:
    """Seed Python and NumPy (G5). Torch is seeded when importable."""
    os.environ["PYTHONHASHSEED"] = str(seed)
    random.seed(seed)
    try:
        import numpy as np

        np.random.seed(seed)
    except ImportError:  # numpy is a declared dependency; tolerate minimal envs
        pass
    try:
        import torch

        torch.manual_seed(seed)
    except ImportError:
        pass


def library_versions() -> dict[str, str]:
    """Versions logged with every run (G5)."""
    names = ["polars", "pyarrow", "numpy", "pydantic", "yaml"]
    versions: dict[str, str] = {"python": sys.version.split()[0]}
    for name in names:
        try:
            mod = __import__(name)
            versions[name] = getattr(mod, "__version__", "unknown")
        except ImportError:
            versions[name] = "missing"
    return versions


@contextmanager
def stage_timer(stage: str) -> Iterator[None]:
    """Log wall time and peak RSS for a stage (G4 memory budget)."""
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed = time.perf_counter() - start
        peak_mb = _peak_rss_mb()
        LOG.info(
            "stage_done",
            extra={"fields": {"stage": stage, "seconds": round(elapsed, 3),
                              "peak_rss_mb": peak_mb}},
        )


def _peak_rss_mb() -> float | None:
    try:
        import psutil

        return round(psutil.Process().memory_info().rss / (1024 * 1024), 1)
    except ImportError:
        return None

