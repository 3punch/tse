"""Resumable GGUF downloader.

urllib fails against this proxy with `SSL: UNEXPECTED_EOF_WHILE_READING` and
`_ssl.c:989 handshake`, while `requests` succeeds on the same URL. So the
download path uses requests.

Resume matters here: the connection drops in bursts, and restarting a 4.7 GB
transfer from zero every time would never finish. Partial data stays in
`<file>.part` and a re-run continues from the last byte.

    python scripts/get_model.py --check
    python scripts/get_model.py --model 7b
    python scripts/get_model.py --model 3b
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import requests

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"

MODELS = {
    "7b": {
        "url": ("https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/"
                "resolve/main/Qwen2.5-7B-Instruct-Q4_K_M.gguf"),
        "name": "Qwen2.5-7B-Instruct-Q4_K_M.gguf",
        "note": "recommended: best Persian quality that fits in 8 GB VRAM",
    },
    "3b": {
        "url": ("https://huggingface.co/bartowski/Qwen2.5-3B-Instruct-GGUF/"
                "resolve/main/Qwen2.5-3B-Instruct-Q4_K_M.gguf"),
        "name": "Qwen2.5-3B-Instruct-Q4_K_M.gguf",
        "note": "fast fallback, ~2 GB, weaker on Persian nuance",
    },
}

CHUNK = 1 << 20          # 1 MiB
TIMEOUT = (20, 120)      # connect, read


def target(spec: dict) -> Path:
    return MODELS_DIR / spec["name"]


def check() -> None:
    print(f"models dir: {MODELS_DIR}")
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for key, spec in MODELS.items():
        p = target(spec)
        part = p.with_suffix(p.suffix + ".part")
        if p.exists():
            print(f"  {key:3s} COMPLETE  {p.stat().st_size / 1e9:6.2f} GB  {p.name}")
        elif part.exists():
            print(f"  {key:3s} PARTIAL   {part.stat().st_size / 1e9:6.2f} GB  {part.name}")
        else:
            print(f"  {key:3s} absent    {spec['note']}")


def download(key: str, max_retries: int = 40) -> bool:
    spec = MODELS[key]
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    dest = target(spec)
    part = dest.with_suffix(dest.suffix + ".part")

    if dest.exists():
        print(f"{dest.name} already complete ({dest.stat().st_size / 1e9:.2f} GB)")
        return True

    # Discover total size once.
    head = requests.head(spec["url"], timeout=TIMEOUT, allow_redirects=True)
    total = int(head.headers.get("Content-Length", 0))
    print(f"downloading {spec['name']}  ({total / 1e9:.2f} GB)")

    for attempt in range(1, max_retries + 1):
        have = part.stat().st_size if part.exists() else 0
        if total and have >= total:
            break
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            with requests.get(spec["url"], headers=headers, stream=True,
                              timeout=TIMEOUT, allow_redirects=True) as r:
                if r.status_code not in (200, 206):
                    raise RuntimeError(f"HTTP {r.status_code}")
                mode = "ab" if have else "wb"
                with open(part, mode) as f:
                    for chunk in r.iter_content(CHUNK):
                        if chunk:
                            f.write(chunk)
                            have += len(chunk)
                            if total and have % (50 * CHUNK) < CHUNK:
                                pct = 100 * have / total
                                print(f"  {pct:5.1f}%  {have / 1e9:.2f}/{total / 1e9:.2f} GB",
                                      flush=True)
        except Exception as e:                                    # noqa: BLE001
            got = part.stat().st_size if part.exists() else 0
            print(f"  attempt {attempt}/{max_retries} interrupted at "
                  f"{got / 1e9:.2f} GB: {type(e).__name__}", flush=True)
            time.sleep(min(2 * attempt, 15))
            continue

    size = part.stat().st_size if part.exists() else 0
    if total and size >= total:
        part.rename(dest)
        print(f"\ncomplete: {dest}  ({size / 1e9:.2f} GB)")
        return True
    print(f"\nincomplete: {size / 1e9:.2f} of {total / 1e9:.2f} GB — re-run to resume")
    return False


def main() -> None:
    ap = argparse.ArgumentParser(description="download a GGUF model with resume")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--model", choices=list(MODELS), default="7b")
    args = ap.parse_args()
    if args.check:
        check()
        return
    ok = download(args.model)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
