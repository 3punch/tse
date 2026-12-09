"""Add symbols to the store from a batch file — the other half of grow-universe.

`refresh_bars.py` extends symbols that already exist. This adds ones that do
not, from a wide OHLCV frame, which is what you get when the history arrives as
one big file rather than one file per symbol:

    Date,Symbol,Open,High,Low,Close,Volume,TradeCount
    2024-05-01,فولاد,3100,3150,3090,3140,1200000,450

Two properties matter more than speed:

* **The store schema is fixed** (`DateTime,Open,High,Low,Close,Volume,
  TradeCount,Symbol`) because `live.bars`, `features_ta` and the screener all
  read it. A batch that cannot be coerced to it is reported, never guessed.
* **A failed symbol must not take the batch with it.** Each symbol is written
  atomically and independently, and the report says exactly which ones landed.

A symbol whose history overlaps an existing store is merged, not replaced —
the same refuse-to-shrink rule as `refresh_bars`, because a truncated refetch
is the most common way to lose years of data without noticing.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
BARS_DIR = ROOT / "final_5min"
COLS = ["DateTime", "Open", "High", "Low", "Close", "Volume", "TradeCount", "Symbol"]

# Accepted spellings, case-insensitive. Persian file headers exist in the wild,
# but guessing at them is worse than failing loudly with the accepted list.
ALIASES = {
    "datetime": "DateTime", "date_time": "DateTime", "date": "DateTime",
    "time": "DateTime", "timestamp": "DateTime", "dt": "DateTime",
    "open": "Open", "high": "High", "low": "Low", "close": "Close",
    "volume": "Volume", "vol": "Volume", "tradecount": "TradeCount",
    "trade_count": "TradeCount", "trades": "TradeCount", "count": "TradeCount",
    "symbol": "Symbol", "ticker": "Symbol", "inscode": "Symbol",
}


class BatchError(ValueError):
    """A batch that cannot be read at all — as opposed to one bad symbol."""


def _canonical_columns(df: pd.DataFrame) -> pd.DataFrame:
    rename = {}
    for c in df.columns:
        key = str(c).strip().lower().replace(" ", "")
        if key in ALIASES:
            rename[c] = ALIASES[key]
    out = df.rename(columns=rename)
    missing = [c for c in ("DateTime", "Open", "High", "Low", "Close", "Volume")
               if c not in out.columns]
    if missing:
        raise BatchError(
            f"ستون‌های لازم پیدا نشد: {missing}. ستون‌های پذیرفته‌شده: "
            f"DateTime/Date, Symbol, Open, High, Low, Close, Volume, TradeCount")
    if "Symbol" not in out.columns:
        raise BatchError("ستون Symbol لازم است (یا یک فایل برای هر نماد بدهید)")
    if "TradeCount" not in out.columns:
        # Not fatal: a missing count is a gap in detail, not a wrong price.
        out["TradeCount"] = 0
    return out


def read_batch(path: Path | str) -> pd.DataFrame:
    """Read a batch file into the canonical columns. Raises `BatchError`."""
    p = Path(path)
    if not p.exists():
        raise BatchError(f"فایل پیدا نشد: {p}")
    suffix = p.suffix.lower()
    try:
        if suffix in (".parquet", ".pq"):
            df = pd.read_parquet(p)
        elif suffix in (".csv", ".txt"):
            df = pd.read_csv(p)
        elif suffix in (".xlsx", ".xls"):
            df = pd.read_excel(p)
        elif suffix == ".json":
            df = pd.DataFrame(json.loads(p.read_text(encoding="utf-8")))
        else:
            raise BatchError(f"پسوند پشتیبانی نمی‌شود: {suffix}")
    except BatchError:
        raise
    except Exception as exc:                                        # noqa: BLE001
        raise BatchError(f"فایل خوانده نشد: {type(exc).__name__}: {exc}") from exc
    if df is None or len(df) == 0:
        raise BatchError("فایل خالی است")
    return _canonical_columns(df)


def clean_frame(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """Coerce one symbol's rows to the store schema.

    Deliberately strict about prices: a bar with a missing or non-positive
    price is dropped rather than forward-filled. Filling a price we never saw
    is how a chart grows a flat line through a month of no trading.
    """
    out = df.copy()
    out["DateTime"] = pd.to_datetime(out["DateTime"], errors="coerce")
    if getattr(out["DateTime"].dt, "tz", None) is not None:
        # The store is naive local time; a tz-aware column would silently
        # shift by the offset when compared with stored bars.
        out["DateTime"] = out["DateTime"].dt.tz_localize(None)
    for c in ("Open", "High", "Low", "Close", "Volume", "TradeCount"):
        out[c] = pd.to_numeric(out[c], errors="coerce")
    out = out.dropna(subset=["DateTime", "Close"])
    out = out[out["Close"] > 0]
    out = out.dropna(subset=["Open", "High", "Low"])
    out = out[out["High"] >= out["Low"]]
    out["Volume"] = out["Volume"].fillna(0).clip(lower=0)
    out["TradeCount"] = out["TradeCount"].fillna(0).clip(lower=0)
    for c in ("Open", "High", "Low", "Close", "Volume", "TradeCount"):
        out[c] = out[c].astype("int64")
    out["Symbol"] = symbol
    out = out[COLS].drop_duplicates(subset=["DateTime"], keep="last")
    return out.sort_values("DateTime").reset_index(drop=True)


def _atomic_write(df: pd.DataFrame, path: Path) -> None:
    """Write then replace, so a crash mid-write cannot leave a half store."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".parquet.tmp")
    os.close(fd)
    try:
        df.to_parquet(tmp, index=False)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@dataclass
class ImportReport:
    added: list[str] = field(default_factory=list)
    merged: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    skipped: dict[str, str] = field(default_factory=dict)
    rows_written: int = 0

    def to_dict(self) -> dict:
        return {
            "ok": not self.failed,
            "added": self.added,
            "merged": self.merged,
            "failed": self.failed,
            "skipped": self.skipped,
            "rows_written": self.rows_written,
            "added_count": len(self.added),
            "merged_count": len(self.merged),
            "failed_count": len(self.failed),
        }


def import_frame(df: pd.DataFrame, *, bars_dir: Path | str | None = None,
                 symbols: Iterable[str] | None = None,
                 dry_run: bool = False,
                 min_rows: int = 1) -> ImportReport:
    """Split a batch by symbol and write one store per symbol.

    Refuses to shrink an existing store: if the incoming history would leave
    the symbol with fewer rows than it already has, that symbol is reported as
    failed and the existing file is left untouched.
    """
    d = Path(bars_dir) if bars_dir else BARS_DIR
    report = ImportReport()
    wanted = set(symbols) if symbols else None
    # Accept a raw frame as well as a canonical one: callers reach for this
    # function directly (and the column names in a raw export are never
    # guaranteed), so normalising here beats a KeyError from deep inside.
    if "DateTime" not in df.columns or "Symbol" not in df.columns:
        try:
            df = _canonical_columns(df)
        except BatchError as exc:
            report.failed["*"] = str(exc)
            return report
    try:
        groups = df.groupby("Symbol", sort=True)
    except KeyError:
        report.failed["*"] = "ستون Symbol وجود ندارد"
        return report

    for symbol, group in groups:
        sym = str(symbol).strip()
        if not sym:
            report.skipped["<empty>"] = "نماد خالی"
            continue
        if wanted is not None and sym not in wanted:
            continue
        try:
            clean = clean_frame(group, sym)
            if len(clean) < min_rows:
                report.skipped[sym] = f"فقط {len(clean)} کندل سالم (حداقل {min_rows})"
                continue
            path = d / f"{sym}.parquet"
            existing = None
            if path.exists():
                try:
                    existing = pd.read_parquet(path)
                except Exception as exc:                            # noqa: BLE001
                    # An unreadable store is not a reason to overwrite it.
                    report.failed[sym] = f"انبار موجود خوانده نشد: {type(exc).__name__}"
                    continue
            if existing is not None and len(existing) > 0:
                merged = (pd.concat([existing[COLS], clean], ignore_index=True)
                          .drop_duplicates(subset=["DateTime"], keep="last")
                          .sort_values("DateTime"))
                if len(merged) < len(existing):
                    report.failed[sym] = (
                        f"ادغام انبار را کوچک می‌کرد ({len(existing)} → {len(merged)})")
                    continue
                final, kind = merged, "merged"
            else:
                final, kind = clean, "added"
            if not dry_run:
                _atomic_write(final, path)
            (report.merged if kind == "merged" else report.added).append(sym)
            report.rows_written += len(clean)
        except Exception as exc:                                    # noqa: BLE001
            report.failed[sym] = f"{type(exc).__name__}: {exc}"
    return report


def main(argv: list[str] | None = None) -> int:
    """CLI: `python scripts/import_bars.py <file> [--dry-run]`.

    Prints a Persian report. Exit code 1 when any symbol failed, so a batch can
    be re-run by a scheduler and its failure noticed.
    """
    import argparse
    import sys

    ap = argparse.ArgumentParser(
        description="افزودن نمادها به انبار از یک فایل دسته‌ای")
    ap.add_argument("file", nargs="?", default=None,
                    help="CSV / Parquet / Excel / JSON با ستون Symbol")
    ap.add_argument("--bars-dir", default=None)
    ap.add_argument("--symbols", nargs="*", default=None,
                    help="فقط این نمادها")
    ap.add_argument("--dry-run", action="store_true",
                    help="هیچ فایلی نوشته نشود")
    ap.add_argument("--min-rows", type=int, default=1,
                    help="کمترین تعداد کندل سالم برای پذیرش یک نماد")
    ap.add_argument("--json", action="store_true", help="گزارش به شکل JSON")
    a = ap.parse_args(argv)

    if not a.file:
        ap.print_help()
        return 2
    try:
        df = read_batch(a.file)
    except BatchError as exc:
        print(f"خطا: {exc}", file=sys.stderr)
        return 2

    rep = import_frame(df, bars_dir=a.bars_dir, symbols=a.symbols,
                       dry_run=a.dry_run, min_rows=a.min_rows)
    if a.json:
        print(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"{len(df.groupby('Symbol'))} نماد در فایل · "
              f"{rep.rows_written:,} ردیف سالم")
        if rep.added:
            print(f"  افزوده ({len(rep.added)}): {'، '.join(rep.added)}")
        if rep.merged:
            print(f"  ادغام‌شده ({len(rep.merged)}): {'، '.join(rep.merged)}")
        if rep.skipped:
            print(f"  رد‌شده ({len(rep.skipped)}):")
            for k, v in rep.skipped.items():
                print(f"    {k}: {v}")
        if rep.failed:
            print(f"  ناموفق ({len(rep.failed)}):")
            for k, v in rep.failed.items():
                print(f"    {k}: {v}")
        if a.dry_run:
            print("حالت dry-run: هیچ فایلی نوشته نشد.")
    return 1 if rep.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
