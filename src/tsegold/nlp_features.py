"""Telegram NLP pipeline (P3 / later milestones) — BLUEPRINT.md §8.5.

Persian text normalisation, timestamps, MinHash de-duplication,
entity linking, daily feature aggregation.
"""

from __future__ import annotations


def normalise_text(text: str) -> str:
    raise NotImplementedError("nlp_features.normalise_text")


def extract_entities(text: str, lexicon: dict) -> list[str]:
    raise NotImplementedError("nlp_features.extract_entities")