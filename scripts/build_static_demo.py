"""Build a self-contained static demo page from the local read-only snapshot.

The generated ``demo_deploy/index.html`` embeds CSS, JS and the JSON snapshot
inline, so it works on Cloudflare Pages / GitHub Pages with **zero** backend
requests and no sharecode/subrequest dependency. Optionally refreshes from an
explicit ``?api=<base>`` endpoint when the operator wants live data.

Usage:
    python scripts/build_static_demo.py
    python scripts/build_static_demo.py --out demo_deploy/index.html
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# Match Docker Compose and kaggle_run.py: the live runtime DB is the source
# of truth, not the packaged data/processed snapshot.
os.environ.setdefault("TSE_DB_PATH", str(ROOT / "runtime_db" / "paper.db"))
STATIC = ROOT / "demo_deploy" / "static"
OUT_DIR = ROOT / "demo_deploy"
MAX_ASSET_BYTES = 25 * 1024 * 1024  # Cloudflare Pages free per-file limit


def _safe_json_for_script(data: dict) -> str:
    """Embed JSON inside a <script> tag without closing it or breaking JS."""
    return (json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            .replace("</", "<\\/")
            .replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029"))


def _kaggle_forecasts() -> list[dict]:
    """Read parsed LLM forecast rows produced by scripts/kaggle_run.py."""
    from live import forecast as FC

    db_path = Path(os.environ.get("TSE_DB_PATH", ROOT / "runtime_db" / "paper.db"))
    if not db_path.exists():
        return []
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT key, model, symbol, horizon, as_of, last_price, raw FROM kaggle_forecast"
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()

    out: list[dict] = []
    for r in rows:
        try:
            req = FC.validate_request({
                "symbol": r["symbol"], "horizon": r["horizon"] or 20,
                "scenarios": FC.default_scenarios(),
            })
            ctx = FC.symbol_context(r["symbol"])
            if (str(ctx["as_of"]) != str(r["as_of"]) or
                    abs(float(ctx["last_price"]) - float(r["last_price"] or 0)) > 0.01):
                # Price moved since the model ran: still show the text, flagged stale.
                ctx = {
                    "symbol": r["symbol"], "name": r["symbol"], "sector": "",
                    "as_of": r["as_of"], "last_price": float(r["last_price"] or 0),
                    "history": [], "_vol20": 0.02,
                }
                stale = True
            else:
                stale = False
            parsed = FC.parse_model_output(str(r["raw"]), ctx, req)
            out.append({
                "symbol": r["symbol"],
                "name": parsed.get("name") or r["symbol"],
                "model": r["model"],
                "as_of": r["as_of"],
                "last_price": r["last_price"],
                "horizon": req["horizon"],
                "expected_pct": parsed["expected_pct"],
                "base_drift_pct": parsed["base_drift_pct"],
                "confidence": parsed["confidence"],
                "narrative": parsed["narrative"],
                "invalidation": parsed["invalidation"],
                "stale": stale,
            })
        except Exception:  # noqa: BLE001 - one bad row must not fail the build
            continue
    out.sort(key=lambda x: str(x["as_of"]), reverse=True)
    return out


def build_snapshot() -> dict:
    from fastapi.responses import JSONResponse
    from live import demo_api

    res = demo_api.snapshot()
    assert isinstance(res, JSONResponse)
    data = json.loads(res.body.decode("utf-8"))
    data["forecasts"] = _kaggle_forecasts()
    return data


def inline_page(data: dict) -> str:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")

    # Strip third-party analytics and external subrequests so the page is
    # completely self-contained on any static host.
    lines = []
    for line in html.splitlines(keepends=True):
        s = line.strip()
        if "analytics.global.js" in s or s.startswith('<link rel="stylesheet" href="/style.css"'):
            continue
        if s in ('<script src="/config.js"></script>', '<script src="/app.js"></script>'):
            continue
        lines.append(line)
    html = "".join(lines)

    payload = _safe_json_for_script(data)
    injected = (
        "<style>\n" + css + "\n</style>\n"
        "<script>window.TSE_SNAPSHOT=" + payload + ";</script>\n"
        "<script>\n" + js + "\n</script>\n"
    )
    if "</body>" in html:
        html = html.replace("</body>", injected + "</body>", 1)
    else:
        html += injected
    return html


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT_DIR / "index.html"))
    ap.add_argument("--snapshot", default=str(OUT_DIR / "snapshot.json"))
    args = ap.parse_args()

    data = build_snapshot()
    page = inline_page(data)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")

    snap = Path(args.snapshot)
    snap.parent.mkdir(parents=True, exist_ok=True)
    snap.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    size = out.stat().st_size
    print(f"Built {out} ({size} bytes, {len(data.get('symbols', []))} symbols, "
          f"{len(data.get('news', []))} news, {len(data.get('forecasts', []))} AI forecasts)")
    if size > MAX_ASSET_BYTES:
        print("WARNING: single file exceeds Cloudflare Pages 25 MiB limit", file=sys.stderr)


if __name__ == "__main__":
    main()
