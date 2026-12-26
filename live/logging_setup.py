"""Central logging configuration for the workbench processes.

One place decides the format and level for the web app, the collector and
the sandbox-adjacent workers, instead of ~100 scattered ``print()`` calls
with ad-hoc prefixes. Library modules log through
``logging.getLogger(__name__)``; only true CLI entrypoints (``--status``
tables, ``set_role``) still print to stdout for the human at the terminal.

Level comes from ``TSE_LOG_LEVEL`` (default ``INFO``). ``configure()`` is
idempotent and never replaces handlers installed by the embedding process
(uvicorn, pytest), it only sets the root level in that case.
"""

from __future__ import annotations

import logging
import os

_CONFIGURED = False


def configure(level: str | None = None) -> logging.Logger:
    """Configure root logging once; return the root logger."""
    global _CONFIGURED
    root = logging.getLogger()
    if _CONFIGURED:
        return root
    name = str(level or os.environ.get("TSE_LOG_LEVEL", "INFO")).upper()
    resolved = getattr(logging, name, logging.INFO)
    if root.handlers:
        # Embedded (uvicorn/pytest already configured handlers): respect
        # them, just make sure our level is applied.
        root.setLevel(resolved)
    else:
        logging.basicConfig(
            level=resolved,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
    _CONFIGURED = True
    return root
