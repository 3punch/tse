"""OS-level limits for the sandbox child process.

POSIX gets real rlimits. Windows has no rlimits, so the local fallback is a
wall-clock timeout, an isolated interpreter (`-I -S`), a scrubbed environment
and output caps. On Windows the hard resource boundary is the Docker sandbox
service; this module says so rather than pretending otherwise.
"""

from __future__ import annotations

import os
import subprocess


def platform_limits(cpu_s: int = 5, mem_mb: int = 256) -> dict:
    """Keyword arguments for subprocess.Popen (platform dependent)."""
    out: dict = {"close_fds": True}
    if os.name == "posix":
        import resource

        def _apply() -> None:
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 1))
            cap = mem_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
            resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
            resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
            try:
                resource.setrlimit(resource.RLIMIT_NPROC, (32, 32))
            except (ValueError, OSError):
                pass                       # not available on every POSIX host

        out["preexec_fn"] = _apply
        out["start_new_session"] = True
    else:
        # CREATE_NO_WINDOW avoids a console flash on Windows hosts.
        flag = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if flag:
            out["creationflags"] = flag
    return out


def limits_label() -> str:
    return ("posix-rlimits-cpu-as-nofile-fsize"
            if os.name == "posix" else "windows-timeout-only")
