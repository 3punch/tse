"""phase16_crawl.py — pilot acquisition: 5 sym x 13 days, L2 + tape.

Resumable/idempotent: skips existing non-empty parquets.
Polite: 3s sleep between day-fetches, 30s timeout, errors logged.
Usage: python src/models/phase16_crawl.py [--sleep 3]
"""
import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src" / "models"))
from phase16_common import PILOT, PILOT_DAYS, P16, RAW_L2, RAW_TP, crawl_day


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--sleep", type=float, default=3.0)
    a = ap.parse_args(argv)
    print(f"PILOT={json.dumps(PILOT, ensure_ascii=False)}", flush=True)
    print(f"DAYS={PILOT_DAYS}", flush=True)
    print(f"OUT_L2={RAW_L2} OUT_TAPE={RAW_TP}", flush=True)
    logf = open(P16 / "crawl_log.jsonl", "a", encoding="utf-8")
    st, fails, done = Counter(), [], 0
    tot = len(PILOT) * len(PILOT_DAYS)
    for sym, idx in PILOT.items():
        for day in PILOT_DAYS:
            lp, tp = RAW_L2 / f"{sym}_{day}.parquet", RAW_TP / f"{sym}_{day}.parquet"
            if lp.exists() and lp.stat().st_size > 0 and tp.exists() \
                    and tp.stat().st_size > 0:
                st["skipped"] += 1
                continue
            try:
                r = crawl_day(sym, idx, day)
            except Exception as e:
                r = {"l2_status": f"ERR:{type(e).__name__}",
                     "tr_status": "SKIP", "l2_rows": 0, "tr_rows": 0}
            st[r["l2_status"]] += 1
            st[r["tr_status"]] += 1
            if "ERR" in r["l2_status"] or "ERR" in r["tr_status"]:
                fails.append({"sym": sym, "day": day, **r})
            logf.write(json.dumps({"sym": sym, "day": day, **r},
                                  ensure_ascii=False) + "\n")
            logf.flush()
            done += 1
            print(f"[{done}/{tot}] {sym} {day} -> {r}", flush=True)
            time.sleep(a.sleep)
    print("STATUS:", dict(st), flush=True)
    print("FAILS:", len(fails), flush=True)
    for f in fails:
        print("FAIL:", f, flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
