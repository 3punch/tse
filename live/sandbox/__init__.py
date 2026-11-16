"""Restricted subprocess sandbox for user-authored Python scripts.

The sandbox is defence-in-depth, not a security boundary on Windows. The hard
boundary is the `sandbox` container in docker-compose.yml. See docs/DOCKER.md.
"""

from live.sandbox.limits import limits_label, platform_limits
from live.sandbox.runner import run, run_script, scan_script

__all__ = [
           "limits_label",
           "platform_limits",
           "run",
           "run_script",
           "scan_script",
]
