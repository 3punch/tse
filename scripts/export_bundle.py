"""Export the bar store as ONE uploadable bundle, for putting on Drive.

The workspace holds 30+ parquet files, one per symbol. Uploading them one at a
time is hundreds of calls and gives you no way to tell whether a copy is
complete. This packs the whole store into a single zip plus a manifest that
records, per symbol, the row count, the date range and a SHA-256 of the file.
The manifest is the point: a bundle without it cannot be verified after a
transfer, and "I copied it" is not the same claim as "it matches".

    python scripts/export_bundle.py                 # write out/universe_bundle.zip
    python scripts/export_bundle.py --verify FILE   # check a bundle against its manifest

Deliberately no compression level games: parquet is already compressed, and a
slow zip buys nothing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
BARS_DIR = ROOT / "final_5min"
DEFAULT_OUT = ROOT / "out" / "universe_bundle.zip"
MANIFEST_NAME = "manifest.json"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def describe(path: Path) -> dict:
    """What the manifest says about one symbol's store.

    Row count and range are read from the file, not from a counter, because the
    whole purpose is to detect a mismatch later.
    """
    info = {"file": path.name, "bytes": path.stat().st_size,
            "sha256": _sha256(path)}
    try:
        df = pd.read_parquet(path, columns=["DateTime", "Symbol"])
        info["rows"] = int(len(df))
        if len(df):
            info["first"] = str(df["DateTime"].min())
            info["last"] = str(df["DateTime"].max())
        syms = sorted({str(s) for s in df["Symbol"].dropna().unique()})
        info["symbol_column"] = syms[:3]
    except Exception as exc:                                        # noqa: BLE001
        info["error"] = f"{type(exc).__name__}: {exc}"
    return info


def export(bars_dir: Path | str | None = None, out: Path | str | None = None,
           symbols: list[str] | None = None) -> dict:
    d = Path(bars_dir) if bars_dir else BARS_DIR
    dest = Path(out) if out else DEFAULT_OUT
    files = sorted(d.glob("*.parquet"))
    if symbols:
        wanted = set(symbols)
        files = [p for p in files if p.stem in wanted]
    if not files:
        raise FileNotFoundError(f"هیچ فایلی در {d} نیست")

    entries = {p.stem: describe(p) for p in files}
    manifest = {
        "kind": "tse_bar_store",
        "schema": ["DateTime", "Open", "High", "Low", "Close", "Volume",
                   "TradeCount", "Symbol"],
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "symbols": entries,
        "symbol_count": len(entries),
        "total_rows": sum(e.get("rows") or 0 for e in entries.values()),
    }

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))
        for p in files:
            zf.write(p, f"bars/{p.name}")
    tmp.replace(dest)
    return {"ok": True, "bundle": str(dest), "bytes": dest.stat().st_size,
            **{k: manifest[k] for k in ("symbol_count", "total_rows")},
            "manifest": manifest}


def verify(bundle: Path | str) -> dict:
    """Re-hash every file in a bundle and compare with its manifest."""
    path = Path(bundle)
    bad, missing, checked = [], [], 0
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        if MANIFEST_NAME not in names:
            return {"ok": False, "error": "manifest.json در بسته نیست"}
        manifest = json.loads(zf.read(MANIFEST_NAME))
        for sym, entry in manifest.get("symbols", {}).items():
            member = f"bars/{entry['file']}"
            if member not in names:
                missing.append(sym)
                continue
            h = hashlib.sha256(zf.read(member)).hexdigest()
            if h != entry.get("sha256"):
                bad.append(sym)
            checked += 1
    return {"ok": not bad and not missing, "checked": checked,
            "mismatched": bad, "missing": missing,
            "symbol_count": manifest.get("symbol_count")}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="بسته‌بندی انبار کندل‌ها برای آپلود")
    ap.add_argument("--bars-dir", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--symbols", nargs="*", default=None)
    ap.add_argument("--verify", default=None, metavar="BUNDLE",
                    help="فقط بررسی یک بستهٔ موجود")
    a = ap.parse_args(argv)

    if a.verify:
        res = verify(a.verify)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1

    res = export(a.bars_dir, a.out, a.symbols)
    m = res.pop("manifest")
    print(f"{res['symbol_count']} نماد · {res['total_rows']:,} ردیف · "
          f"{res['bytes']/1e6:.1f} مگابایت")
    print(f"  {res['bundle']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
