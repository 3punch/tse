"""A broken disk-cache write must never turn a good Codal fetch into a failure.

Regression for:

    _save_disk_cache() raised ``SafetyViolation`` (a ``RuntimeError`` subclass)
    that its ``except OSError`` did not catch. ``fetch_news`` caught the escaping
    ``RuntimeError`` and returned a degraded response -- so the *success* path
    reported "Codal is unavailable" purely because the snapshot could not be
    written. Observed as 5 test failures when the suite ran with the safety
    guard installed.
"""

from __future__ import annotations

import pytest

from live import codal

from tests.test_codal_news import _Response, _letter


class _ExplodingPath:
    """Stands in for CACHE_FILE: every filesystem touch raises."""

    parent = None

    def __init__(self):
        self.parent = self

    def mkdir(self, *args, **kwargs):
        raise RuntimeError("Refusing to write to a protected location")

    def read_text(self, *args, **kwargs):
        raise RuntimeError("Refusing to read a protected location")

    def write_text(self, *args, **kwargs):
        raise RuntimeError("Refusing to write to a protected location")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    codal._cache.clear()
    codal._last_call[0] = 0.0
    monkeypatch.setattr(codal.time, "sleep", lambda seconds: None)


def test_unwritable_cache_still_returns_a_good_response(monkeypatch):
    monkeypatch.setattr(codal, "CACHE_FILE", _ExplodingPath())
    monkeypatch.setattr(codal.requests, "get",
                        lambda *a, **k: _Response({"Letters": [_letter()]}))

    out = codal.fetch_news(symbols="فولاد")

    assert out["ok"] is True
    assert out["degraded"] is False
    assert out["error"] == ""
    assert len(out["items"]) == 1


def test_unreadable_cache_degrades_to_no_snapshot(monkeypatch):
    monkeypatch.setattr(codal, "CACHE_FILE", _ExplodingPath())

    assert codal._load_disk_cache() == {}


def test_failure_path_still_degrades_when_cache_also_unwritable(monkeypatch):
    """Both paths broken: report the upstream failure, never raise."""
    import requests

    monkeypatch.setattr(codal, "CACHE_FILE", _ExplodingPath())

    def _boom(*args, **kwargs):
        raise requests.Timeout("upstream down")

    monkeypatch.setattr(codal.requests, "get", _boom)
    out = codal.fetch_news(symbols="فولاد")

    assert out["ok"] is False
    assert out["degraded"] is True
    assert out["items"] == []
