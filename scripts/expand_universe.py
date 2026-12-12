"""Download and merge 5-minute history for the expanded live universe.

The frozen research universe stays 20 names. This script only adds symbols to
the live watch/decision universe. Raw yearly files are kept so a failed year
can be resumed without re-downloading the others.

    python scripts/expand_universe.py --workers 4

Requires algotik_tse (host-side data preparation only, never inside the web
container). Outputs:

    data/raw/expanded_5min/<symbol>/<year>.parquet
    final_5min/<symbol>.parquet
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from live.config import NEW_SYMBOLS

RAW = ROOT / "data" / "raw" / "expanded_5min"
FINAL = ROOT / "final_5min"
MANIFEST = RAW / "manifest.json"
COLS = ["DateTime", "Open", "High", "Low", "Close", "Volume", "TradeCount", "Symbol"]
YEARS = [1400, 1401, 1402, 1403, 1404, 1405]


def _normalize(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame(columns=COLS)
    if isinstance(df.index, pd.DatetimeIndex):
        df = df.reset_index()
    if "DateTime" not in df.columns:
        candidates = [c for c in df.columns
                      if str(c).lower() in {"datetime", "date_time", "date"}]
        if not candidates:
            raise ValueError(f"DateTime column not found: {list(df.columns)}")
        df = df.rename(columns={candidates[0]: "DateTime"})
    df["DateTime"] = pd.to_datetime(df["DateTime"], errors="coerce")
    df = df.dropna(subset=["DateTime"])
    df["Symbol"] = symbol
    for c in COLS[:-1]:
        if c not in df.columns:
            raise ValueError(f"missing column {c}: {list(df.columns)}")
    df = df[COLS].sort_values("DateTime")
    # (a bare `len(df)` sat here: it filtered nothing, it only looked like it did)
    df = df.drop_duplicates(subset=["DateTime"], keep="last")
    return df


def download_one(symbol: str, year: int) -> dict:
    import algotik_tse as att

    out_dir = RAW / symbol
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{year}.parquet"
    # A file on disk is not proof the year is good. An empty or truncated
    # download used to be skipped forever, which is how a hole becomes permanent.
    # Re-fetch only when the stored year has no usable rows.
    if out.exists():
        try:
            have = pd.read_parquet(out)
            if have is not None and len(have) > 0:
                return {"symbol": symbol, "year": year, "status": "exists",
                        "rows": len(have),
                        "path": str(out.relative_to(ROOT))}
        except Exception:                                        # noqa: BLE001
            pass
        # unreadable or empty: fall through and re-download
    try:
        raw = att.get_intraday(symbol, interval="5min",
                               start=f"{year}-01-01", end=f"{year}-12-29",
                               progress=False)
        df = _normalize(raw, symbol)
        if df.empty:
            return {"symbol": symbol, "year": year, "status": "empty"}
        df.to_parquet(out, engine="pyarrow", compression="zstd", index=False)
        return {"symbol": symbol, "year": year, "status": "ok",
                "rows": len(df), "first": str(df["DateTime"].min()),
                "last": str(df["DateTime"].max()),
                "path": str(out.relative_to(ROOT))}
    except Exception as e:                                        # noqa: BLE001
        return {"symbol": symbol, "year": year, "status": "error",
                "error": f"{type(e).__name__}: {e}"}


def merge_one(symbol: str) -> dict:
    files = sorted((RAW / symbol).glob("*.parquet"))
    frames = []
    for f in files:
        d = pd.read_parquet(f)
        if not d.empty:
            frames.append(d)
    if not frames:
        return {"symbol": symbol, "status": "empty"}
    df = pd.concat(frames, ignore_index=True)
    df["DateTime"] = pd.to_datetime(df["DateTime"], errors="coerce")
    df = df.dropna(subset=["DateTime"]).sort_values("DateTime")
    before = len(df)
    df = df.drop_duplicates(subset=["DateTime"], keep="last")
    out = FINAL / f"{symbol}.parquet"
    df.to_parquet(out, engine="pyarrow", compression="zstd", index=False)
    return {"symbol": symbol, "status": "ok", "years": len(files),
            "rows": len(df), "duplicates": before - len(df),
            "first": str(df["DateTime"].min()), "last": str(df["DateTime"].max()),
            "path": str(out.relative_to(ROOT))}


def run(symbols: list[str], *, workers: int = 4,
        merge_only: bool = False) -> dict:
    """Fetch + merge `symbols`. Callable, so fetch_universe can delegate.

    Returns the manifest dict rather than only printing it, because the caller
    needs to know which symbols actually produced data — "the script exited 0"
    is not the same claim.
    """
    RAW.mkdir(parents=True, exist_ok=True)
    FINAL.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    results = []
    if not merge_only:
        jobs = [(s, y) for s in symbols for y in YEARS]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(download_one, s, y) for s, y in jobs]
            for i, f in enumerate(as_completed(futures), 1):
                r = f.result()
                results.append(r)
                print(f"[{i}/{len(jobs)}] {r['symbol']} {r['year']} "
                      f"{r['status']} {r.get('rows', '')}", flush=True)
    merged = [merge_one(s) for s in symbols]
    for m in merged:
        print("MERGE", json.dumps(m, ensure_ascii=False), flush=True)
    manifest = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "elapsed_s": round(time.time() - t0, 1),
                "downloads": results, "merged": merged}
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    return manifest


def main_for_symbols(symbols: list[str], *, workers: int = 4) -> dict:
    """Entry point for `fetch_universe.py fetch`."""
    return run(symbols, workers=workers)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--symbols", nargs="*", default=NEW_SYMBOLS)
    ap.add_argument("--merge-only", action="store_true")
    a = ap.parse_args()

    RAW.mkdir(parents=True, exist_ok=True)
    FINAL.mkdir(parents=True, exist_ok=True)

    m = run(a.symbols, workers=a.workers, merge_only=a.merge_only)
    print(f"DONE {m['elapsed_s']}s -> {MANIFEST}")


if __name__ == "__main__":
    main()
