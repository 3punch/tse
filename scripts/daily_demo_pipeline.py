"""Daily Kaggle -> static demo pipeline (Tehran market calendar aware).

Three small steps, designed to be triggered by Windows Task Scheduler at:
  * 08:30  news    -- analyse pending market headlines on Kaggle GPU
  * 13:30  forecast-- collect final prices, then forecast on Kaggle GPU
  * 14:30  build   -- rebuild self-contained static demo + full-UI Pages export
                      (optionally deploy to Cloudflare Pages with --publish)

Kaggle has no scheduler and cannot read the local SQLite DB or Iranian market
endpoints. This PC remains the orchestrator; Kaggle only supplies free GPU
inference on an exported bundle of context/news.

Usage:
    python scripts/daily_demo_pipeline.py --step news --dry-run
    python scripts/daily_demo_pipeline.py --step forecast
    python scripts/daily_demo_pipeline.py --step build --publish
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "runtime_config" / "demo_pipeline.log"


def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def calendar_gate(force: bool = False) -> tuple[bool, str]:
    """Return (allowed, reason) using the project's layered Iranian calendar."""
    if force:
        return True, "forced"
    sys.path.insert(0, str(ROOT))
    from live.calendar_ir import get_calendar

    today = get_calendar().today()
    if not today["is_session"]:
        return False, f"not a trading day ({today['reason_fa']})"
    return True, f"{today['today_fa']} · {today['session_window']} · {today['state']}"


def run(cmd: list[str], *, dry_run: bool = False, timeout: int = 3 * 3600) -> int:
    log("$ " + " ".join(cmd))
    if dry_run:
        return 0
    res = subprocess.run(cmd, cwd=str(ROOT), check=False, timeout=timeout)
    if res.returncode:
        log(f"FAILED ({res.returncode}): {' '.join(cmd)}")
    return res.returncode


def kaggle_cmd(mode: str, args: argparse.Namespace) -> list[str]:
    cmd = [sys.executable, str(ROOT / "scripts" / "kaggle_run.py"),
           "--mode", mode, "--model", args.model,
           "--accelerator", args.accelerator,
           "--poll", "--poll-timeout", str(args.poll_timeout), "--import"]
    if mode == "backlog":
        cmd += ["--limit", str(args.news_limit)]
    else:
        cmd += ["--forecast-limit", str(args.forecast_limit)]
    return cmd


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", choices=("news", "forecast", "build", "all"), required=True)
    ap.add_argument("--model", default="qwen3:14b")
    ap.add_argument("--accelerator", default=os.environ.get(
        "KAGGLE_ACCELERATOR", "NvidiaTeslaT4"))
    ap.add_argument("--news-limit", type=int, default=60)
    ap.add_argument("--forecast-limit", type=int, default=10)
    ap.add_argument("--poll-timeout", type=int, default=7200)
    ap.add_argument("--publish", action="store_true",
                    help="deploy demo_deploy/ to Cloudflare Pages via wrangler")
    ap.add_argument("--project-name", default="tse-demo")
    ap.add_argument("--force", action="store_true", help="ignore market calendar gate")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    ok, why = calendar_gate(args.force)
    log(f"step={args.step} calendar={'OK' if ok else 'SKIP'} ({why})")
    if not ok:
        return

    steps = ("news", "forecast", "build") if args.step == "all" else (args.step,)
    for step in steps:
        if step == "news":
            rc = run(kaggle_cmd("backlog", args), dry_run=args.dry_run,
                     timeout=args.poll_timeout + 600)
        elif step == "forecast":
            rc = run([sys.executable, "-m", "live.collector", "--once"],
                     dry_run=args.dry_run, timeout=900)
            if rc == 0:
                rc = run(kaggle_cmd("forecast", args), dry_run=args.dry_run,
                         timeout=args.poll_timeout + 600)
        else:
            rc = run([sys.executable, str(ROOT / "scripts" / "build_static_demo.py")],
                     dry_run=args.dry_run, timeout=300)
            if rc == 0:
                rc = run([sys.executable, str(ROOT / "scripts" / "build_pages_export.py")],
                         dry_run=args.dry_run, timeout=600)
            if rc == 0 and args.publish:
                rc = run(["npx", "wrangler", "pages", "deploy", "pages_deploy",
                          "--project-name", args.project_name, "--branch", "main",
                          "--commit-dirty=true"],
                         dry_run=args.dry_run, timeout=900)
        if rc:
            sys.exit(rc)
    log(f"step={args.step} done")


if __name__ == "__main__":
    main()
