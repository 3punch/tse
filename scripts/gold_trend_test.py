"""Run the M9 pre-registered gold-trend test and append its trials.

Pre-registration: reports/M9_GOLD_TREND_PREREG.md (written before this file).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd

from live import trials
from live.gold_trend import simulate

ROOT = Path(__file__).resolve().parent.parent
GOLD = ROOT / "data" / "raw" / "gold_daily.csv"
PREREG = ROOT / "reports" / "M9_GOLD_TREND_PREREG.md"
REPORT = ROOT / "reports" / "M9_gold_trend_report.md"

LOOKBACKS = (60, 120, 200)          # primary = 60, others = diagnostics
COST = 0.0125
GATE_CAGR = 0.02
GATE_MDD = -0.20
GATE_SW = 12.0


def main() -> None:
    prereg_hash = hashlib.sha256(PREREG.read_bytes()).hexdigest()
    gold = pd.read_csv(GOLD, parse_dates=["date"]).set_index("date")["gold_irr"]
    rows = []
    for lb in LOOKBACKS:
        for window, start in (("FULL", None), ("OOS-2025", "2025-01-01")):
            m = simulate(gold, lookback=lb, cost_rt=COST, start=start)
            m["lookback"] = lb
            m["window"] = window
            trials.record_trial(
                "M9 pre-registered gold-trend timing",
                {"lookback": lb, "window": window, "cost_rt": COST,
                 "source_file": "data/raw/gold_daily.csv"},
                {k: m[k] for k in ("terminal_gold_wealth", "cagr_vs_gold",
                                  "max_drawdown", "switches",
                                  "switches_per_year")},
                source="m9_gold_trend",
                notes="prereg_sha256=" + prereg_hash[:12])
            rows.append(m)

    def passes(m: dict) -> bool:
        return (m["cagr_vs_gold"] > GATE_CAGR
                and m["max_drawdown"] > GATE_MDD
                and m["switches_per_year"] < GATE_SW)

    primary_full = next(r for r in rows
                        if r["lookback"] == 60 and r["window"] == "FULL")
    primary_oos = next(r for r in rows
                       if r["lookback"] == 60 and r["window"] == "OOS-2025")
    verdict = "PASS" if (passes(primary_full) and passes(primary_oos)) else "FAIL"

    lines = [
        "# M9 — gold-trend timing verdict",
        "",
        f"Pre-registration sha256: `{prereg_hash}`",
        f"Trial registry rows after run: `{trials.count_trials()}`",
        "",
        f"**Verdict: {verdict}**",
        "",
        "Gate (fixed before the run): cagr_vs_gold > +2% in FULL and OOS-2025,",
        "max_drawdown > -20%, switches/year < 12. Diagnostics (120/200) cannot",
        "be adopted without a Bonferroni adjustment for 3 comparisons.",
        "",
        "| lookback | window | sessions | terminal/gold | CAGR vs gold | max DD | switches/yr |",
        "|---:|---|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(
            f"| {r['lookback']} | {r['window']} | {r['sessions']} | "
            f"{r['terminal_gold_wealth']:.3f} | {r['cagr_vs_gold']:+.4f} | "
            f"{r['max_drawdown']:+.3f} | {r['switches_per_year']:.2f} |")
    lines += [
        "",
        "Every row above is research / UNVALIDATED. No live order is placed.",
    ]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(REPORT)
    print(verdict)


if __name__ == "__main__":
    main()
