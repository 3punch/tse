"""Purged walk-forward cross-validation (P3.1 / later milestones).

BLUEPRINT.md §8.6.  Purge before test blocks, fit scalers on train only,
inner validation = last 15% of training days, stitch OOS predictions.
"""

from __future__ import annotations


def purged_walk_forward(df, cfg):
    raise NotImplementedError("cv.purged_walk_forward")