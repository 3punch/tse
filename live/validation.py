"""Purged walk-forward folds for financial panels.

Idea 2 from docs/KAGGLE_INSPIRATION.html. A plain expanding split leaks when a
label spans several sessions: the last training rows still "see" the first
test rows through their forward returns. We remove ``horizon`` sessions before
each test block (purge) and optionally a further ``embargo`` gap for features
with longer memory.

This module only produces index ranges. It never reads data, fits a model or
claims that any resulting score is tradable.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Fold:
    """Zero-based, half-open index ranges: train = [a, b), test = [c, d)."""

    train_start: int
    train_end: int
    test_start: int
    test_end: int

    @property
    def train(self) -> np.ndarray:
        return np.arange(self.train_start, self.train_end)

    @property
    def test(self) -> np.ndarray:
        return np.arange(self.test_start, self.test_end)

    def as_dict(self) -> dict:
        return {
            "train_start": self.train_start,
            "train_end": self.train_end,
            "test_start": self.test_start,
            "test_end": self.test_end,
            "purged_sessions": self.test_start - self.train_end,
            "train_size": self.train_end - self.train_start,
            "test_size": self.test_end - self.test_start,
        }


def walk_forward_folds(n: int, *, n_splits: int = 5,
                       train_fraction: float = 0.6, horizon: int = 3,
                       embargo: int = 0, expanding: bool = True) -> list[Fold]:
    """Build purged forward folds over ``n`` ordered observations.

    The first test block starts at ``round(n * train_fraction)``. Every fold
    removes ``horizon + embargo`` rows immediately before its test block.
    With ``expanding=False`` the training window keeps a constant length
    instead of growing from zero.
    """
    if n < 20:
        raise ValueError("need at least 20 observations")
    if n_splits < 2:
        raise ValueError("n_splits must be at least 2")
    if not 0.2 <= train_fraction <= 0.9:
        raise ValueError("train_fraction must be within [0.2, 0.9]")
    if horizon < 1 or embargo < 0:
        raise ValueError("horizon must be >= 1 and embargo >= 0")

    gap = horizon + embargo
    first_test = round(n * train_fraction)
    available = n - first_test
    test_size = max(1, available // n_splits)
    train_len = max(1, first_test - gap)
    folds: list[Fold] = []

    for k in range(n_splits):
        test_start = first_test + k * test_size
        test_end = min(n, test_start + test_size)
        if test_start >= n:
            break
        train_end = test_start - gap
        if train_end <= 0:
            break
        train_start = (0 if expanding
                       else max(0, train_end - train_len))
        if train_end - train_start < 10:          # too small to learn anything
            break
        folds.append(Fold(train_start, train_end, test_start, test_end))
        if test_end == n:
            break
    if len(folds) < 2:
        raise ValueError("not enough sessions for the requested folds")
    return folds


def summary(folds: list[Fold]) -> list[dict]:
    """JSON-safe description of the folds actually produced."""
    return [f.as_dict() for f in folds]
