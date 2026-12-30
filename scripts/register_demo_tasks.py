"""Register the three Windows Scheduled Tasks for the daily demo pipeline.

Requires Windows Task Scheduler (schtasks.exe). Tasks run on Iran's trading
week (Sat-Wed) in local Tehran time; the Python pipeline applies the full
holiday calendar gate before doing any work.

Usage:
    python scripts/register_demo_tasks.py --dry-run
    python scripts/register_demo_tasks.py
    python scripts/register_demo_tasks.py --unregister
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "daily_demo_pipeline.py"
TASKS = (
    ("TSE Demo News", "08:30", "news"),
    ("TSE Demo Forecast", "13:30", "forecast"),
    ("TSE Demo Build", "14:30", "build"),
)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--unregister", action="store_true")
    args = ap.parse_args()

    for name, at, step in TASKS:
        if args.unregister:
            cmd = ["schtasks", "/Delete", "/TN", name, "/F"]
        else:
            command = f'"{sys.executable}" "{SCRIPT}" --step {step}'
            cmd = ["schtasks", "/Create", "/TN", name, "/TR", command,
                   "/SC", "WEEKLY", "/D", "SAT,SUN,MON,TUE,WED",
                   "/ST", at, "/F"]
        print("$", " ".join(cmd))
        if not args.dry_run:
            subprocess.run(cmd, check=True)


if __name__ == "__main__":
    main()
