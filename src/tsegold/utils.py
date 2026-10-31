"""Shared utilities: JSON-lines logging, seeding, per-stage timer,
peak-memory logger.
"""

from __future__ import annotations

import json
import logging
import os
import random
import resource
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime


class JSONLinesHandler(logging.Handler):
    """Emit log records as JSON lines to stdout."""

    def emit(self, record: logging.LogRecord) -> None:
        entry = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        sys.stdout.write(json.dumps(entry) + "\n")
        sys.stdout.flush()


def setup_logging(level: str = "INFO") -> None:
    """Configure root logger to emit JSON lines."""
    logger = logging.getLogger()
    logger.handlers.clear()
    handler = JSONLinesHandler()
    logger.addHandler(handler)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))


def seed_everything(seed: int) -> None:
    """Set Python, NumPy and (if present) PyTorch seeds for reproducibility."""
    random.seed(seed)
    os.environ["PYTHONHASHSEED"] = str(seed)
    try:
        import numpy as np

        np.random.seed(seed)
    except ImportError:
        pass
    try:
        import torch

        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed)
    except ImportError:
        pass


@contextmanager
def stage_timer(stage: str, logger: logging.Logger | None = None):
    """Context manager that logs stage start/end, duration, and peak memory."""
    log = logger or logging.getLogger(__name__)
    start = time.monotonic()
    start_mem = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    log.info("stage_start", extra={"stage": stage})
    try:
        yield
    finally:
        elapsed = time.monotonic() - start
        end_mem = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak_mb = max(start_mem, end_mem) / 1024.0
        log.info(
            "stage_end",
            extra={"stage": stage, "duration_sec": round(elapsed, 3), "peak_mem_mb": round(peak_mb, 1)},
        )