"""Run one untrusted Python script in a restricted child process.

Two entry points share this implementation:

* ``run_script`` — local subprocess (development / no Docker).
* ``run`` — delegates to the Compose `sandbox` service when SANDBOX_URL is set,
  otherwise calls ``run_script``. The web app always calls ``run``.

The result schema is deliberately small and strict so the UI can render it
without ever trusting a script to produce a verdict, a status or a file path.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from live.config import MAX_SCRIPT_BYTES, SANDBOX_TIMEOUT_S, SANDBOX_URL
from live.sandbox.limits import limits_label, platform_limits

WORKER = Path(__file__).resolve().parent / "worker.py"

RESULT_KEYS = {"ok", "result", "stdout", "stderr", "error", "stats"}
STATS_KEYS = {"wall_s", "limits"}

_BLOCKED_ATTRS = frozenset({
    "__class__", "__base__", "__bases__", "__mro__", "__subclasses__",
    "__globals__", "__builtins__", "__code__", "__closure__", "__dict__",
    "__reduce__", "__reduce_ex__", "__getattribute__", "__init_subclass__",
    "__loader__", "__spec__", "__self__", "__func__", "__module__",
})
_BLOCKED_CALLS = frozenset({
    "open", "eval", "exec", "compile", "input", "breakpoint",
    "__import__", "globals", "locals", "vars", "dir", "getattr",
    "setattr", "delattr", "help",
})


def scan_script(script: str) -> list[str]:
    """AST guard. Cheap defence-in-depth before the process boundary."""
    if not isinstance(script, str):
        return ["script must be a string"]
    if len(script.encode("utf-8")) > MAX_SCRIPT_BYTES:
        return [f"script exceeds {MAX_SCRIPT_BYTES} bytes"]
    try:
        tree = ast.parse(script)
    except SyntaxError as exc:
        return [f"syntax: {exc.msg} (line {exc.lineno})"]
    bad: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in _BLOCKED_ATTRS:
            bad.append(f"attribute {node.attr} is blocked")
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in _BLOCKED_CALLS):
            bad.append(f"call {node.func.id}() is blocked")
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""])
            for name in names:
                from live.sandbox.worker import SAFE_MODULES
                if name.split(".")[0] not in SAFE_MODULES:
                    bad.append(f"import {name} is blocked")
    return sorted(set(bad))


def _strict_loads(text: str) -> dict:
    def _reject(value: str) -> None:
        raise ValueError(f"non-finite JSON constant: {value}")
    data = json.loads(text, parse_constant=_reject)
    if not isinstance(data, dict):
        raise ValueError("worker did not return an object")  # noqa: TRY004 - API contract uses ValueError
    return data


def _scrubbed_env() -> dict[str, str]:
    keep = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _error(kind: str, message: str, started: float, **extra) -> dict:
    out = {
        "ok": False, "result": None, "stdout": "", "stderr": "",
        "error": {"type": kind, "message": message},
        "stats": {"wall_s": round(time.perf_counter() - started, 4),
                  "limits": limits_label()},
    }
    out.update(extra)
    return out


def run_script(script: str, *, context: dict | None = None,
               timeout_s: float | None = None, cpu_s: int = 5,
               mem_mb: int = 256, max_output_bytes: int = 65536) -> dict:
    """Execute the script in a child process and return a validated result."""
    started = time.perf_counter()
    timeout_s = float(timeout_s or SANDBOX_TIMEOUT_S)
    violations = scan_script(script)
    if violations:
        return _error("GuardRejected", "; ".join(violations), started)

    job = json.dumps({"script": script, "context": context or {}},
                     ensure_ascii=False)
    try:
        with tempfile.TemporaryDirectory(prefix="tse-sbx-") as cwd:
            proc = subprocess.Popen(
                [sys.executable, "-I", "-S", str(WORKER)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                env=_scrubbed_env(), cwd=cwd, **platform_limits(cpu_s, mem_mb))
            try:
                stdout, stderr = proc.communicate(job, timeout=timeout_s)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                return _error("TimeoutExpired",
                              f"script exceeded {timeout_s}s", started)
    except OSError as exc:
        return _error(type(exc).__name__, str(exc), started)

    try:
        data = _strict_loads(stdout)
    except (ValueError, json.JSONDecodeError) as exc:
        return _error("InvalidResult", str(exc), started,
                      stdout=stdout[:max_output_bytes],
                      stderr=stderr[:max_output_bytes])

    # Normalise and enforce the schema; never pass through extra keys.
    out = {
        "ok": bool(data.get("ok")),
        "result": data.get("result"),
        "stdout": str(data.get("stdout", ""))[:max_output_bytes],
        "stderr": str(data.get("stderr", ""))[:max_output_bytes],
        "error": data.get("error") if isinstance(data.get("error"), dict) else None,
        "stats": data.get("stats") if isinstance(data.get("stats"), dict) else {},
    }
    stats = {k: out["stats"].get(k) for k in STATS_KEYS}
    stats["wall_s"] = round(float(stats["wall_s"] or 0)
                            + time.perf_counter() - started, 4)
    stats["limits"] = limits_label()
    out["stats"] = stats
    try:
        json.dumps(out, allow_nan=False)                      # strict JSON
    except (TypeError, ValueError) as exc:
        return _error("InvalidResult", str(exc), started)
    if set(out) != RESULT_KEYS:
        return _error("InvalidResult", "result schema mismatch", started)
    return out


def run_remote(url: str, script: str, context: dict | None = None,
               timeout_s: float | None = None) -> dict:
    """Call the Compose sandbox service. Uses requests from the web process."""
    import requests
    r = requests.post(url.rstrip("/") + "/run",
                      json={"script": script, "context": context or {},
                            "timeout_s": timeout_s or SANDBOX_TIMEOUT_S},
                      timeout=(timeout_s or SANDBOX_TIMEOUT_S) + 5)
    r.raise_for_status()
    data = r.json()
    return data if isinstance(data, dict) else _error(
        "InvalidResult", "service returned non-object", 0.0)


def run(script: str, *, context: dict | None = None,
        timeout_s: float | None = None, **kwargs) -> dict:
    """Preferred entry point: remote when configured, local otherwise."""
    url = os.environ.get("SANDBOX_URL", SANDBOX_URL).strip()
    if url:
        return run_remote(url, script, context, timeout_s)
    return run_script(script, context=context, timeout_s=timeout_s, **kwargs)
