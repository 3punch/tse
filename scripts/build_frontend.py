#!/usr/bin/env python3
"""Build or verify live/static/app.js from modular sources in live/static/modules/.

Why keep both `modules/*.js` and bundled `app.js`?
- Developers edit focused, single-concern modules (200-1000 lines each) instead
  of scrolling a 3700-line monolith.
- `index.html`, `sw.js`, and existing static contract tests continue loading
  and verifying `/static/app.js` with a single cache-busted script request and
  zero runtime bundler dependency.

Asset version stamps are derived, not hand-edited (2026-12 cleanup): the
stamp is the first 12 hex chars of the SHA-256 over the bundled JS plus the
three stylesheets, written into every ``?v=`` query in index.html/login.html
and into the ``VERSION`` cache name in sw.js. A stale service-worker cache
therefore cannot outlive a frontend change.

Usage:
    python scripts/build_frontend.py          # bundle + restamp assets
    python scripts/build_frontend.py --check  # exit non-zero if out of sync
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES_DIR = ROOT / "live" / "static" / "modules"
STATIC_DIR = ROOT / "live" / "static"
TARGET = STATIC_DIR / "app.js"
STAMPED_HTML = (STATIC_DIR / "index.html", STATIC_DIR / "login.html")
SW_PATH = STATIC_DIR / "sw.js"
STAMP_CSS = ("app.css", "dashboard.css", "themes.css")

_STAMP_RE = re.compile(r"(\?v=)[A-Za-z0-9_-]+")
_SW_RE = re.compile(r"const VERSION = 'tse-shell-[^']+';")


def bundle_text() -> str:
    files = sorted(MODULES_DIR.glob("*.js"))
    if not files:
        raise RuntimeError(f"No module files found under {MODULES_DIR}")
    parts = [p.read_text(encoding="utf-8") for p in files]
    return "".join(parts)


def asset_stamp(bundled: str) -> str:
    digest = hashlib.sha256(bundled.encode("utf-8"))
    for name in STAMP_CSS:
        path = STATIC_DIR / name
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def stamped_html(text: str, stamp: str) -> str:
    return _STAMP_RE.sub(r"\g<1>" + stamp, text)


def stamped_sw(text: str, stamp: str) -> str:
    return _SW_RE.sub(f"const VERSION = 'tse-shell-{stamp}';", text, count=1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="Verify live/static/app.js matches modules/*.js "
                             "and every asset stamp matches the bundle hash")
    args = parser.parse_args(argv)

    bundled = bundle_text()
    stamp = asset_stamp(bundled)
    if args.check:
        errors: list[str] = []
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""
        if current != bundled:
            errors.append(
                f"{TARGET.relative_to(ROOT)} is out of sync with "
                f"{len(list(MODULES_DIR.glob('*.js')))} modules. "
                "Run: python scripts/build_frontend.py")
        for path in STAMPED_HTML:
            if path.exists() and stamped_html(
                    path.read_text(encoding="utf-8"), stamp) != path.read_text(encoding="utf-8"):
                errors.append(
                    f"{path.relative_to(ROOT)} asset stamps do not match the "
                    f"bundle hash ({stamp}). Run: python scripts/build_frontend.py")
        if SW_PATH.exists() and stamped_sw(
                SW_PATH.read_text(encoding="utf-8"), stamp) != SW_PATH.read_text(encoding="utf-8"):
            errors.append(
                f"{SW_PATH.relative_to(ROOT)} VERSION does not match the "
                f"bundle hash ({stamp}). Run: python scripts/build_frontend.py")
        if errors:
            for err in errors:
                print("ERROR: " + err, file=sys.stderr)
            return 1
        print(f"OK: {TARGET.relative_to(ROOT)} matches "
              f"{len(list(MODULES_DIR.glob('*.js')))} modules and asset "
              f"stamp {stamp}.")
        return 0

    TARGET.write_text(bundled, encoding="utf-8")
    for path in STAMPED_HTML:
        if path.exists():
            text = path.read_text(encoding="utf-8")
            path.write_text(stamped_html(text, stamp), encoding="utf-8")
    if SW_PATH.exists():
        SW_PATH.write_text(
            stamped_sw(SW_PATH.read_text(encoding="utf-8"), stamp),
            encoding="utf-8")
    print(f"Built {TARGET.relative_to(ROOT)} ({len(bundled)} bytes, "
          f"asset stamp {stamp})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
