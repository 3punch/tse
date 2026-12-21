"""Incremental refresh of the 5-minute bar store, with a probe for the network.

The problem this solves
-----------------------
Every file in `final_5min/` is 15–81 days stale (audited 2026-12-09). The
existing path, `scripts/expand_universe.py`, can only *download a symbol from
scratch*: it fetches whole calendar years, skips a file only if a yearly raw
file already exists, and has no notion of "extend what I have". Re-running it
after a gap either re-downloads everything or silently does nothing.

This module adds the missing operation: **append only what is newer**, per
symbol, resumably, and without ever being able to corrupt a good file.

Why the network is behind a `fetcher` argument
----------------------------------------------
The sandbox that wrote this code cannot reach `cdn.tsetmc.com` (TLS reset).
Rather than ship an untested HTTP path and call it done, the HTTP client is a
pluggable callable and every piece of logic around it — incremental merge,
dedupe, atomic write, manifest, skip rules — is verified offline with fake
fetchers in `tests/test_refresh_bars.py`. `probe()` is the one function that
needs the real network, and it is meant to be run on the operator's machine:

    python scripts/refresh_bars.py --probe          # what works from here?
    python scripts/refresh_bars.py --dry-run        # what would be fetched?
    python scripts/refresh_bars.py --workers 6      # do it

Safety rules, each deliberate
-----------------------------
* **Atomic write.** New data goes to `<file>.tmp` and is `os.replace`d into
  place. A crash mid-write leaves the old file intact, never a truncated one.
* **Never shrink.** If the merged frame has fewer rows than the file already
  had, the write is refused and the symbol is reported as an error. A fetch that
  returns a short window must not be able to destroy history.
* **Never move the first bar forward.** If the fetched window does not overlap
  what is stored, the result is reported as a `gap_risk` and skipped unless
  `--allow-gap` is passed. Silently gluing two non-overlapping windows is how a
  hidden hole gets into a dataset.
* **Broken files are skipped, not "repaired".** `data_quality.audit_symbol`
  decides; a structurally broken file needs a rebuild decision from a human.
* **Manifest per run.** What was fetched, what was skipped, why, and the hash of
  every file written — so a later audit can prove what changed and when.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts import data_quality as dq                          # noqa: E402

BARS_DIR = ROOT / "final_5min"
MANIFEST_PATH = ROOT / "data" / "processed" / "refresh_manifest.json"

COLS = ["DateTime", "Open", "High", "Low", "Close", "Volume", "TradeCount", "Symbol"]


# --------------------------------------------------------------------------
# Fetchers
# --------------------------------------------------------------------------
# A fetcher takes (ins_code, symbol, start, end) and returns a DataFrame with at
# least DateTime and OHLCV, or an empty frame. It must not mutate anything.
Fetcher = Callable[[str, str, pd.Timestamp, pd.Timestamp], pd.DataFrame]


def _normalize(df: pd.DataFrame | None, symbol: str) -> pd.DataFrame:
    """Coerce a fetcher result into the store schema. Raises on missing columns."""
    if df is None or len(df) == 0:
        return pd.DataFrame(columns=COLS)
    out = df.copy()
    if isinstance(out.index, pd.DatetimeIndex):
        out = out.reset_index()
    if "DateTime" not in out.columns:
        cands = [c for c in out.columns
                 if str(c).lower() in {"datetime", "date_time", "date", "index"}]
        if not cands:
            raise ValueError(f"no DateTime column in {list(out.columns)}")
        out = out.rename(columns={cands[0]: "DateTime"})
    out["DateTime"] = pd.to_datetime(out["DateTime"], errors="coerce")
    out = out.dropna(subset=["DateTime"])
    missing = [c for c in ("Open", "High", "Low", "Close", "Volume") if c not in out.columns]
    if missing:
        raise ValueError(f"missing columns {missing}")
    if "TradeCount" not in out.columns:
        out["TradeCount"] = 0
    out["Symbol"] = symbol
    out = out[COLS].sort_values("DateTime")
    return out.drop_duplicates(subset=["DateTime"], keep="last")


# Tehran Stock Exchange trades Saturday (5) through Wednesday (2).
_TSE_WEEKDAYS = frozenset((5, 6, 0, 1, 2))


def _tse_days(start: pd.Timestamp, end: pd.Timestamp) -> list[pd.Timestamp]:
    return [d for d in pd.date_range(start.normalize(), end.normalize(), freq="D")
            if d.dayofweek in _TSE_WEEKDAYS]


def cdn_fetcher(*, timeout: float = 15.0) -> Fetcher:
    """CDN-backed fetcher.

    Uses `live.sources.tsetmc` where an endpoint is already verified in this
    repository, and the documented trade-history path for intraday. The intraday
    path is UNVERIFIED from the machine that wrote this file, which is exactly
    why `probe()` exists: run it before trusting a large refresh.
    """
    from live.sources import tsetmc

    def _intraday(ins_code: str, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
        """Trades between two dates, folded into 5-minute bars.

        `Trade/GetTradeHistory/{ins}/{dEven}/true` is the documented shape. It is
        fetched per session because the endpoint is day-scoped; a multi-day range
        therefore costs one request per session, which is acceptable for a daily
        incremental refresh and unacceptable for a multi-year backfill. Backfills
        stay on `algotik_tse` / `expand_universe.py`.
        """
        frames: list[pd.DataFrame] = []
        for day in _tse_days(start, end):
            d_even = int(day.strftime("%Y%m%d"))
            try:
                payload = tsetmc._get(f"Trade/GetTradeHistory/{ins_code}/{d_even}/true",
                                      timeout=timeout)
            except Exception:                                    # noqa: BLE001
                continue
            rows = payload.get("tradeHistory") or payload.get("trades") or []
            if not rows:
                continue
            frame = pd.DataFrame(rows)
            # TSETMC trade rows carry dEven=0; the requested URL date is the
            # real session date. Without this every row is dropped as NaT.
            if "dEven" not in frame.columns:
                frame["dEven"] = d_even
            else:
                frame["dEven"] = (pd.to_numeric(frame["dEven"], errors="coerce")
                                  .replace(0, d_even).fillna(d_even).astype("int64"))
            frames.append(frame)
        if not frames:
            return pd.DataFrame(columns=COLS)

        t = pd.concat(frames, ignore_index=True)
        # Field names in this payload: hEven (HHMMSS), pDrCotVal (price),
        # qTotTran5J (volume, in shares*... ) and tno. Unknown fields fall back
        # through the candidate lists rather than crashing the whole refresh.
        def pick(*names: str) -> pd.Series:
            for n in names:
                if n in t.columns:
                    return t[n]
            raise ValueError(f"none of {names} in {list(t.columns)}")

        price = pd.to_numeric(pick("pDrCotVal", "price", "pTran"), errors="coerce")
        vol = pd.to_numeric(pick("qTotTran5J", "volume", "qTitTran"), errors="coerce")
        # The payload uses pDrCotVal/qTotTran5J; the group-by below reads
        # canonical columns. Without this the refresh dies with KeyError price.
        t["price"] = price
        t["vol"] = vol
        h = pick("hEven", "time", "hTran")
        # hEven arrives either as HHMMSS (e.g. 93000) or as seconds-from-midnight
        # (e.g. 34200). TSE trading hours are 06:00..16:39, so valid HHMMSS is
        # >= 60000 with MM < 60 and SS < 60, whereas seconds-from-midnight is < 60000.
        h = pd.to_numeric(h, errors="coerce").fillna(0).astype("int64")
        is_hhmmss = (h >= 60000) & (((h // 100) % 100) < 60) & ((h % 100) < 60)
        hhmmss_secs = (h // 10000) * 3600 + ((h // 100) % 100) * 60 + (h % 100)
        secs = hhmmss_secs.where(is_hhmmss, h)
        t["_date"] = pd.to_datetime(t.get("dEven"), format="%Y%m%d", errors="coerce")
        t["_dt"] = t["_date"] + pd.to_timedelta(secs, unit="s")
        t = t.dropna(subset=["_dt", "price"]).sort_values("_dt")
        t["_bucket"] = t["_dt"].dt.floor("5min")

        g = t.groupby("_bucket")
        bars = pd.DataFrame({
            "DateTime": g["price"].first().index,
            "Open": g["price"].first().values,
            "High": g["price"].max().values,
            "Low": g["price"].min().values,
            "Close": g["price"].last().values,
            "Volume": g["vol"].sum(min_count=1).values,
            "TradeCount": g.size().values,
        })
        return bars

    def fetch(ins_code: str, symbol: str, start: pd.Timestamp,
              end: pd.Timestamp) -> pd.DataFrame:
        if not ins_code or not str(ins_code).isdigit():
            raise ValueError(f"invalid ins_code for {symbol}: {ins_code!r}")
        return _normalize(_intraday(ins_code, start, end), symbol)

    return fetch


def algotik_fetcher() -> Fetcher:
    """Fallback fetcher via `algotik_tse`, used when it is installed.

    Only for host-side use: the library routes through `old.tsetmc.com`, which is
    slow and intermittently down (measured in `live/sources/tsetmc.py`). Kept
    because it is the only path that can fill a multi-year hole in one call.
    """
    def fetch(ins_code: str, symbol: str, start: pd.Timestamp,
              end: pd.Timestamp) -> pd.DataFrame:
        import algotik_tse as att

        raw = att.get_intraday(symbol, interval="5min",
                               start=start.strftime("%Y-%m-%d"),
                               end=end.strftime("%Y-%m-%d"), progress=False)
        return _normalize(raw, symbol)

    return fetch


# --------------------------------------------------------------------------
# Probe
# --------------------------------------------------------------------------
PROBE_CASES = [
    ("ClosingPrice/GetClosingPriceInfo/{ins}", "quote", lambda d: bool(d.get("closingPriceInfo"))),
    ("ClosingPrice/GetClosingPriceDailyList/{ins}/10", "daily bars",
     lambda d: bool(d.get("closingPriceDaily"))),
    ("Trade/GetTradeHistory/{ins}/{today}/true", "intraday trades",
     lambda d: any(k in d for k in ("tradeHistory", "trades"))),
    ("Instrument/GetInstrumentInfo/{ins}", "instrument metadata",
     lambda d: bool(d.get("instrumentInfo"))),
]


def probe(ins_code: str, *, per_case: float = 12.0) -> dict[str, Any]:
    """Try every candidate endpoint once and report which answer.

    This is the function to run first on a machine where the network works: it
    turns "does the CDN serve intraday history?" from an assumption into a
    recorded fact, and the refresh path can then be chosen on evidence.
    """
    from live.sources import tsetmc

    today = datetime.now().strftime("%Y%m%d")
    results = []
    for path, label, check in PROBE_CASES:
        url = path.format(ins=ins_code, today=today)
        t0 = time.time()
        try:
            data = tsetmc._get(url, timeout=per_case, retries=1)
            ok = bool(check(data))
            results.append({"endpoint": path, "label": label, "ok": ok,
                            "ms": round((time.time() - t0) * 1000),
                            "keys": sorted(data)[:8] if isinstance(data, dict) else []})
        except Exception as e:                                   # noqa: BLE001
            results.append({"endpoint": path, "label": label, "ok": False,
                            "error": f"{type(e).__name__}: {e}",
                            "ms": round((time.time() - t0) * 1000)})
    ok_endpoints = [r["endpoint"] for r in results if r["ok"]]
    return {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "ins_code": ins_code,
        "reachable": bool(ok_endpoints),
        "endpoints": results,
        "recommended_source": ("cdn-intraday" if any("Trade/GetTradeHistory" in e
                                                     for e in ok_endpoints)
                               else "cdn-daily" if ok_endpoints else "none"),
    }


# --------------------------------------------------------------------------
# Plan + apply
# --------------------------------------------------------------------------
@dataclass
class RefreshPlan:
    symbol: str
    path: Path
    ins_code: str | None
    last: pd.Timestamp | None
    start: pd.Timestamp | None
    end: pd.Timestamp | None
    action: str = "fetch"            # fetch | skip
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol, "action": self.action, "reason": self.reason,
            "last": str(self.last.date()) if self.last is not None else None,
            "start": str(self.start.date()) if self.start is not None else None,
            "end": str(self.end.date()) if self.end is not None else None,
            "ins_code": self.ins_code,
        }


def _last_timestamp(path: Path) -> pd.Timestamp | None:
    try:
        col = pd.read_parquet(path, columns=["DateTime"])["DateTime"]
    except Exception:                                            # noqa: BLE001
        return None
    if len(col) == 0:
        return None
    ts = pd.to_datetime(col, errors="coerce").dropna()
    return ts.max() if len(ts) else None


def plan_refresh(symbols: Iterable[str], *, bars_dir: Path | str | None = None,
                 ins_codes: dict[str, str] | None = None,
                 reference: date | pd.Timestamp | None = None,
                 overlap_days: int = 3,
                 fetch_gap_days: int = 30,
                 skip_broken: bool = True,
                 quality_thresholds: dict | None = None) -> list[RefreshPlan]:
    """Decide, per symbol, whether a fetch is needed and over what window.

    `overlap_days` re-fetches a few sessions already held. That is intentional:
    the final partial session is often incomplete when it is first written, and
    a small overlap lets the merge correct it via `keep="last"` de-duplication
    instead of leaving a truncated last session in place forever.
    """
    d = Path(bars_dir) if bars_dir else BARS_DIR
    ref = pd.Timestamp(reference) if reference is not None else pd.Timestamp.today()
    ref = ref.normalize()
    codes = dict(ins_codes or {})
    plans: list[RefreshPlan] = []

    for sym in symbols:
        path = d / f"{sym}.parquet"
        last = _last_timestamp(path) if path.exists() else None
        ins = codes.get(sym)
        if not ins:
            plans.append(RefreshPlan(sym, path, None, last, None, None,
                                     "skip", "ins_code نامشخص"))
            continue
        if last is None:
            exists = path.exists()
            if exists and skip_broken:
                # The file is there but its dates cannot be read. That is a
                # broken file, not a missing one: fetching a window would append
                # to garbage. A human has to decide rebuild-or-drop.
                q = dq.audit_symbol(path, reference=ref,
                                   thresholds=quality_thresholds)
                plans.append(RefreshPlan(
                    sym, path, ins, None, None, None, "skip",
                    "داده خراب: " + "; ".join(q.integrity_reasons[:2] or ["خوانده نشد"])))
                continue
            plans.append(RefreshPlan(sym, path, ins, None,
                                     ref - timedelta(days=fetch_gap_days),
                                     ref, "fetch", "فایل نیست"))
            continue
        if skip_broken:
            q = dq.audit_symbol(path, reference=ref,
                                thresholds=quality_thresholds)
            if q.integrity == "broken":
                plans.append(RefreshPlan(sym, path, ins, last, None, None,
                                         "skip", "داده خراب: " + "; ".join(q.integrity_reasons[:2])))
                continue
        start = last.normalize() - timedelta(days=overlap_days)
        # Compare on session dates, not on the raw timestamp. A file whose last
        # bar is yesterday at 11:00 is only 13 hours old in absolute terms, and
        # `(ref - last).days` is then 0 — which silently treated yesterday's data
        # as today's and skipped the refresh entirely.
        if last.normalize() >= ref:
            plans.append(RefreshPlan(sym, path, ins, last, None, None,
                                     "skip", "به روز است"))
            continue
        plans.append(RefreshPlan(sym, path, ins, last, start, ref, "fetch", ""))
    return plans


@dataclass
class RefreshResult:
    symbol: str
    status: str                       # updated | unchanged | skipped | error
    fetched_rows: int = 0
    added_rows: int = 0
    rows_before: int = 0
    rows_after: int = 0
    new_last: str | None = None
    sha256: str | None = None
    detail: str = ""
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol, "status": self.status,
            "fetched_rows": self.fetched_rows,
            "added_rows": self.added_rows,
            "rows_before": self.rows_before, "rows_after": self.rows_after,
            "new_last": self.new_last, "sha256": self.sha256,
            "detail": self.detail, "warnings": self.warnings,
        }


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def merge_incremental(existing_path: Path, incoming: pd.DataFrame, *,
                      symbol: str, allow_gap: bool = False) -> tuple[pd.DataFrame, list[str]]:
    """Merge fetched bars into the stored frame. Returns (frame, warnings).

    Raises ValueError when the merge would destroy or corrupt history. Those
    refusals are the point of the function: a refresh that loses data is worse
    than a stale file.
    """
    warnings: list[str] = []
    old = pd.read_parquet(existing_path) if existing_path.exists() else pd.DataFrame(columns=COLS)
    before = len(old)
    # The guard below must allow de-duplication (that is a repair) while refusing
    # the loss of a distinct timestamp (that is data loss). So it is measured on
    # unique timestamps, not on row count.
    before_unique = (int(pd.to_datetime(old["DateTime"]).nunique())
                     if before else 0)

    if incoming is None or len(incoming) == 0:
        return old, warnings

    inc = _normalize(incoming, symbol)
    if len(old) and len(inc):
        old_last = pd.to_datetime(old["DateTime"]).max()
        inc_first = inc["DateTime"].min()
        if inc_first > old_last:
            msg = (f"پنجرهٔ دریافتی از {inc_first.date()} شروع می شود ولی دادهٔ موجود "
                   f"تا {old_last.date()} است — بدون همپوشانی")
            if not allow_gap:
                raise ValueError(msg + " (با --allow-gap اجازه بده)")
            warnings.append(msg + " — با --allow-gap پذیرفته شد؛ شکاف ممکن است")

    merged = pd.concat([old, inc], ignore_index=True) if before else inc
    merged["DateTime"] = pd.to_datetime(merged["DateTime"], errors="coerce")
    merged = merged.dropna(subset=["DateTime"]).sort_values("DateTime")
    merged = merged.drop_duplicates(subset=["DateTime"], keep="last")
    for c in COLS:
        if c not in merged.columns:
            merged[c] = symbol if c == "Symbol" else pd.NA
    merged["Symbol"] = symbol
    merged = merged[COLS]

    if len(merged) < before_unique:
        raise ValueError(f"ادغام داده را کم می کرد: {before_unique} → {len(merged)}")
    return merged, warnings


def _atomic_write(df: pd.DataFrame, path: Path) -> None:
    """Write via a sibling temp file and an atomic rename.

    A crash during `to_parquet` leaves `path` untouched; a crash during the
    rename leaves the temp file behind, which the next run overwrites. There is
    no window in which `path` is a partially written file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        df.to_parquet(tmp, engine="pyarrow", compression="zstd", index=False)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def apply_plan(plan: RefreshPlan, fetcher: Fetcher, *,
               dry_run: bool = False, allow_gap: bool = False) -> RefreshResult:
    """Fetch and merge one symbol."""
    res = RefreshResult(symbol=plan.symbol, status="skipped", detail=plan.reason)
    if plan.action != "fetch":
        return res
    assert plan.start is not None and plan.end is not None and plan.ins_code
    try:
        before_last = plan.last
        incoming = fetcher(plan.ins_code, plan.symbol, plan.start, plan.end)
        res.fetched_rows = 0 if incoming is None else len(incoming)
        if dry_run:
            res.status = "planned"
            res.detail = f"{res.fetched_rows} ردیف دریافت می شد"
            return res
        merged, warns = merge_incremental(plan.path, incoming, symbol=plan.symbol,
                                          allow_gap=allow_gap)
        res.warnings = warns
        res.rows_before = len(pd.read_parquet(plan.path)) if plan.path.exists() else 0
        if len(merged) == res.rows_before:
            res.status = "unchanged"
            res.rows_after = len(merged)
            res.new_last = str(pd.to_datetime(merged["DateTime"]).max())
            return res
        _atomic_write(merged, plan.path)
        res.status = "updated"
        res.rows_after = len(merged)
        res.added_rows = max(0, len(merged) - res.rows_before)
        res.new_last = str(pd.to_datetime(merged["DateTime"]).max())
        res.sha256 = _sha256(plan.path)
        if before_last is not None:
            res.detail = f"{before_last.date()} → {pd.Timestamp(res.new_last).date()}"
        return res
    except Exception as e:                                       # noqa: BLE001
        res.status = "error"
        res.detail = f"{type(e).__name__}: {e}"
        return res


def refresh(symbols: Iterable[str], *, bars_dir: Path | str | None = None,
            ins_codes: dict[str, str] | None = None,
            fetcher: Fetcher | None = None,
            workers: int = 4, reference: date | pd.Timestamp | None = None,
            dry_run: bool = False, allow_gap: bool = False,
            manifest_path: Path | str | None = None,
            quality_thresholds: dict | None = None,
            progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Plan and apply a refresh for the given symbols. Returns a run manifest."""
    d = Path(bars_dir) if bars_dir else BARS_DIR
    f = fetcher if fetcher is not None else cdn_fetcher()
    plans = plan_refresh(symbols, bars_dir=d, ins_codes=ins_codes,
                         reference=reference,
                         quality_thresholds=quality_thresholds)
    to_fetch = [p for p in plans if p.action == "fetch"]
    results: list[RefreshResult] = [
        RefreshResult(symbol=p.symbol, status="skipped", detail=p.reason)
        for p in plans if p.action != "fetch"
    ]

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(apply_plan, p, f, dry_run=dry_run,
                               allow_gap=allow_gap): p for p in to_fetch}
        for fut in as_completed(futures):
            r = fut.result()
            results.append(r)
            if progress:
                progress(f"{r.symbol:10s} {r.status:10s} {r.detail}")

    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1

    manifest = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "elapsed_s": round(time.time() - t0, 1),
        "dry_run": dry_run,
        "bars_dir": str(d),
        "reference_date": str(pd.Timestamp(reference).date()) if reference
                          else str(pd.Timestamp.today().date()),
        "source": getattr(f, "__name__", "custom-fetcher"),
        "summary": {"symbols": len(plans), "statuses": counts,
                    "rows_fetched": sum(r.fetched_rows for r in results),
                    "rows_added": sum(r.added_rows for r in results)},
        "plans": [p.to_dict() for p in plans],
        "results": sorted((r.to_dict() for r in results), key=lambda r: r["symbol"]),
    }
    if not dry_run and manifest_path is not False:
        out = Path(manifest_path) if manifest_path else MANIFEST_PATH
        out.parent.mkdir(parents=True, exist_ok=True)
        previous = []
        if out.exists():
            try:
                previous = json.loads(out.read_text(encoding="utf-8")).get("history", [])
            except (OSError, ValueError):
                previous = []
        # keep a short rolling history so "when was this last refreshed" is
        # answerable without re-reading every parquet file
        history = (previous + [{"generated_at": manifest["generated_at"],
                                "summary": manifest["summary"]}])[-30:]
        out.write_text(json.dumps({**manifest, "history": history},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Incrementally refresh the 5-minute bar store.")
    ap.add_argument("--symbols", nargs="*", default=None,
                    help="only these symbols (default: all files in the store)")
    ap.add_argument("--bars-dir", default=None)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--reference-date", default=None, help="YYYY-MM-DD")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--allow-gap", action="store_true",
                    help="accept a fetch window that does not overlap stored data")
    ap.add_argument("--source", choices=["cdn", "algotik"], default="cdn")
    ap.add_argument("--probe", action="store_true",
                    help="test the CDN endpoints and exit")
    ap.add_argument("--probe-ins-code", default=None,
                    help="insCode to probe (default: فولاد)")
    ap.add_argument("--min-sessions", type=int, default=None,
                    help="minimum sessions before a stored file counts as broken")
    ap.add_argument("--manifest", default=None)
    a = ap.parse_args(argv)

    if a.probe:
        from live.config import INS_CODES
        ins = a.probe_ins_code or INS_CODES.get("فولاد")
        if not ins:
            print("insCode لازم است: --probe-ins-code", file=sys.stderr)
            return 2
        out = probe(ins)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["reachable"] else 1

    from live.config import INS_CODES

    d = Path(a.bars_dir) if a.bars_dir else BARS_DIR
    symbols = a.symbols or [p.stem for p in sorted(d.glob("*.parquet"))]
    if not symbols:
        print(f"هیچ فایلی در {d} نیست", file=sys.stderr)
        return 2

    fetcher = cdn_fetcher() if a.source == "cdn" else algotik_fetcher()
    ref = pd.Timestamp(a.reference_date) if a.reference_date else None
    th = ({"min_sessions": a.min_sessions} if a.min_sessions is not None else None)
    m = refresh(symbols, bars_dir=d, ins_codes=INS_CODES, fetcher=fetcher,
                workers=a.workers, reference=ref, dry_run=a.dry_run,
                allow_gap=a.allow_gap, manifest_path=a.manifest,
                quality_thresholds=th,
                progress=lambda line: print("  " + line))
    s = m["summary"]
    print(f"\n{s['symbols']} نماد · {s['statuses']} · "
          f"{s['rows_fetched']:,} ردیف دریافتی · {s['rows_added']:,} ردیف افزوده · "
          f"{m['elapsed_s']}s")
    if a.dry_run:
        print("حالت dry-run: هیچ فایلی نوشته نشد.")
    errors = s["statuses"].get("error", 0)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
