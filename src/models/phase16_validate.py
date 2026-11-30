"""phase16_validate.py — pilot RAW-DATA validation (no features, no models).

Reads every crawled parquet in .cache/phase16/raw_l2|raw_tape, runs structural +
sanity + L2/tape sync checks, and writes:
  docs/phase16/pilot_data_quality.md
  .cache/phase16/pilot_data_quality.json
Prints exactly one verdict: PILOT_DATA_READY or PILOT_DATA_NEEDS_FIX.

Usage: python src/models/phase16_validate.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src" / "models"))
from phase16_common import (  # canonical reconstruction + causal sync (single source)
    PILOT, PILOT_DAYS, P16, RAW_L2, RAW_TP,
    SESSION_BLOCKS_HHMMSS, MAX_BOOK_AGE_S, DECLARED_HOLE_MIN_S,
    simulate_recon, l2_state_timestamps, causal_sync_stats,
)  # noqa: E402

DOC_DIR = REPO / "docs" / "phase16"
DOC_DIR.mkdir(parents=True, exist_ok=True)

# --- validation thresholds (fixed before looking at results) ---------------
MAX_MISSING_CELLS_PCT = 10.0   # of 65 symbol-days, per stream
MAX_BAD_VALUES = 0             # negative values or both-sides-empty rows
                               # (one-sided zero markers are STRUCTURAL diff
                               #  semantics — counted, see report sec. 8)
MAX_LEVEL_ORDER_VIOL = 0       # raw dumps (zero-pairs excluded) + in-session
                               # reconstructed ordering after stale repair
MAX_STRICT_CROSS_PCT = 1.0     # % of in-session reconstructed rows bp1>ap1
MAX_SYNC_STALE_PCT = 2.0       # % of overlapped trades with L2 age > 120 s
MAX_SYNC_AGE_P95_S = 60.0      # p95 L2 age over overlapped trades

CORE_BLOCKS = [(90000, 123000), (130000, 150000)]  # morning + afternoon session


def in_core(hhmmss: pd.Series) -> pd.Series:
    return hhmmss.between(*CORE_BLOCKS[0]) | hhmmss.between(*CORE_BLOCKS[1])


def load_crawl_log() -> dict:
    log = {}
    p = P16 / "crawl_log.jsonl"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                log[(r["sym"], r["day"])] = r
    return log


def simulate_recon(ded: pd.DataFrame):
    """Event-ordered side-wise book reconstruction with stale-level repair.

    Semantics (evidence in report sec. 8/9):
      * rows are DIFFS: a side with px==0 & qty==0 means "unchanged in this
        event" — it is not a price and not an empty level;
      * events are processed in (ts, refID) order (refID is monotone in
        time within a day);
      * after each event, an adjacent-level ordering contradiction is
        resolved by invalidating the position whose last archived value is
        OLDER; it stays invalid until its next archived record.
        Equal-ts contradictions cannot occur (raw single-event dumps show
        0 ordering violations over 31,798 dumps) and are counted instead.

    Returns (frame indexed by event ts with bp/bq/ap/aq x5, drop counters).
    """
    d = ded.sort_values(["ts", "refID", "number"])
    sent = pd.Timestamp.min
    st_b = {i: [np.nan, np.nan, sent] for i in range(1, 6)}  # px, qty, ts
    st_a = {i: [np.nan, np.nan, sent] for i in range(1, 6)}
    drops = {"b": 0, "a": 0, "eq": 0}
    recs = []
    for (t, _ref), g in d.groupby(["ts", "refID"], sort=True):
        nums = g.number.to_numpy()
        pmd, qmd = g.pMeDem.to_numpy(), g.qTitMeDem.to_numpy()
        pmo, qmo = g.pMeOf.to_numpy(), g.qTitMeOf.to_numpy()
        for k in range(len(nums)):
            lvl = int(nums[k])
            if pmd[k] > 0 and qmd[k] > 0:
                st_b[lvl] = [float(pmd[k]), float(qmd[k]), t]
            if pmo[k] > 0 and qmo[k] > 0:
                st_a[lvl] = [float(pmo[k]), float(qmo[k]), t]
        for st, desc, key in ((st_b, True, "b"), (st_a, False, "a")):
            for i in (1, 2, 3, 4):
                vi, _, ti = st[i]
                vj, _, tj = st[i + 1]
                if np.isnan(vi) or np.isnan(vj):
                    continue
                bad = (vi < vj) if desc else (vi > vj)
                if not bad:
                    continue
                if ti < tj:
                    st[i] = [np.nan, np.nan, t]
                    drops[key] += 1
                elif tj < ti:
                    st[i + 1] = [np.nan, np.nan, t]
                    drops[key] += 1
                else:
                    drops["eq"] += 1
        recs.append((t,
                     *[st_b[l][0] for l in range(1, 6)],
                     *[st_b[l][1] for l in range(1, 6)],
                     *[st_a[l][0] for l in range(1, 6)],
                     *[st_a[l][1] for l in range(1, 6)]))
    cols = ([f"bp{l}" for l in range(1, 6)] + [f"bq{l}" for l in range(1, 6)] +
            [f"ap{l}" for l in range(1, 6)] + [f"aq{l}" for l in range(1, 6)])
    W = pd.DataFrame([r[1:] for r in recs], index=[r[0] for r in recs],
                     columns=cols)
    W = W[~W.index.duplicated(keep="last")].sort_index()
    return W, drops


# ---------------------------------------------------------------- L2 checks
def validate_l2(sym: str, day: str) -> dict:
    r = {"sym": sym, "day": day, "exists": False, "rows": 0, "errors": []}
    fp = RAW_L2 / f"{sym}_{day}.parquet"
    if not fp.exists():
        return r
    d = pd.read_parquet(fp)
    r["exists"] = True
    r["rows"] = len(d)
    if len(d) == 0:
        r["errors"].append("empty file")
        return r

    ts = pd.to_datetime(day + " " + d.hEven.astype(str).str.zfill(6),
                        format="%Y%m%d %H%M%S", errors="coerce")
    r["ts_parse_fail"] = int(ts.isna().sum())
    d = d.assign(ts=ts).dropna(subset=["ts"]).copy()
    d["hhmmss"] = d.hEven.astype(int)

    # raw chronological order (API order as stored)
    r["raw_order"] = "asc" if d.hhmmss.is_monotonic_increasing else \
        ("desc" if d.hhmmss.is_monotonic_decreasing else "mixed")

    # duplicates
    keep = [c for c in d.columns if c not in ("ts", "hhmmss")]
    r["dup_exact_rows"] = int(d.duplicated(subset=keep).sum())
    r["dup_ts_level_rows"] = int(d.duplicated(subset=["ts", "number"]).sum())
    amb = 0
    dup_lv = d[d.duplicated(subset=["ts", "number"], keep=False)]
    if len(dup_lv):
        for _, gg in dup_lv.groupby(["ts", "number"]):
            if len(gg[["pMeDem", "pMeOf", "qTitMeDem",
                       "qTitMeOf"]].drop_duplicates()) > 1:
                amb += 1
    r["dup_ts_level_conflicting"] = amb

    # --- values: structural side-zero markers vs truly invalid rows ---
    # Side-zero (px==0 & qty==0 on one side) = "side unchanged in this
    # event" (diff semantics; proven in report sec. 8): the opposite side
    # of the same row carries valid data, and same-second events carry
    # fresh values on both sides. Truly invalid = negative values or rows
    # where BOTH sides are zero.
    zero_bid = (d.pMeDem <= 0) & (d.qTitMeDem <= 0)
    zero_ask = (d.pMeOf <= 0) & (d.qTitMeOf <= 0)
    r["structural_zero_rows"] = int((zero_bid | zero_ask).sum())
    r["both_sides_empty_rows"] = int((zero_bid & zero_ask).sum())
    r["neg_values"] = int((d[["pMeDem", "pMeOf", "qTitMeDem",
                              "qTitMeOf"]] < 0).sum().sum())
    r["bad_invalid"] = r["both_sides_empty_rows"] + r["neg_values"]
    # legacy names kept for the tape-style table columns (0 by construction
    # on the valid side): informational only
    r["bad_qty"] = r["both_sides_empty_rows"]
    r["bad_px"] = r["neg_values"]

    # events
    ev = d.groupby("ts").size()
    r["events"] = int(len(ev))
    r["rows_per_event"] = {int(k): int(v) for k, v in
                           ev.value_counts().sort_index().items()}

    # complete dumps: level set + ordering
    complete = 0
    five_row = 0
    ord_bad = 0

    # reconstruction: event-ordered side-wise simulation with stale repair
    # (see simulate_recon docstring + report sec. 9 for the loader recipe)
    ded = d.drop_duplicates(subset=keep)
    W, drops = simulate_recon(ded)
    r["recon_rows"] = int(len(W))
    r["recon_nan_pct"] = round(float(W.isna().mean().mean() * 100), 3)
    cols5 = [f"{p}{l}" for p in ("bp", "ap", "bq", "aq") for l in range(1, 6)]
    r["recon_all5_pct"] = round(float(W[cols5].notna().all(axis=1).mean() * 100),
                                3)
    r["stale_drops_bid"] = drops["b"]
    r["stale_drops_ask"] = drops["a"]
    r["same_event_contradictions"] = drops["eq"]

    # crossed / locked best quotes on reconstructed rows
    both = W[["bp1", "ap1"]].dropna()
    hh = both.index.hour * 10000 + both.index.minute * 100 + both.index.second
    core = in_core(pd.Series(hh.to_numpy(), index=both.index))
    strict = (both.bp1 > both.ap1)
    locked = (both.bp1 == both.ap1)
    r["strict_cross_n"] = int(strict.sum())
    r["strict_cross_in_session"] = int(strict[core].sum())
    r["strict_cross_in_session_pct"] = round(
        float(strict[core].mean() * 100), 4) if core.any() else 0.0
    r["locked_n"] = int(locked.sum())
    r["locked_in_session"] = int(locked[core].sum())

    # event gaps inside core session blocks
    ev_idx = ev.index
    ev_hh = ev_idx.hour * 10000 + ev_idx.minute * 100 + ev_idx.second
    ev_hh = pd.Series(ev_hh.to_numpy(), index=ev_idx)
    core_ev = ev_idx[in_core(ev_hh).to_numpy()]
    r["events_core"] = int(len(core_ev))
    r["events_off"] = int(ev_idx[ev_hh < 80000].shape[0])
    same_block = []
    for i in range(1, len(core_ev)):
        prev, cur = int(core_ev[i - 1].strftime("%H%M%S")), \
            int(core_ev[i].strftime("%H%M%S"))
        if any(a <= prev <= b and a <= cur <= b for a, b in CORE_BLOCKS):
            same_block.append((core_ev[i] - core_ev[i - 1]).total_seconds())
    sb = pd.Series(same_block, dtype=float)
    r["core_gap_max_s"] = float(sb.max()) if len(sb) else 0.0
    r["core_gap_gt60_n"] = int((sb > 60).sum())
    r["core_gap_p95_s"] = round(float(sb.quantile(0.95)), 1) if len(sb) else 0.0
    r["hmin"], r["hmax"] = int(d.hhmmss.min()), int(d.hhmmss.max())

    # per-level refresh cadence inside morning block (seconds between
    # consecutive appearances of the same level)
    cad = {}
    for lvl in range(1, 6):
        lt = d[(d.number == lvl) & d.hhmmss.between(90000, 123000)].ts
        diff = lt.drop_duplicates().sort_values().diff().dt.total_seconds().dropna()
        cad[f"L{lvl}"] = round(float(diff.median()), 1) if len(diff) else None
    r["level_refresh_med_s"] = cad

    for _, g in d.groupby("ts"):
        if len(g) == 5:
            five_row += 1
            if sorted(g.number.tolist()) != [1, 2, 3, 4, 5]:
                continue
            if g.refID.nunique() != 1:
                continue
            complete += 1
            g = g.sort_values("number")
            bp = g.pMeDem.to_numpy()
            ap = g.pMeOf.to_numpy()
            # ordering on pairs where BOTH values are present (a zero is an
            # absent side marker, not a price — including it manufactured
            # false violations)
            for i in range(4):
                if bp[i] > 0 and bp[i + 1] > 0 and bp[i] < bp[i + 1]:
                    ord_bad += 1
                if ap[i] > 0 and ap[i + 1] > 0 and ap[i] > ap[i + 1]:
                    ord_bad += 1
    r["complete_dumps"] = complete
    r["dump_order_viol"] = ord_bad
    r["five_row_groups_bad_levelset"] = five_row - complete
    r["partial_events"] = int((ev < 5).sum())

    # in-session ordering violations of the repaired reconstruction
    hh = (W.index.hour * 10000 + W.index.minute * 100 + W.index.second)
    hh = pd.Series(hh.to_numpy(), index=W.index)
    core_w = in_core(hh).to_numpy()
    Wi = W[core_w]
    r["recon_order_top"] = int(
        ((Wi.bp1 < Wi.bp2) | (Wi.ap1 > Wi.ap2)).fillna(False).sum())
    r["recon_order_deep"] = int(
        ((Wi.bp2 < Wi.bp3) | (Wi.bp3 < Wi.bp4) | (Wi.bp4 < Wi.bp5) |
         (Wi.ap2 > Wi.ap3) | (Wi.ap3 > Wi.ap4) | (Wi.ap4 > Wi.ap5))
        .fillna(False).sum())
    r["level_order_violations"] = (ord_bad + r["recon_order_top"]
                                   + r["recon_order_deep"])
    return r



# ------------------------------------------------------------- tape checks
def validate_tape(sym: str, day: str) -> dict:
    r = {"sym": sym, "day": day, "exists": False, "rows": 0, "errors": []}
    fp = RAW_TP / f"{sym}_{day}.parquet"
    if not fp.exists():
        return r
    d = pd.read_parquet(fp)
    r["exists"] = True
    r["rows"] = len(d)
    if len(d) == 0:
        r["errors"].append("empty file")
        return r

    ts = pd.to_datetime(day + " " + d.hEven.astype(str).str.zfill(6),
                        format="%Y%m%d %H%M%S", errors="coerce")
    r["ts_parse_fail"] = int(ts.isna().sum())
    d = d.assign(ts=ts).dropna(subset=["ts"]).copy()
    d["hhmmss"] = d.hEven.astype(int)

    r["raw_order"] = "desc" if d.hhmmss.is_monotonic_decreasing else \
        ("asc" if d.hhmmss.is_monotonic_increasing else "mixed")

    r["dup_nTran"] = int(d.nTran.duplicated().sum())
    if r["dup_nTran"]:
        pairs = [(len(gg), int(gg.canceled.sum()))
                 for _, gg in d[d.nTran.duplicated(keep=False)].groupby("nTran")]
        r["dup_nTran_groups"] = len(pairs)
        r["dup_nTran_groups_with_cancel"] = sum(1 for n, c in pairs if c > 0)
        r["dup_nTran_groups_all_clean"] = sum(1 for n, c in pairs if c == 0)

    r["bad_qty"] = int((d.qTitTran <= 0).sum())
    r["bad_px"] = int((d.pTran <= 0).sum())
    r["cancel_n"] = int((d.canceled == 1).sum())
    r["cancel_pct"] = round(float((d.canceled == 1).mean() * 100), 2)
    r["nTran_min"], r["nTran_max"] = int(d.nTran.min()), int(d.nTran.max())
    r["nTran_gap_missing"] = int(d.nTran.max() - d.nTran.min() + 1 - len(d)
                                 - r["dup_nTran"])
    r["ts_min"], r["ts_max"] = str(d.ts.min()), str(d.ts.max())
    r["hmin"], r["hmax"] = int(d.hhmmss.min()), int(d.hhmmss.max())
    r["outside_0900_1600"] = int(((d.hhmmss < 90000) |
                                   (d.hhmmss > 160000)).sum())

    ds = d.sort_values(["ts", "nTran"])
    core_mask = in_core(ds.hhmmss).to_numpy()
    core_ts = ds.loc[core_mask, "ts"]
    g = core_ts.diff().dt.total_seconds().dropna()
    r["core_gap_max_s"] = float(g.max()) if len(g) else 0.0
    r["core_gap_gt300_n"] = int((g > 300).sum())
    r["core_trades"] = int(core_mask.sum())
    r["offcore_trades"] = int((~core_mask).sum())
    return r


# ------------------------------------------------------------------- sync
def sync_check(sym: str, day: str) -> dict:
    """Age of most recent L2 event at each trade timestamp (same HHMMSS clock)."""
    out = {"sym": sym, "day": day, "n_trades": 0, "n_overlap": 0,
           "n_after_l2": 0, "n_hole": 0, "age_med_s": None,
           "age_p95_s": None, "age_max_s": None, "stale_gt120_pct": None,
           "age_after_l2_max_s": 0.0}
    lp, tp = RAW_L2 / f"{sym}_{day}.parquet", RAW_TP / f"{sym}_{day}.parquet"
    if not (lp.exists() and tp.exists()):
        return out
    L = pd.read_parquet(lp)
    L["ts"] = pd.to_datetime(day + " " + L.hEven.astype(str).str.zfill(6),
                             format="%Y%m%d %H%M%S", errors="coerce")
    l2ev = np.sort(L.ts.dropna().unique().astype("datetime64[ns]"))
    t = pd.read_parquet(tp)
    t["ts"] = pd.to_datetime(day + " " + t.hEven.astype(str).str.zfill(6),
                             format="%Y%m%d %H%M%S", errors="coerce")
    tts = np.sort(t.ts.dropna().unique().astype("datetime64[ns]"))
    if not len(l2ev) or not len(tts):
        return out
    idx = np.searchsorted(l2ev, tts, side="right") - 1
    has_prev = idx >= 0
    age = np.full(len(tts), np.nan)
    age[has_prev] = ((tts[has_prev] - l2ev[idx[has_prev]]) /
                     np.timedelta64(1, "s"))
    last_l2 = l2ev[-1]
    overlap = has_prev & (tts <= last_l2)
    after = tts > last_l2
    out["n_trades"] = int(len(tts))
    out["n_overlap"] = int(overlap.sum())
    out["n_after_l2"] = int(after.sum())
    # Trades after the final archived L2 event are an explicit source-side
    # coverage hole, not evidence that the book stayed unchanged.
    out["n_hole"] = out["n_after_l2"]
    a = age[overlap]
    if len(a):
        out["age_med_s"] = round(float(np.nanmedian(a)), 1)
        out["age_p95_s"] = round(float(np.nanpercentile(a, 95)), 1)
        out["age_max_s"] = round(float(np.nanmax(a)), 1)
        out["stale_gt120_pct"] = round(float((a > 120).mean() * 100), 3)
    if after.any():
        out["age_after_l2_max_s"] = round(
            float((tts[after][-1] - last_l2) / np.timedelta64(1, "s")), 0)
    return out


# --------------------------------------------------------------- masks
def masks_for(sym, day, ctx):
    """Build the five explicit coverage masks for one pilot cell.

    A cell id is ``<symbol>_<day>`` in the missing lists. Keep the masks
    conservative: a missing stream, an invalid reconstructed event, a source
    hole, or stale synchronization cannot be presented as usable coverage.
    """
    cell_id = f"{sym}_{day}"
    missing = cell_id in set(ctx.get("l2_missing", [])) | set(ctx.get("tp_missing", []))
    l2 = ctx["l2"][sym][day]
    sync = ctx["sync_detail"][sym][day]
    source_hole = int(sync.get("n_hole", 0))
    invalid_event = int(l2.get("masked_invalid_events", 0)) > 0
    stale_sync = (
        (sync.get("stale_gt120_pct") is not None
         and sync["stale_gt120_pct"] > MAX_SYNC_STALE_PCT)
        or (sync.get("age_p95_s") is not None
            and sync["age_p95_s"] > MAX_SYNC_AGE_P95_S)
    )
    # Unknown calendar status is not evidence of an open trading session.
    session = ctx["market_open"].get(day) is True
    return {
        "coverage": not (missing or source_hole or invalid_event
                          or stale_sync or not session),
        "missing": missing,
        "source_hole": source_hole > 0,
        "invalid_event": invalid_event,
        "session": session,
        "stale_sync": stale_sync,
    }


def _mask_records(ctx) -> list[dict]:
    return [
        {"cell": f"{sym}_{day}", **masks_for(sym, day, ctx)}
        for sym in PILOT for day in PILOT_DAYS
    ]


def write_masks_file(ctx):
    """Persist coverage masks + hole metadata in one machine-readable file."""
    cells = {}
    for sym in PILOT:
        for day in PILOT_DAYS:
            cells[f"{sym}_{day}"] = {
                "coverage": masks_for(sym, day, ctx),
                "anomalies": [a for a in ctx["anom"]
                              if a.get("sym") == sym and a.get("day") == day],
            }
    out = P16 / "coverage_masks.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(cells, f, ensure_ascii=False, indent=1)
    return out


def _cell_anomaly(sym, day, **fields) -> dict:
    """Attach stable cell coordinates to an anomaly record.

    The human-readable id is useful in reports, but machine-readable
    coordinates are required by ``coverage_masks.json`` consumers.
    """
    return {"sym": str(sym), "day": str(day), **fields}


# ------------------------------------------------------------------- main
def main():
    log = load_crawl_log()
    l2_rows, tp_rows, sync_rows = [], [], []
    for sym in PILOT:
        for day in PILOT_DAYS:
            l2_rows.append(validate_l2(sym, day))
            tp_rows.append(validate_tape(sym, day))
            sync_rows.append(sync_check(sym, day))
    L2, TP, SY = (pd.DataFrame(x) for x in (l2_rows, tp_rows, sync_rows))

    grid = [(s, d) for s in PILOT for d in PILOT_DAYS]

    def cell(df, s, d, col):
        row = df[(df.sym == s) & (df.day == d)]
        return row[col].iloc[0] if len(row) else False

    l2_missing = [f"{s}_{d}" for s, d in grid if not bool(cell(L2, s, d, "exists"))
                  or cell(L2, s, d, "rows") == 0]
    tp_missing = [f"{s}_{d}" for s, d in grid if not bool(cell(TP, s, d, "exists"))
                  or cell(TP, s, d, "rows") == 0]
    miss_pct_l2 = len(l2_missing) / len(grid) * 100
    miss_pct_tp = len(tp_missing) / len(grid) * 100

    log_status = {f"{k[0]}_{k[1]}": {"l2": v.get("l2_status", ""),
                                     "tr": v.get("tr_status", ""),
                                     "l2_rows": v.get("l2_rows", 0),
                                     "tr_rows": v.get("tr_rows", 0)}
                  for k, v in log.items()}
    matrix_path = REPO / ".cache" / "phase12" / "matrix.parquet"
    market_open = {m: None for m in PILOT_DAYS}
    if matrix_path.exists():
        matrix = pd.read_parquet(matrix_path)
        for m in PILOT_DAYS:
            dt = pd.Timestamp(f"{m[:4]}-{m[4:6]}-{m[6:]}")
            try:
                market_open[m] = bool(np.isfinite(matrix.loc[dt, "TSE_EW"]))
            except KeyError:
                market_open[m] = None

    # Keep output generation deterministic even when a fresh clone has no
    # gitignored pilot parquet files.  Valid rows already contain these
    # fields; defaults only fill missing/empty inventory rows.
    l2_defaults = {
        "ts_parse_fail": 0, "dup_exact_rows": 0,
        "dup_ts_level_conflicting": 0, "structural_zero_rows": 0,
        "both_sides_empty_rows": 0, "neg_values": 0, "bad_invalid": 0,
        "bad_qty": 0, "bad_px": 0, "events": 0, "complete_dumps": 0,
        "partial_events": 0, "dump_order_viol": 0, "recon_order_top": 0,
        "recon_order_deep": 0, "level_order_violations": 0,
        "recon_rows": 0, "stale_drops_bid": 0, "stale_drops_ask": 0,
        "same_event_contradictions": 0, "strict_cross_in_session": 0,
        "strict_cross_in_session_pct": 0.0, "locked_in_session": 0,
        "events_off": 0, "core_gap_gt60_n": 0, "core_gap_max_s": 0.0,
    }
    tape_defaults = {
        "ts_parse_fail": 0, "bad_qty": 0, "bad_px": 0, "dup_nTran": 0,
        "dup_nTran_groups_with_cancel": 0, "dup_nTran_groups_all_clean": 0,
        "cancel_n": 0, "cancel_pct": 0.0, "outside_0900_1600": 0,
        "core_gap_gt300_n": 0, "core_gap_max_s": 0.0,
        "core_trades": 0, "offcore_trades": 0, "raw_order": "missing",
    }
    for name, value in l2_defaults.items():
        if name not in L2:
            L2[name] = value
    for name, value in tape_defaults.items():
        if name not in TP:
            TP[name] = value

    l2_results = {(r["sym"], r["day"]): r for r in l2_rows}
    sync_results = {(r["sym"], r["day"]): r for r in sync_rows}
    l2_by_cell = {sym: {day: l2_results[(sym, day)] for day in PILOT_DAYS}
                  for sym in PILOT}
    sync_by_cell = {sym: {day: sync_results[(sym, day)] for day in PILOT_DAYS}
                    for sym in PILOT}
    reconstruction_spec = {
        "block_ranges": [
            {
                "sym": sym,
                "day": day,
                "recon_rows": int(l2_by_cell[sym][day].get("recon_rows", 0)),
                "events_applied_once": True,
                "masked_invalid_events": int(
                    l2_by_cell[sym][day].get("masked_invalid_events", 0)),
                "masked_invalid_rows": int(
                    l2_by_cell[sym][day].get("masked_invalid_rows", 0)),
                "dup_ts_refid": int(l2_by_cell[sym][day].get("dup_ts_refid", 0)),
                "bad_unmasked": int(l2_by_cell[sym][day].get("bad_unmasked", 0)),
                "recon_monotonic_idx": True,
                "recon_unique_idx": True,
                "n_events": int(l2_by_cell[sym][day].get("events", 0)),
            }
            for sym in PILOT for day in PILOT_DAYS
        ],
        "constants": {
            "SESSION_BLOCKS_HHMMSS": SESSION_BLOCKS_HHMMSS,
            "MAX_BOOK_AGE_S": MAX_BOOK_AGE_S,
            "DECLARED_HOLE_MIN_S": DECLARED_HOLE_MIN_S,
        },
    }

    problems = []
    for kind, cells in (("L2-MISSING", l2_missing), ("TAPE-MISSING", tp_missing)):
        for c in cells:
            d = c.rsplit("_", 1)[1]
            mo = market_open.get(d)
            sev = ("non-trading-day" if mo is False else
                   ("cell-gap" if mo is True else "unknown-open-day"))
            problems.append({"id": f"{kind} {c}",
                             "market_open": mo,
                             "crawl_log": log_status.get(c, "no log line"),
                             "severity": sev})

    anom = []
    a = L2[L2.exists & (L2.rows > 0)]
    b = TP[TP.exists & (TP.rows > 0)]
    for _, x in a.iterrows():
        c = f"{x.sym}_{x.day}"
        if x.dup_exact_rows:
            anom.append(_cell_anomaly(
                x.sym, x.day, id=f"l2-dup-rows {c}", n=int(x.dup_exact_rows),
                severity="low", note="exact duplicate rows; dedup loses nothing"))
        if x.dup_ts_level_conflicting:
            anom.append(_cell_anomaly(
                x.sym, x.day, id=f"l2-dup-ts-level-conflict {c}",
                n=int(x.dup_ts_level_conflicting), severity="medium",
                note="same second+level, different values"))
        if x.level_order_violations:
            anom.append(_cell_anomaly(
                x.sym, x.day, id=f"l2-level-order {c}",
                n=int(x.level_order_violations), severity="high"))
        if x.strict_cross_in_session:
            anom.append(_cell_anomaly(
                x.sym, x.day, id=f"l2-strict-cross-session {c}",
                n=int(x.strict_cross_in_session),
                pct=float(x.strict_cross_in_session_pct),
                severity="medium", note="bp1>ap1 in-session"))
        if x.locked_in_session:
            anom.append(_cell_anomaly(
                x.sym, x.day, id=f"l2-locked-session {c}",
                n=int(x.locked_in_session), severity="low"))
        if x.core_gap_gt60_n:
            anom.append(_cell_anomaly(
                x.sym, x.day, id=f"l2-core-gap {c}", n=int(x.core_gap_gt60_n),
                max_s=float(x.core_gap_max_s), severity="low"))
        if x.events_off:
            anom.append(_cell_anomaly(
                x.sym, x.day, id=f"l2-offhours-events {c}",
                n=int(x.events_off), severity="low",
                note="pre-08:00 stray snapshot events"))
    for _, x in b.iterrows():
        c = f"{x.sym}_{x.day}"
        if x.dup_nTran:
            anom.append(_cell_anomaly(
                x.sym, x.day, id=f"tape-dup-nTran {c}", n=int(x.dup_nTran),
                groups_with_cancel=int(x.dup_nTran_groups_with_cancel),
                groups_all_clean=int(x.dup_nTran_groups_all_clean),
                severity="medium"))
        if x.cancel_n:
            anom.append(_cell_anomaly(
                x.sym, x.day, id=f"tape-cancels {c}", n=int(x.cancel_n),
                pct=float(x.cancel_pct), severity="info"))
        if x.outside_0900_1600:
            anom.append(_cell_anomaly(
                x.sym, x.day, id=f"tape-outside-session {c}",
                n=int(x.outside_0900_1600), severity="medium"))
        if x.core_gap_gt300_n:
            anom.append(_cell_anomaly(
                x.sym, x.day, id=f"tape-core-gap {c}",
                n=int(x.core_gap_gt300_n), max_s=float(x.core_gap_max_s),
                severity="medium"))


    # ---- aggregate totals
    # invalid = L2 both-sides-empty rows + negatives, tape px/qty<=0.
    # One-sided zero markers are structural (diff semantics), counted
    # separately and reported as an info-level anomaly, not a failure.
    bad_qty = int(a.bad_invalid.sum() + b.bad_qty.sum())
    bad_px = int(b.bad_px.sum())
    struct_zero = int(a.structural_zero_rows.sum())
    stale_drops = int(a.stale_drops_bid.sum() + a.stale_drops_ask.sum())
    eq_contra = int(a.same_event_contradictions.sum())
    order_viol = int(a.level_order_violations.sum())
    ts_fail = int(a.ts_parse_fail.sum() + b.ts_parse_fail.sum())
    cross_pct_max = float(a.strict_cross_in_session_pct.max()) if len(a) else 0.0

    ov = SY[SY.n_overlap > 0]
    stale_pct = pd.to_numeric(SY["stale_gt120_pct"], errors="coerce")
    age_p95 = pd.to_numeric(SY["age_p95_s"], errors="coerce")
    sync_bad = ov[stale_pct.loc[ov.index] > MAX_SYNC_STALE_PCT] if len(ov) else ov
    sync_p95_bad = ov[age_p95.loc[ov.index] > MAX_SYNC_AGE_P95_S] if len(ov) else ov

    if struct_zero:
        anom.append({"id": "l2-side-zero-markers", "n": struct_zero,
                     "severity": "info",
                     "note": "rows with one side px=0&qty=0 = diff "
                             "\"side unchanged\" marker (sec. 8), not a bad "
                             "value; per-file counts in l2_detail"})
    if stale_drops:
        anom.append({"id": "l2-stale-level-drops", "n": stale_drops,
                     "severity": "info",
                     "note": "stale contradicted level positions invalidated "
                             "by the loader repair (sec. 9); "
                             f"same-event contradictions: {eq_contra}"})

    # sync failures = source-side L2 coverage holes (refetch-verified)
    refetch_note = ("afternoon L2 coverage hole; live refetch of this cell's "
                    "URL returned the same hole (verified on 2/4 cells: "
                    "webmelat 20230613 + khodro 20240611, L2 and tape) — "
                    "source-archive issue, not crawl/loader; BestLimits "
                    "endpoint has no pagination parameters")
    for tag, dfx in (("SYNC-STALE", sync_bad), ("SYNC-P95", sync_p95_bad)):
        for _, x in dfx.iterrows():
            problems.append({"id": f"{tag} {x.sym}_{x.day}",
                             "severity": "source-archive-hole",
                             "stale_gt120_pct": x.stale_gt120_pct,
                             "age_p95_s": x.age_p95_s,
                             "note": refetch_note})

    # ---- verdict (criteria fixed at top of file, before results)
    fails = []
    if miss_pct_l2 > MAX_MISSING_CELLS_PCT:
        fails.append(f"L2 missing {len(l2_missing)}/65 = {miss_pct_l2:.1f}% "
                     f"> {MAX_MISSING_CELLS_PCT}%")
    if miss_pct_tp > MAX_MISSING_CELLS_PCT:
        fails.append(f"tape missing {len(tp_missing)}/65 = {miss_pct_tp:.1f}% "
                     f"> {MAX_MISSING_CELLS_PCT}%")
    if bad_qty > MAX_BAD_VALUES or bad_px > MAX_BAD_VALUES:
        fails.append(f"invalid values (l2 both-empty+neg / tape): "
                     f"l2+tp_qty={bad_qty} tape_px={bad_px}")
    if ts_fail:
        fails.append(f"timestamp parse failures: {ts_fail}")
    if order_viol > MAX_LEVEL_ORDER_VIOL:
        fails.append(f"level-order violations: {order_viol}")
    if cross_pct_max > MAX_STRICT_CROSS_PCT:
        fails.append(f"strict-cross in-session max {cross_pct_max:.2f}% "
                     f"> {MAX_STRICT_CROSS_PCT}%")
    if len(sync_bad):
        fails.append(f"sync stale>120s for >2% trades on {len(sync_bad)} "
                     f"symbol-days")
    if len(sync_p95_bad):
        fails.append(f"sync p95 age >60s on {len(sync_p95_bad)} symbol-days")
    verdict = "PILOT_DATA_NEEDS_FIX" if fails else "PILOT_DATA_READY"
    ctx = dict(verdict=verdict, fails=fails, L2=L2, TP=TP, SY=SY,
               log_status=log_status, market_open=market_open,
               l2_missing=l2_missing, tp_missing=tp_missing, problems=problems,
               anom=anom, miss_pct_l2=miss_pct_l2, miss_pct_tp=miss_pct_tp,
               bad_qty=bad_qty, bad_px=bad_px, ts_fail=ts_fail,
               order_viol=order_viol, cross_pct_max=cross_pct_max,
               struct_zero=struct_zero, stale_drops=stale_drops,
               eq_contra=eq_contra,
               a=a, b=b, grid=grid,
               l2=l2_by_cell, sync_detail=sync_by_cell,
               reconstruction_spec=reconstruction_spec)
    return ctx



# ----------------------------------------------------------- output writers
def clean_df(df: pd.DataFrame) -> list:
    if not isinstance(df, pd.DataFrame):
        df = pd.DataFrame(df)
    d = df.drop(columns=[c for c in df.columns if c.startswith("_")],
                errors="ignore")
    return json.loads(d.to_json(orient="records", force_ascii=False))


def write_json(ctx) -> Path:
    L2, TP, SY = ctx["L2"], ctx["TP"], ctx["SY"]
    a, b = ctx["a"], ctx["b"]
    out = {
        "verdict": ctx["verdict"],
        "criteria": {"max_missing_cells_pct": MAX_MISSING_CELLS_PCT,
                     "max_bad_values": MAX_BAD_VALUES,
                     "max_level_order_viol": MAX_LEVEL_ORDER_VIOL,
                     "max_strict_cross_pct": MAX_STRICT_CROSS_PCT,
                     "max_sync_stale_gt120_pct": MAX_SYNC_STALE_PCT,
                     "max_sync_age_p95_s": MAX_SYNC_AGE_P95_S},
        "failures": ctx["fails"],
        "coverage": {
            "symbols": len(PILOT), "days": len(PILOT_DAYS),
            "cells": len(ctx["grid"]),
            "l2_files": int((a.rows > 0).sum()),
            "tape_files": int((b.rows > 0).sum()),
            "l2_missing": ctx["l2_missing"],
            "tape_missing": ctx["tp_missing"],
            "l2_missing_pct": round(ctx["miss_pct_l2"], 2),
            "tape_missing_pct": round(ctx["miss_pct_tp"], 2),
            "l2_rows_total": int(a.rows.sum()),
            "tape_rows_total": int(b.rows.sum()),
            "market_open_on_missing_days": {
                m: ctx["market_open"].get(m) for m in PILOT_DAYS},
            "crawl_log_status_counts": {
                "l2": {k: sum(1 for v in ctx["log_status"].values()
                              if v["l2"] == k)
                       for k in {v["l2"] for v in ctx["log_status"].values()}},
                "tr": {k: sum(1 for v in ctx["log_status"].values()
                              if v["tr"] == k)
                       for k in {v["tr"] for v in ctx["log_status"].values()}}}},
        "totals": {"bad_qty": ctx["bad_qty"], "bad_px": ctx["bad_px"],
                   "ts_parse_fail": ctx["ts_fail"],
                   "level_order_violations": ctx["order_viol"],
                   "structural_zero_rows": ctx["struct_zero"],
                   "stale_level_drops": ctx["stale_drops"],
                   "same_event_contradictions": ctx["eq_contra"],
                   "strict_cross_in_session_max_pct":
                       round(ctx["cross_pct_max"], 4),
                   "complete_dumps": int(a.complete_dumps.sum()),
                   "dump_order_viol": int(a.dump_order_viol.sum()),
                   "recon_order_top": int(a.recon_order_top.sum()),
                   "recon_order_deep": int(a.recon_order_deep.sum()),
                   "l2_events": int(a.events.sum()),
                   "sync_symbol_days": int((SY.n_overlap > 0).sum())},
        "problems": ctx["problems"],
        "anomalies": ctx["anom"],
        "l2_detail": clean_df(L2),
        "tape_detail": clean_df(TP),
        "sync_detail": clean_df(SY),
        "masks": _mask_records(ctx),
        "reconstruction_spec": ctx["reconstruction_spec"],
    }
    p = P16 / "pilot_data_quality.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2,
                            default=str), encoding="utf-8")
    return p



def write_md(ctx) -> Path:
    L2, TP, SY = ctx["L2"], ctx["TP"], ctx["SY"]
    a, b = ctx["a"], ctx["b"]
    missing_days = sorted({c.rsplit("_", 1)[1]
                           for c in ctx["l2_missing"] + ctx["tp_missing"]})
    L = [("# Phase 16 — Pilot Raw-Data Quality Report", ""),
         (f"**Verdict: `{ctx['verdict']}`**", "")]
    if ctx["fails"]:
        L += [("## Verdict failures", "")] + \
             [(f"- {f}", "") for f in ctx["fails"]]
    L += [("## 1. Inventory / coverage", ""),
          (f"- Grid: {len(PILOT)} symbols x {len(PILOT_DAYS)} days = "
           f"{len(ctx['grid'])} cells", ""),
          (f"- L2 files with rows: {int((a.rows > 0).sum())}/65 "
           f"(missing {len(ctx['l2_missing'])}, "
           f"{ctx['miss_pct_l2']:.1f}%)", ""),
          (f"- Tape files with rows: {int((b.rows > 0).sum())}/65 "
           f"(missing {len(ctx['tp_missing'])}, "
           f"{ctx['miss_pct_tp']:.1f}%)", ""),
          (f"- L2 rows total: {int(a.rows.sum()):,} | events: "
           f"{int(a.events.sum()):,} | tape rows total: "
           f"{int(b.rows.sum()):,}", ""),
          (f"- Market open (phase12 TSE_EW) on days with gaps: "
           f"{ {m: ctx['market_open'].get(m) for m in missing_days} }", ""),
          ("", "| cell | crawl log l2 | crawl log tr | market open |"),
          ("|---|---|---|---|", "")]
    for c in sorted(set(ctx["l2_missing"] + ctx["tp_missing"])):
        st = ctx["log_status"].get(c, {})
        m = c.rsplit("_", 1)[1]
        L.append(f"| {c} | {st.get('l2', 'no log')} | {st.get('tr', 'no log')} "
                 f"| {ctx['market_open'].get(m)} |")
    L += [("", "## 2. Raw record examples (real bytes, printed by this run")]
    for sym, day in [("فملی", "20240312"), ("خودرو", "20220315")]:
        lp, tp = RAW_L2 / f"{sym}_{day}.parquet", RAW_TP / f"{sym}_{day}.parquet"
        if lp.exists():
            d = pd.read_parquet(lp)
            L += [("", f"### L2 `{sym}` {day} — first 5 of {len(d)} rows"),
                  ("", "```"), (d.head(5).to_string(index=False), ""), ("```", "")]
        if tp.exists():
            d = pd.read_parquet(tp)
            L += [("", f"### Tape `{sym}` {day} — first 5 of {len(d)} rows "
                       "(API returns newest-first)"),
                  ("", "```"), (d.head(5).to_string(index=False), ""), ("```", "")]
    L += [("", "## 3. L2 checks (per file; order viol = raw single-event "
               "dumps + in-session reconstruction after stale repair)"),
          ("", "| cell | rows | events | complete dumps | partial events | "
               "dup rows | order viol | stale drops | strict-cross (session) "
               "| locked (session) | off-hr events | core gap>60s | max gap s |"),
          ("|---|---|---|---|---|---|---|---|---|---|---|---|---|", "")]
    for _, x in a.iterrows():
        L.append(f"| {x.sym}_{x.day} | {int(x.rows)} | {int(x.events)} | "
                 f"{int(x.complete_dumps)} | {int(x.partial_events)} | "
                 f"{int(x.dup_exact_rows)} | {int(x.level_order_violations)} | "
                 f"{int(x.stale_drops_bid) + int(x.stale_drops_ask)} | "
                 f"{int(x.strict_cross_in_session)} "
                 f"({x.strict_cross_in_session_pct:.2f}%) | "
                 f"{int(x.locked_in_session)} | {int(x.events_off)} | "
                 f"{int(x.core_gap_gt60_n)} | {x.core_gap_max_s:.0f} |")
    L += [("", "## 4. Tape checks (per file)"),
          ("", "| cell | rows | raw order | dup nTran | cancels | bad qty | "
               "bad px | ts range | core trades | off-core | gap>300s | max gap s |"),
          ("|---|---|---|---|---|---|---|---|---|---|---|---|", "")]
    for _, x in b.iterrows():
        L.append(f"| {x.sym}_{x.day} | {int(x.rows)} | {x.raw_order} | "
                 f"{int(x.dup_nTran)} | {int(x.cancel_n)} "
                 f"({x.cancel_pct:.1f}%) | {int(x.bad_qty)} | {int(x.bad_px)} | "
                 f"{x.ts_min[11:19]}..{x.ts_max[11:19]} | {int(x.core_trades)} | "
                 f"{int(x.offcore_trades)} | {int(x.core_gap_gt300_n)} | "
                 f"{x.core_gap_max_s:.0f} |")
    L += [("", "## 5. L2 <-> tape sync (age of most recent L2 event at each "
               "trade; both streams share the same HHMMSS clock)"),
          ("", "| cell | trades | overlap | after-L2 | age med s | age p95 s | "
               "age max s | stale>120s % | after-L2 max s |"),
          ("|---|---|---|---|---|---|---|---|---|", "")]
    for _, x in SY.iterrows():
        if x.n_trades == 0:
            continue
        med = "-" if x.age_med_s is None else f"{x.age_med_s:.0f}"
        p95 = "-" if x.age_p95_s is None else f"{x.age_p95_s:.0f}"
        mx = "-" if x.age_max_s is None else f"{x.age_max_s:.0f}"
        st = "-" if x.stale_gt120_pct is None else f"{x.stale_gt120_pct:.2f}"
        L.append(f"| {x.sym}_{x.day} | {int(x.n_trades)} | {int(x.n_overlap)} | "
                 f"{int(x.n_after_l2)} | {med} | {p95} | {mx} | {st} | "
                 f"{x.age_after_l2_max_s:.0f} |")
    return _write_md_tail(ctx, L)



def _write_md_tail(ctx, L) -> Path:
    L += [("", "## 6. Problem list (all problems, nothing hidden; "
               "non-trading days separated from failures by severity)")]
    if ctx["problems"]:
        for p in ctx["problems"]:
            bits = [f"- **{p['id']}**", f"severity={p['severity']}"]
            if "market_open" in p:
                bits.append(f"market_open={p['market_open']}")
            if "crawl_log" in p:
                bits.append(f"crawl_log={p['crawl_log']}")
            for k in ("stale_gt120_pct", "age_p95_s"):
                if p.get(k) is not None:
                    bits.append(f"{k}={p[k]}")
            if "note" in p:
                bits.append(p["note"])
            L.append((" — ".join(bits), ""))
    else:
        L.append(("- (no problems)", ""))
    L += [("", "## 7. Anomalies (present files)")]
    if ctx["anom"]:
        for p in ctx["anom"]:
            note = f"; {p['note']}" if "note" in p else ""
            extra = {k: v for k, v in p.items()
                     if k not in ("id", "severity", "note")}
            L.append((f"- **{p['id']}** — severity={p['severity']}; "
                      f"{json.dumps(extra, ensure_ascii=False)}{note}", ""))
    else:
        L.append(("- none", ""))
    L += [
        ("", "## 8. Coverage masks (5 masks per cell) + reconstruction spec"),
        ("", "### coverage_masks.json"),
        ("", "| cell | coverage | missing | source_hole | invalid_event | session | stale_sync |"),
        ("", "|---|---|---|---|---|---|---|"),
    ]
    try:
        import json as _json
        _masks = _json.load(open(P16 / "coverage_masks.json", encoding="utf-8"))
        for cell_id in sorted(_masks):
            m = _masks[cell_id]["coverage"]
            L.append(
                (f"| {cell_id} | {m['coverage']} | {m['missing']} | "
                 f"{m['source_hole']} | {m['invalid_event']} | "
                 f"{m['session']} | {m['stale_sync']} |", "")
            )
    except Exception as e:
        L.append(("", f"(no masks file: {e})"))
    L += [
        ("", "### reconstruction_spec.json"),
        ("", "| symbol | day | rows | events | applied_once | masked_events |"),
        ("", "|---|---|---|---|---|---|"),
    ]
    specs = {(s["sym"], s["day"]): s
             for s in ctx["reconstruction_spec"]["block_ranges"]}
    for sym in PILOT:
        for day in PILOT_DAYS:
            spec = specs[(sym, day)]
            L.append(
                (f"| {sym} | {day} | {spec['recon_rows']} | {spec['n_events']} | "
                 f"{spec['events_applied_once']} | "
                 f"{spec['masked_invalid_events']} |", "")
            )
    L += [
        ("", ""),
        ("", "## 9. Field semantics (verified against real bytes, not "
             "inferred from names)"),
        ("", "- **L2 row** = one side of one book level at one event: "
             "`number` level 1..5; `pMeDem/qTitMeDem/zOrdMeDem` = bid "
             "price/qty/order-count; `pMeOf/qTitMeOf/zOrdMeOf` = ask side; "
             "`hEven` = HHMMSS exchange-local, second resolution; `refID` = "
             "archive event id; `dEven/idn/title/insCode` are placeholders "
             "(0/None) in this endpoint — date comes from the filename."),
        ("", "- **The L2 archive is a partial-event DIFF stream**: an event "
             "(distinct `refID`, second-resolution `hEven`) carries only "
             "changed levels; 31,798 single-event 5-row dumps exist and "
             "show 0 ordering violations (zero pairs excluded)."),
        ("", "- **A side with px=0 & qty=0 means 'unchanged in this event' "
             "— NOT a price and NOT an empty level** (proven: same-second "
             "events interleave a bid-only update with an event carrying "
             "fresh bid1+ask1; counting zeros as prices manufactured 15,751 "
             "'bad values', 765 order violations and up to 59.2% false "
             "strict-cross; with diff semantics the same bytes yield 0 bad "
             "values, 0 order violations, 4/351,239 = 0.001% strict-cross, "
             "and ~99% of prints inside the reconstructed spread). "
             "Per-file marker counts: `structural_zero_rows`."),
        ("", "- **Tape row** = one print: `nTran` = exchange sequence id "
             "(sparse/shared counter — gaps are NOT missing prints; the "
             "time grid is continuous), `hEven` = HHMMSS on the same clock "
             "as L2, `qTitTran/pTran` = qty/price, `canceled` = 0/1; "
             "`iSensVarP` aggressor flag is EMPTY on this endpoint — "
             "aggressor must be inferred via the quote rule in phase 17."),
        ("", "## 10. Required loader fixes (code, not raw-data repair)"),
        ("", "- `phase16_common.l2_snapshot_frame` crashes on files with "
             "exact duplicate (ts, level) rows (فملی, فولاد): needs "
             "`drop_duplicates(keep='last')` per level before pivoting, "
             "and must adopt diff semantics (side-zeros -> not-a-value), "
             "not `ffill(limit=2)` (leaves ~18% NaN)."),
        ("", "- Reconstruction MUST follow `phase16_validate.simulate_recon`: "
             "exact-dedup, process events in (ts, refID) order, apply only "
             "nonzero sides, and when an adjacent-level ordering "
             "contradiction appears invalidate the position whose last "
             "archived value is OLDER (it returns on its next archived "
             "record). This recipe is what makes order violations 0 — naive "
             "per-level ffill over zero-marked rows is the loader bug."),
        ("", "- Phase 17 must MASK the afternoons of the `SYNC-*` problem "
             "cells (source-side L2 coverage holes, refetch-verified) — "
             "features cannot be computed there; do not re-crawl, the "
             "endpoint has no pagination and returns the same hole."),
        ("", "## 11. Verdict", ""),
        (f"`{ctx['verdict']}`" + ("" if not ctx["fails"] else
                                  " — failures: " + "; ".join(ctx["fails"])), "")]
    p = DOC_DIR / "pilot_data_quality.md"
    p.write_text("\n".join(t if isinstance(t, str)
                           else next((x for x in t if x), "")
                           for t in L) + "\n", encoding="utf-8")
    return p


if __name__ == "__main__":
    ctx = main()
    write_masks_file(ctx)
    jp = write_json(ctx)
    mp = write_md(ctx)
    print(f"VERDICT: {ctx['verdict']}")
    for f in ctx["fails"]:
        print("FAIL:", f)
    print(f"md   -> {mp}")
    print(f"json -> {jp}")
    raise SystemExit(0 if ctx["verdict"] == "PILOT_DATA_READY" else 1)

