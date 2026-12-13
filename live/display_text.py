"""Display-only Persian text cleanup.

Stored news can contain a literal ZWNJ from older ingestion. The product now
uses real spaces everywhere, so every API response that returns stored text
passes through here. The database is never modified: this is a presentation
rule, not a data migration.
"""

from __future__ import annotations

ZWNJ = "\u200c"


def clean(value) -> str:
    if value is None:
        return ""
    return str(value).replace(ZWNJ, " ")


def clean_fields(row: dict, *fields: str) -> dict:
    for field in fields:
        if field in row and isinstance(row[field], str):
            row[field] = clean(row[field])
    return row
