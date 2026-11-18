"""Purged walk-forward splitter tests (no data needed)."""

from __future__ import annotations

import pytest

from live.validation import walk_forward_folds


def test_expanding_folds_are_ordered_purged_and_disjoint():
    folds = walk_forward_folds(600, n_splits=5, train_fraction=0.6,
                               horizon=3, embargo=2)
    assert len(folds) == 5
    for k, f in enumerate(folds):
        assert f.train_start == 0                         # expanding
        assert f.train_end < f.test_start
        assert f.test_start - f.train_end == 5            # 3 + 2
        assert not (set(f.train.tolist()) & set(f.test.tolist()))
        if k:
            assert folds[k - 1].test_end <= f.test_start


def test_rolling_keeps_a_constant_training_length():
    folds = walk_forward_folds(600, n_splits=4, train_fraction=0.5,
                               horizon=3, expanding=False)
    sizes = {f.train_end - f.train_start for f in folds}
    assert len(sizes) == 1


def test_embargo_widens_the_gap():
    plain = walk_forward_folds(500, n_splits=4, horizon=3, embargo=0)
    gapped = walk_forward_folds(500, n_splits=4, horizon=3, embargo=10)
    for a, b in zip(plain, gapped):
        assert (b.test_start - b.train_end) - (a.test_start - a.train_end) == 10


def test_invalid_arguments_raise():
    with pytest.raises(ValueError):
        walk_forward_folds(10)
    with pytest.raises(ValueError):
        walk_forward_folds(500, horizon=0)
    with pytest.raises(ValueError):
        walk_forward_folds(500, train_fraction=0.05)
    with pytest.raises(ValueError):
        walk_forward_folds(500, n_splits=1)


def test_summary_is_json_safe():
    folds = walk_forward_folds(300, n_splits=3, horizon=3)
    d = folds[0].as_dict()
    assert {"train_start", "train_end", "test_start", "test_end",
            "purged_sessions", "train_size", "test_size"} <= set(d)
    assert all(isinstance(v, int) for v in d.values())
