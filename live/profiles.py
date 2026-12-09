"""Short Persian company profiles for the tracked symbols.

Names and sectors are taken from TSETMC's official instrument metadata and
stored in configs/symbol_profiles.json. The one-line summaries are deliberately
plain language, not investment advice.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from live.config import ROOT

PATH = ROOT / "configs" / "symbol_profiles.json"


@lru_cache(maxsize=1)
def load() -> dict:
    if not PATH.exists():
        return {}
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def get(symbol: str) -> dict:
    return dict((load().get("symbols") or {}).get(symbol) or {})


def meta() -> dict:
    data = load()
    return {"as_of": data.get("as_of"), "note": data.get("note"),
            "source": data.get("source")}
