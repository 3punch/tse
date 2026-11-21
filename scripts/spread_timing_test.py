"""Run the M11 pre-registered 18k/24k spread test and append its trial."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd

from live import trials
from live.spread_timing import simulate

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "raw" / "iran_market_daily.parquet"
PREREG = ROOT / "reports" / "M11_SPREAD_PREREG.md"
REPORT = ROOT / "reports" / "M11_spread_report.md"


def main() -> None:
    prereg_hash = hashlib.sha256(PREREG.read_bytes()).hexdigest()
    df = pd.read_parquet(DATA)
    rows = []
    for window, start in (("FULL", None), ("OOS-2025", "2025-01-01")):
        m = simulate(df, cheap="gold_18k_irr_close",
                     benchmark="gold_24k_irr_close", start=start)
        m["window"] = window
        trials.record_trial(
            "M11 pre-registered 18k/24k spread timing",
            {"window": window, "hold": 10, "threshold": 1.0,
             "warmup": 250, "cost_rt": 0.0125,
             "source_file": "data/raw/iran_market_daily.parquet"},
            {k: m[k] for k in ("terminal_gold_wealth", "cagr_vs_gold",
                              "max_drawdown", "decisions", "switches",
                              "switches_per_year")},
            source="m11_gold_spread",
            notes="prereg_sha256=" + prereg_hash[:12])
        rows.append(m)

    ok = all(r["cagr_vs_gold"] > 0.02 and r["max_drawdown"] > -0.20
             and r["switches_per_year"] < 12 for r in rows)
    verdict = "PASS" if ok else "FAIL"
    lines = [
        "# M11 — 18k/24k spread timing verdict",
        "",
        f"Pre-registration sha256: `{prereg_hash}`",
        f"Trial registry rows after run: `{trials.count_trials()}`",
        "",
        f"**Verdict: {verdict}**",
        "",
        "Gate fixed before the run: cagr_vs_gold > +2% in FULL and OOS-2025,",
        "max_drawdown > -20%, switches/year < 12.",
        "",
        "| window | decisions | terminal/gold | CAGR vs gold | max DD | switches | switches/yr |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(
            f"| {r['window']} | {r['decisions']} | {r['terminal_gold_wealth']:.3f} | "
            f"{r['cagr_vs_gold']:+.4f} | {r['max_drawdown']:+.3f} | "
            f"{r['switches']} | {r['switches_per_year']:.2f} |")
    lines += ["", "Research / UNVALIDATED. No live order is placed."]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(REPORT)
    print(verdict)


if __name__ == "__main__":
    main()
