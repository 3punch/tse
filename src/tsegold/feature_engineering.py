"""Feature engineering (P2.3 / later milestones) — BLUEPRINT.md §8.4.

Realised variance, limit state, liquidity, momentum, mean reversion,
news shocks.  All features use sessions strictly before D.
"""

from __future__ import annotations


def compute_features(df, cfg):
    raise NotImplementedError("feature_engineering.compute_features")