"""Hermetic tests for the restricted subprocess sandbox."""

from __future__ import annotations

import json
import os

import pytest

from live.sandbox import limits_label, platform_limits, run, run_script, scan_script

RESULT_KEYS = {"ok", "result", "stdout", "stderr", "error", "stats"}


def _strict(r: dict) -> None:
    assert set(r) == RESULT_KEYS
    assert isinstance(r["ok"], bool)
    assert isinstance(r["stdout"], str) and isinstance(r["stderr"], str)
    assert r["error"] is None or isinstance(r["error"], dict)
    assert {"wall_s", "limits"} <= set(r["stats"])
    json.dumps(r, ensure_ascii=False, allow_nan=False)


def test_valid_script_returns_result_and_captured_stdout():
    r = run_script("print('hello')\nresult = sum(data.values()) + 1",
                   context={"a": 1, "b": 2}, timeout_s=5)
    assert r["ok"] and r["result"] == 4
    assert "hello" in r["stdout"]
    assert r["error"] is None
    _strict(r)


def test_emit_is_an_alternative_result_channel():
    r = run_script("emit({'m': 3})", timeout_s=5)
    assert r["ok"] and r["result"] == {"m": 3}
    _strict(r)


@pytest.mark.parametrize("script", [
    "open('secret.txt').read()",
    "import os",
    "from pathlib import Path",
    "__import__('ctypes')",
    "x = ().__class__.__base__.__subclasses__()",
    "eval('1+1')",
    "globals()",
])
def test_dangerous_scripts_are_rejected_before_launch(script):
    r = run_script(script, timeout_s=5)
    assert not r["ok"]
    assert r["error"]["type"] == "GuardRejected"
    assert r["stdout"] == ""
    _strict(r)


def test_scan_script_reports_syntax_errors():
    errs = scan_script("def broken(:\n  pass")
    assert errs and "syntax:" in errs[0]


def test_infinite_loop_is_killed():
    r = run_script("while True:\n    pass", timeout_s=1)
    assert not r["ok"]
    assert r["error"]["type"] == "TimeoutExpired"
    _strict(r)


def test_non_finite_result_is_rejected():
    r = run_script("emit(float('nan'))", timeout_s=5)
    assert not r["ok"]
    assert r["error"]["type"] == "ValueError"
    _strict(r)


def test_output_is_capped():
    r = run_script("print('x' * 200000)", timeout_s=5)
    assert r["ok"]
    assert len(r["stdout"]) == 65536
    _strict(r)


def test_platform_limits_are_reported_honestly():
    kw = platform_limits(cpu_s=2, mem_mb=128)
    label = limits_label()
    if os.name == "nt":
        assert "preexec_fn" not in kw
        assert label == "windows-timeout-only"
    else:
        assert callable(kw.get("preexec_fn"))
        assert label.startswith("posix-rlimits")


def test_run_uses_local_path_when_no_service_configured(monkeypatch):
    monkeypatch.delenv("SANDBOX_URL", raising=False)
    r = run("result = 6 * 7", timeout_s=5)
    assert r["ok"] and r["result"] == 42


def test_service_endpoint_shape(monkeypatch):
    from fastapi.testclient import TestClient

    from live.sandbox.server import app
    with TestClient(app) as c:
        assert c.get("/health").json()["ok"] is True
        r = c.post("/run", json={"script": "result = 9", "context": {}})
        assert r.status_code == 200
        assert r.json()["result"] == 9
