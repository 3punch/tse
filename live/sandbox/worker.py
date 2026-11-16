"""Child process for one user script. Never imported by the web process.

The worker reads a single JSON job from stdin, executes the script with a
restricted builtin mapping, and writes ONE JSON result line to stdout. The
user's own print() output is captured into the result's `stdout` field, so it
cannot corrupt the protocol.

This is a lightweight restriction layer. Dunder introspection is screened by
`runner.scan_script()` before launch; the real isolation boundary is the
separate process and, in Docker, the sandbox container.
"""

from __future__ import annotations

import builtins
import contextlib
import io
import json
import sys
import time
from types import MappingProxyType

SAFE_MODULES = frozenset({
    "math", "statistics", "json", "datetime", "decimal",
    "fractions", "itertools", "functools", "random",
})

_REAL_IMPORT = builtins.__import__
_EXC_TYPES = (ValueError, TypeError, KeyError, IndexError,
              ZeroDivisionError, ArithmeticError, AssertionError,
              StopIteration, LookupError)


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".", 1)[0]
    if root not in SAFE_MODULES:
        raise ImportError(f"module '{name}' is not allowed in the sandbox")
    return _REAL_IMPORT(name, globals, locals, fromlist, level)


SAFE_BUILTINS: dict = {
    "__import__": _safe_import,
    "abs": abs, "all": all, "any": any, "bool": bool, "chr": chr,
    "dict": dict, "divmod": divmod, "enumerate": enumerate, "filter": filter,
    "float": float, "format": format, "frozenset": frozenset, "int": int,
    "isinstance": isinstance, "len": len, "list": list, "map": map,
    "max": max, "min": min, "next": next, "ord": ord, "pow": pow,
    "range": range, "repr": repr, "reversed": reversed, "round": round,
    "set": set, "slice": slice, "sorted": sorted, "str": str, "sum": sum,
    "tuple": tuple, "zip": zip, "print": print,
    "True": True, "False": False, "None": None,
    "Exception": Exception,
    **{e.__name__: e for e in _EXC_TYPES},
}


def main() -> None:
    started = time.perf_counter()
    out: dict = {"ok": False, "result": None, "stdout": "", "stderr": "",
                 "error": None, "stats": {"wall_s": 0.0, "limits": "worker"}}
    try:
        job = json.loads(sys.stdin.read())
        script = job["script"]
        context = job.get("context") or {}
        if not isinstance(script, str) or not isinstance(context, dict):
            raise ValueError("invalid job")  # noqa: TRY004 - API contract uses ValueError
    except (ValueError, KeyError, TypeError) as exc:
        out["error"] = {"type": type(exc).__name__, "message": str(exc)}
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        return

    emitted: list = []

    def emit(value) -> None:
        emitted.append(value)

    globs: dict = {
        "__builtins__": MappingProxyType(SAFE_BUILTINS),
        "data": MappingProxyType(dict(context)),
        "emit": emit,
    }
    so, se = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(so), contextlib.redirect_stderr(se):
            exec(compile(script, "<user-script>", "exec"), globs)  # noqa: S102
        value = globs.get("result", emitted[-1] if emitted else None)
        json.dumps(value, allow_nan=False)         # strict: no NaN/Infinity
        out.update(ok=True, result=value)
    except BaseException as exc:                   # noqa: BLE001 - report all
        out["error"] = {"type": type(exc).__name__, "message": str(exc)}

    out["stdout"] = so.getvalue()
    out["stderr"] = se.getvalue()
    out["stats"]["wall_s"] = round(time.perf_counter() - started, 4)
    sys.stdout.write(json.dumps(out, ensure_ascii=False, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
