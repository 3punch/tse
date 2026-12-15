#!/usr/bin/env python3
"""Build or verify live/static/app.js from modular sources in live/static/modules/.

Why keep both `modules/*.js` and bundled `app.js`?
- Developers edit focused, single-concern modules (200-1000 lines each) instead
  of scrolling a 3700-line monolith.
- `index.html`, `sw.js`, and existing static contract tests continue loading
  and verifying `/static/app.js` with a single cache-busted script request and
  zero runtime bundler dependency.

Usage:
    python scripts/build_frontend.py          # bundle modules -> live/static/app.js
    python scripts/build_frontend.py --check  # exit non-zero if out of sync
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES_DIR = ROOT / "live" / "static" / "modules"
TARGET = ROOT / "live" / "static" / "app.js"


def bundle_text() -> str:
    files = sorted(MODULES_DIR.glob("*.js"))
    if not files:
        raise RuntimeError(f"No module files found under {MODULES_DIR}")
    parts = [p.read_text(encoding="utf-8") for p in files]
    return "".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="Verify live/static/app.js matches modules/*.js")
    args = parser.parse_args(argv)

    bundled = bundle_text()
    if args.check:
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""
        if current != bundled:
            print("ERROR: live/static/app.js is out of sync with live/static/modules/*.js. "
                  "Run: python scripts/build_frontend.py", file=sys.stderr)
            return 1
        print(f"OK: {TARGET.relative_to(ROOT)} matches {len(list(MODULES_DIR.glob('*.js')))} modules.")
        return 0

    TARGET.write_text(bundled, encoding="utf-8")
    print(f"Built {TARGET.relative_to(ROOT)} ({len(bundled)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
