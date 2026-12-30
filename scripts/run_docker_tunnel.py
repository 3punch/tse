"""Run the Cloudflare Quick Tunnel for the local Docker web service.

Keeps stdout/stderr in runtime_config/cloudflared.log so the generated
trycloudflare.com URL can be found after every start (Quick Tunnel assigns a
new hostname on each launch). Intended to be launched at Windows logon by
scripts/register_tunnel_task.py.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "runtime_config" / "cloudflared.log"
CLOUDFLARED = Path(r"C:\Program Files (x86)\cloudflared\cloudflared.exe")


def main() -> None:
    if not CLOUDFLARED.exists():
        print("cloudflared.exe not found at", CLOUDFLARED, file=sys.stderr)
        sys.exit(2)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(CLOUDFLARED), "tunnel", "--url", "http://127.0.0.1:8000",
           "--protocol", "http2"]
    with LOG.open("a", encoding="utf-8", errors="replace") as fh:
        fh.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} starting tunnel ===\n")
        fh.flush()
        raise SystemExit(subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT).returncode)


if __name__ == "__main__":
    main()
