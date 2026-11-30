"""phase16_common.py — shared pilot engine (part 1: crawl + lake)."""
from __future__ import annotations
from pathlib import Path
import numpy as np, pandas as pd, requests

REPO_ROOT = Path(__file__).resolve().parents[2]
P16 = REPO_ROOT / ".cache" / "phase16"
RAW_L2 = P16 / "raw_l2"
RAW_TP = P16 / "raw_tape"
for p in (P16, RAW_L2, RAW_TP):
    p.mkdir(parents=True, exist_ok=True)

UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 6.0; Nexus 5 Build/MRA58N) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/112.0.0.0 "
                    "Mobile Safari/537.36"}
OB_URL = "http://cdn.tsetmc.com/api/BestLimits/{idx}/{date}"
TR_URL = "http://cdn.tsetmc.com/api/Trade/GetTradeHistory/{idx}/{date}/true"

PILOT = {"فملی": "35425587644337450", "فولاد": "46348559193224090",
         "شپنا": "7745894403636165", "وبملت": "778253364357513",
         "خودرو": "65883838195688438"}
PILOT_DAYS = ["20220315", "20220614", "20220913", "20230314", "20230613",
              "20230912", "20240312", "20240611", "20240910", "20241217",
              "20250311", "20250610", "20250909"]

# --- session / causal-sync constants (locked; mirrored in
# .cache/phase16/reconstruction_spec.json — do not change silently) --------
SESSION_BLOCKS_HHMMSS = [(90000, 123000), (130000, 150000)]  # morning + afternoon
MAX_BOOK_AGE_S = 120       # book older than this at a trade = stale, unusable
DECLARED_HOLE_MIN_S = 300  # in-session L2 silence > this (with prints) is a
                           # declared source-archive hole


def fetch_json(url, timeout=30):
    r = requests.get(url, headers=UA, timeout=timeout)
    r.raise_for_status()
    return r.json()


def crawl_day(sym, idx, day):
    out = {"l2_rows": 0, "tr_rows": 0, "l2_status": "", "tr_status": ""}
    lp, tp = RAW_L2 / f"{sym}_{day}.parquet", RAW_TP / f"{sym}_{day}.parquet"
    try:
        d = fetch_json(OB_URL.format(idx=idx, date=day))
        rows = d.get("bestLimitsHistory", [])
        out.update({"l2_rows": len(rows), "l2_status": "ok" if rows else "empty"})
        if rows:
            pd.DataFrame(rows).to_parquet(lp, index=False)
    except Exception as e:
        out["l2_status"] = f"ERR:{type(e).__name__}"
    try:
        d = fetch_json(TR_URL.format(idx=idx, date=day))
        rows = d.get("tradeHistory", [])
        out.update({"tr_rows": len(rows), "tr_status": "ok" if rows else "empty"})
        if rows:
            pd.DataFrame(rows).to_parquet(tp, index=False)
    except Exception as e:
        out["tr_status"] = f"ERR:{type(e).__name__}"
    return out
def l2_snapshot_frame(sym, day):
    """Canonical diff-stream reconstruction + derived book statistics.

    Delegates to phase16_common.simulate_recon (the single source of truth
    for reconstruction; see .cache/phase16/reconstruction_spec.json). This
    replaces the old per-level pivot + ffill(limit=2), which (a) crashed on
    exact duplicate (ts, level) rows and (b) misread side-zero diff markers
    as prices / empty levels. Raw parquets are read-only, never rewritten.
    """
    df = pd.read_parquet(RAW_L2 / f"{sym}_{day}.parquet")
    df["ts"] = pd.to_datetime(day + " " + df["hEven"].astype(str).str.zfill(6),
                              format="%Y%m%d %H%M%S")
    keep = [c for c in df.columns if c != "ts"]
    ded = df.drop_duplicates(subset=keep, keep="last")
    W, _info = simulate_recon(ded)
    W["spread"] = W["ap1"] - W["bp1"]
    W["mid"] = (W["ap1"] + W["bp1"]) / 2
    W["rel_spread"] = W["spread"] / W["mid"]
    W["micro"] = (W["ap1"] * W["bq1"] + W["bp1"] * W["aq1"]) / (
        W["bq1"] + W["aq1"]).replace(0, np.nan)
    bq = W[[f"bq{i}" for i in range(1, 6)]]
    aq = W[[f"aq{i}" for i in range(1, 6)]]
    W["bid_depth"], W["ask_depth"] = bq.sum(axis=1), aq.sum(axis=1)
    W["imb1"] = (W["bq1"] - W["aq1"]) / (W["bq1"] + W["aq1"]).replace(0, np.nan)
    W["imb5"] = (W["bid_depth"] - W["ask_depth"]) / (
        W["bid_depth"] + W["ask_depth"]).replace(0, np.nan)
    W["micro_dev"] = (W["micro"] - W["mid"]) / W["mid"]
    W["conc_bid"] = W["bq1"] / W["bid_depth"].replace(0, np.nan)
    W["slope_bid"] = (W["bp1"] - W["bp5"]) / W["bid_depth"].replace(0, np.nan)
    W["slope_ask"] = (W["ap5"] - W["ap1"]) / W["ask_depth"].replace(0, np.nan)
    return W


def tape_frame(sym, day, W=None):
    """Normalized tape + quote-rule aggressor (prevailing mid <= trade)."""
    df = pd.read_parquet(RAW_TP / f"{sym}_{day}.parquet")
    df["ts"] = pd.to_datetime(day + " " + df["hEven"].astype(str).str.zfill(6),
                              format="%Y%m%d %H%M%S")
    df = df.sort_values(["ts", "nTran"]).reset_index(drop=True)
    if W is not None and len(W):
        mids = W["mid"].sort_index()
        df["prev_mid"] = mids.reindex(df["ts"], method="ffill").values
        px, md = df["pTran"].values, df["prev_mid"].values
        side = np.where(px > md, 1, np.where(px < md, -1, 0))
        last, out = 0, []
        for i, s in enumerate(side):
            if s == 0:
                if i and px[i] != px[i - 1]:
                    last = 1 if px[i] > px[i - 1] else -1
                out.append(last)
            else:
                last, _ = s, out.append(s)
        df["aggr"] = out
        df.loc[df["prev_mid"].isna(), "aggr"] = 0
        df["aggr_src"] = np.where(df["prev_mid"].isna(), "UNKNOWN", "QUOTE")
    else:
        df["aggr"], df["aggr_src"] = 0, "UNKNOWN"
    df["signed_vol"] = df["aggr"] * df["qTitTran"]
    return df


def quality_report():
    rows = []
    for sym in PILOT:
        for day in PILOT_DAYS:
            lp = RAW_L2 / f"{sym}_{day}.parquet"
            r = {"sym": sym, "day": day, "l2": lp.exists()}
            if lp.exists():
                W = l2_snapshot_frame(sym, day)
                r.update({"snaps": len(W),
                          "crossed": int((W["bp1"] > W["ap1"]).sum()),
                          "locked": int((W["bp1"] == W["ap1"]).sum()),
                          "zeroq": int(((W["bq1"] == 0) | (W["aq1"] == 0)).sum()),
                          "dup_ts": int(W.index.duplicated().sum())})
            rows.append(r)
    q = pd.DataFrame(rows)
    q.to_csv(P16 / "data_quality.csv", index=False)
    return q


# ================================================ CANONICAL RECONSTRUCTION ==
def simulate_recon(ded: pd.DataFrame):
    """CANONICAL diff-stream book reconstruction (single source of truth).

    Semantics (locked in .cache/phase16/reconstruction_spec.json):
      * rows are DIFFS: a side with px==0 & qty==0 means "unchanged in this
        event" — never a price, never an empty level;
      * events are applied chronologically ordered by (ts, refID) (refID is
        monotone within a day); only nonzero sides are applied; unchanged
        levels keep their previous state;
      * after each event an adjacent-level ordering contradiction is repaired
        by invalidating the position whose last archived value is OLDER; it
        stays invalid until its next archived record — values are never
        invented (equal-ts contradictions cannot occur: raw single-event
        dumps show 0 ordering violations over ~30k dumps, and are counted);
      * an event whose rows are ALL both-sides-zero carries no information:
        it is masked (not applied, not emitted, state untouched) and reported
        in info["invalid_events"] — raw rows are never modified or deleted.

    Args: ded — raw rows with a parsed `ts` column, exact-duplicates removed.
    Returns (W, info): W = state after every applied event, indexed by event
    ts (unique, monotone, deterministic); info = {"drops", "invalid_events",
    "n_events"}.
    """
    d = ded.sort_values(["ts", "refID", "number"])
    sent = pd.Timestamp.min
    # per position: [price, qty, order-count, last-archived-ts]
    st_b = {i: [np.nan, np.nan, np.nan, sent] for i in range(1, 6)}
    st_a = {i: [np.nan, np.nan, np.nan, sent] for i in range(1, 6)}
    drops = {"b": 0, "a": 0, "eq": 0}
    invalid_events = []
    recs = []
    for (t, ref), g in d.groupby(["ts", "refID"], sort=True):
        nums = g.number.to_numpy()
        pmd, qmd = g.pMeDem.to_numpy(), g.qTitMeDem.to_numpy()
        pmo, qmo = g.pMeOf.to_numpy(), g.qTitMeOf.to_numpy()
        zmd, zmo = g.zOrdMeDem.to_numpy(), g.zOrdMeOf.to_numpy()
        any_valid = False
        for k in range(len(nums)):
            lvl = int(nums[k])
            if lvl < 1 or lvl > 5:
                continue
            if pmd[k] > 0 and qmd[k] > 0:      # nonzero diff -> apply
                st_b[lvl] = [float(pmd[k]), float(qmd[k]), float(zmd[k]), t]
                any_valid = True
            if pmo[k] > 0 and qmo[k] > 0:
                st_a[lvl] = [float(pmo[k]), float(qmo[k]), float(zmo[k]), t]
                any_valid = True
        if not any_valid:
            # all-both-zero event: unusable, masked (never fabricated)
            invalid_events.append({"ts": t.isoformat(), "refID": int(ref),
                                   "rows": int(len(g))})
            continue
        for st, desc, key in ((st_b, True, "b"), (st_a, False, "a")):
            for i in (1, 2, 3, 4):
                vi, _, _, ti = st[i]
                vj, _, _, tj = st[i + 1]
                if np.isnan(vi) or np.isnan(vj):
                    continue
                bad = (vi < vj) if desc else (vi > vj)
                if not bad:
                    continue
                if ti < tj:
                    st[i] = [np.nan, np.nan, np.nan, t]      # i older -> drop
                    drops[key] += 1
                elif tj < ti:
                    st[i + 1] = [np.nan, np.nan, np.nan, t]  # j older -> drop
                    drops[key] += 1
                else:
                    drops["eq"] += 1
        recs.append((t,
                     *[st_b[l][0] for l in range(1, 6)],
                     *[st_b[l][1] for l in range(1, 6)],
                     *[st_b[l][2] for l in range(1, 6)],
                     *[st_a[l][0] for l in range(1, 6)],
                     *[st_a[l][1] for l in range(1, 6)],
                     *[st_a[l][2] for l in range(1, 6)]))
    cols = ([f"bp{l}" for l in range(1, 6)] + [f"bq{l}" for l in range(1, 6)] +
            [f"bc{l}" for l in range(1, 6)] + [f"ap{l}" for l in range(1, 6)] +
            [f"aq{l}" for l in range(1, 6)] + [f"ac{l}" for l in range(1, 6)])
    W = pd.DataFrame([r[1:] for r in recs], index=[r[0] for r in recs],
                     columns=cols)
    W = W[~W.index.duplicated(keep="last")].sort_index()
    info = {"drops": drops, "invalid_events": invalid_events,
            "n_events": len(recs)}
    return W, info


def l2_state_timestamps(ded: pd.DataFrame):
    """Timestamps of VALID L2 events (at least one row with a nonzero side).

    Invalid all-both-zero events are excluded so their timestamps never
    refresh book state. Returns (state_ts sorted datetime64[ns] array,
    invalid_events list-of-dicts with rows).
    """
    row_ok = ((ded.pMeDem > 0) & (ded.qTitMeDem > 0)) | \
             ((ded.pMeOf > 0) & (ded.qTitMeOf > 0))
    tmp = ded.assign(_ok=row_ok.to_numpy())
    sz = tmp.groupby(["ts", "refID"], sort=True).size()
    ev = tmp.groupby(["ts", "refID"], sort=True)["_ok"].any()
    bad = ev[~ev]
    invalid_events = [{"ts": k[0].isoformat(), "refID": int(k[1]),
                       "rows": int(sz[k])} for k in bad.index]
    state_ts = np.sort(ev[ev].reset_index().ts.dropna()
                       .unique().astype("datetime64[ns]"))
    return state_ts, invalid_events


def _hhmmss_to_t(day0: pd.Timestamp, v: int) -> pd.Timestamp:
    return day0 + pd.Timedelta(hours=v // 10000, minutes=(v // 100) % 100,
                               seconds=v % 100)


def causal_sync_stats(state_ts, print_ts, day: str) -> dict:
    """Causal, session-scoped L2<->tape synchronization statistics.

    Rules (locked in .cache/phase16/reconstruction_spec.json):
      * book(t) = latest VALID L2 event with ts <= t INSIDE THE SAME session
        block — never future information, never carried across blocks,
        lunch, day boundaries or declared holes;
      * age > MAX_BOOK_AGE_S => stale (excluded from feature use);
      * an in-session L2 silence > DECLARED_HOLE_MIN_S containing >=1 print
        is a declared source-archive hole; the part beyond MAX_BOOK_AGE_S is
        masked (n_in_hole) and excluded from the age statistics;
      * all criterion statistics are over in-session, in-coverage prints.

    Both inputs are arrays of timestamps for one trading day (any order).
    """
    st = np.sort(np.asarray(pd.DatetimeIndex(state_ts), dtype="datetime64[ns]"))
    pr = np.sort(np.asarray(pd.DatetimeIndex(print_ts), dtype="datetime64[ns]"))
    day0 = pd.Timestamp(f"{day[:4]}-{day[4:6]}-{day[6:]}")
    out = {"n_prints_total": int(len(pr)), "n_session": 0,
           "n_offsession": 0, "n_in_coverage": 0, "n_in_hole": 0,
           "n_no_state": 0, "n_stale_gt120": 0, "stale_gt120_pct": 0.0,
           "age_med_s": None, "age_p95_s": None, "age_max_s": None,
           "n_after_l2": 0, "age_after_l2_max_s": 0.0,
           "lookahead_violations": 0, "cross_block_carries": 0,
           "holes": []}
    ages = []
    for a, b in SESSION_BLOCKS_HHMMSS:
        b0 = np.datetime64(_hhmmss_to_t(day0, a))
        b1 = np.datetime64(_hhmmss_to_t(day0, b))
        ev = st[(st >= b0) & (st < b1)]
        pb = pr[(pr >= b0) & (pr < b1)]
        out["n_session"] += int(len(pb))
        if not len(pb):
            continue
        # declared source holes: silence > DECLARED_HOLE_MIN_S with prints
        anchors = [b0] + list(ev) + [b1]
        masked = []
        for x, y in zip(anchors[:-1], anchors[1:]):
            if (y - x) / np.timedelta64(1, "s") <= DECLARED_HOLE_MIN_S:
                continue
            inside = pb[(pb > x) & (pb < y)]
            if not len(inside):
                continue
            m0 = x + np.timedelta64(MAX_BOOK_AGE_S, "s")
            out["holes"].append({
                "start": str(np.datetime64(x, "s")),
                "end": str(np.datetime64(y, "s")),
                "masked_from": str(np.datetime64(min(m0, y), "s")),
                "block": f"{a:06d}-{b:06d}",
                "n_prints_in_silence": int(len(inside))})
            if m0 < y:
                masked.append((m0, y))
        in_hole = np.zeros(len(pb), dtype=bool)
        for m0, y in masked:
            in_hole |= (pb >= m0) & (pb < y)
        out["n_in_hole"] += int(in_hole.sum())
        cov = ~in_hole
        age_full = np.full(len(pb), np.nan)
        if len(ev):
            idx = np.searchsorted(ev, pb, side="right") - 1
            has = idx >= 0
            # causality: chosen state must never be newer than the print
            out["lookahead_violations"] += int((ev[idx[has]] > pb[has]).sum())
            age_full[has] = (pb[has] - ev[idx[has]]) / np.timedelta64(1, "s")
            after = has & cov & (pb > ev[-1])
            out["n_after_l2"] += int(after.sum())
            if after.any():
                out["age_after_l2_max_s"] = max(
                    out["age_after_l2_max_s"], float(age_full[after].max()))
        out["n_no_state"] += int((np.isnan(age_full) & cov).sum())
        covered = cov & ~np.isnan(age_full)
        out["n_in_coverage"] += int(covered.sum())
        if covered.any():
            ages.append(age_full[covered])
    if ages:
        A = np.concatenate(ages)
        out["age_med_s"] = round(float(np.median(A)), 1)
        out["age_p95_s"] = round(float(np.percentile(A, 95)), 1)
        out["age_max_s"] = round(float(A.max()), 1)
        out["n_stale_gt120"] = int((A > MAX_BOOK_AGE_S).sum())
        out["stale_gt120_pct"] = round(
            float((A > MAX_BOOK_AGE_S).mean() * 100), 3)
    out["n_offsession"] = out["n_prints_total"] - out["n_session"]
    # state slices are per-block; nothing outside the block is ever read
    out["cross_block_carries"] = 0
    return out

