"""Install the Windows Startup launcher for the local Docker Cloudflare tunnel.

Uses the user's Startup folder (no administrator rights required; an ONLOGON
scheduled task needs elevation on Windows).

Usage:
    python scripts/register_tunnel_task.py --dry-run
    python scripts/register_tunnel_task.py
    python scripts/register_tunnel_task.py --unregister
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "run_docker_tunnel.py"
STARTUP = (Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" /
           "Start Menu" / "Programs" / "Startup")
LAUNCHER = STARTUP / "TSE Docker Tunnel.bat"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--unregister", action="store_true")
    args = ap.parse_args()

    if args.unregister:
        print(f"remove {LAUNCHER}")
        if not args.dry_run and LAUNCHER.exists():
            LAUNCHER.unlink()
        return

    pythonw = Path(os.environ.get("PYTHONW", r"C:\Users\goatt\AppData\Local\Programs\Python\Python311\pythonw.exe"))
    content = f'@echo off\nstart "" "{pythonw}" "{SCRIPT}"\n'
    print(f"write {LAUNCHER}\n{content.strip()}")
    if not args.dry_run:
        STARTUP.mkdir(parents=True, exist_ok=True)
        LAUNCHER.write_text(content, encoding="ascii")


if __name__ == "__main__":
    main()
