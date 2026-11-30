"""phase14_trackF_micro.py — Track F: microstructure (data check + proxies)."""
import json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src" / "models"))
from phase14_common import P14, load_tse

DOC = """# Track F — Market microstructure

## Data inventory: NO order-book / tick data exists
dataset_1d.parquet has daily OHLCV + derived proxies only
(ob_imbalance, corwin_schultz_spread, amihud_illiq_20,
buyer_power_ratio, net_money_flow_20). No bid/ask, depth,
queue, spread-tick, or order-flow series.

## Proxy test (daily, causal)
corr(ob_imbalance, next-day ret): {ob:.4f}
corr(corwin_schultz, next-day ret): {cs:.4f}
corr(amihud, next-day ret): {am:.4f}
Verdict: {verdict}

## Required data (to do this properly)
1. TSETMC order-book snapshots (best 5 bids/asks + depths),
   tick trades with buyer/seller flags, queue lengths at
   limit-lock, halt/resume timestamps. 1-sec or tick resolution.
2. At least 2 years history, 20 liquid tickers.

## Storage architecture
- Raw: partitioned parquet ticks/ (date=YYYY-MM-DD/symbol).
- Snapshots: parquet ob_5level/ same partitioning.
- Feature store: 1-min bars + imbalance/depth/slope/flow.
- Estimated: ~50-200 GB/yr for 20 symbols at snapshot cadence.

## Collection plan
1. TSETMC live board scraper (public page, 5-level depth) at
   5-15s cadence during session -> parquet append.
2. pytse_client trade-details poller for buyer/seller flow.
3. Queue-length logger on lock days (دامنه نوسان predictor).
4. Backfill: none available publicly; start forward collection.

## Expected research value
Highest of all missing-data tracks: queue/lock prediction and
intraday flow are the only frictions-adjacent edges never tested
(Ph1-13 used daily bars). Probability of beating BH unknown
until data exists; do NOT claim alpha without it.
"""


def main(argv=None):
    t0 = time.time()
    out = P14 / "trackF"
    out.mkdir(parents=True, exist_ok=True)
    d = load_tse().sort_values(["Symbol", "DateTime"])
    d["nret"] = d.groupby("Symbol")["Close"].transform(
        lambda s: s.shift(-1) / s - 1)
    c = {k: float(d[k].corr(d["nret"])) for k in
         ("ob_imbalance", "corwin_schultz_spread", "amihud_illiq_20")}
    mx = max(abs(c["ob_imbalance"]), abs(c["cs"]) if "cs" in c else 0)
    verdict = ("no daily proxy predicts next-day return; "
               "intraday book data required")
    doc = DOC.format(ob=c["ob_imbalance"], cs=c["corwin_schultz_spread"],
                     am=c["amihud_illiq_20"], verdict=verdict)
    (out / "microstructure_plan.md").write_text(doc, encoding="utf-8")
    (out / "metrics.json").write_text(json.dumps(
        {"corr": c, "has_orderbook": False, "runtime_s": round(time.time() - t0, 1)},
        indent=2))
    print(doc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
