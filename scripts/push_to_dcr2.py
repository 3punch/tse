"""Tag and push the project's two Docker images to the company dcr2 registry.

Build first (from the repo root):
    docker build --target web     -t tse-workbench:latest .
    docker build --target sandbox -t tse-sandbox:latest .

Then authenticate once (credentials are kept by Docker Desktop, never by this script):
    docker login dcr2.sinic.ir

Push (Zot accepts root-level repositories, so --namespace is optional):
    python scripts/push_to_dcr2.py
    python scripts/push_to_dcr2.py --namespace <optional-prefix> --dry-run
"""

from __future__ import annotations

import argparse
import subprocess
import sys

IMAGES = ("tse-workbench", "tse-sandbox")
DEFAULT_REGISTRY = "dcr2.sinic.ir"


def run(cmd: list[str], *, dry_run: bool = False) -> int:
    print("$ " + " ".join(cmd), flush=True)
    if dry_run:
        return 0
    return subprocess.run(cmd, check=False).returncode


def git_short_sha() -> str:
    res = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        capture_output=True, text=True, check=False,
    )
    return res.stdout.strip() if res.returncode == 0 else "local"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--registry", default=DEFAULT_REGISTRY)
    ap.add_argument("--namespace", default="",
                    help="optional repository prefix on dcr2 (root-level by default)")
    ap.add_argument("--tag", default=None,
                    help="extra immutable tag (default: current git short SHA)")
    ap.add_argument("--with-ollama", action="store_true",
                    help="also mirror ollama/ollama:latest (~8.5 GB)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    ns = args.namespace.strip().strip("/")
    extra = args.tag or git_short_sha()
    registry = args.registry.strip().strip("/")

    targets = list(IMAGES) + (["ollama/ollama"] if args.with_ollama else [])
    for name in targets:
        local = "ollama/ollama:latest" if name == "ollama/ollama" else f"{name}:latest"
        repo = name.rsplit("/", 1)[-1]
        remote = f"{registry}/{ns}/{repo}" if ns else f"{registry}/{repo}"
        for tag in ("latest", extra):
            rc = run(["docker", "tag", local, f"{remote}:{tag}"], dry_run=args.dry_run)
            if rc:
                return rc
            rc = run(["docker", "push", f"{remote}:{tag}"], dry_run=args.dry_run)
            if rc:
                return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
