"""Run the M10 pre-registered coin-premium test and append its trials.

Pre-registration: reports/M10_COIN_PREMREG.md (written before this file).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd

from live import trials
from live.coin_premium import simulate

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "raw" / "iran_market_daily.parquet"
PREREG = ROOT / "reports" / "M10_COIN_PREMREG.md"
REPORT = ROOT / "reports" / "M10_coin_premium_report.md"

COINS = ("coin_emami_irr_close", "coin_bahar_irr_close")
PRIMARY = COINS[0]
GATE_CAGR = 0.02
GATE_MDD = -0.20
GATE_SW = 12.0


def main() -> None:
    prereg_hash = hashlib.sha256(PREREG.read_bytes()).hexdigest()
    df = pd.read_parquet(DATA)
    rows = []
    for coin in COINS:
        for window, start in (("FULL", None), ("OOS-2025", "2025-01-01")):
            m = simulate(df, coin=coin, start=start)
            m["coin"] = coin
            m["window"] = window
            trials.record_trial(
                "M10 pre-registered coin premium mean-reversion",
                {"coin": coin, "window": window, "hold": 10,
                 "threshold": 1.0, "warmup": 250, "cost_rt": 0.0125,
                 "source_file": "data/raw/iran_market_daily.parquet"},
                {k: m[k] for k in ("terminal_gold_wealth", "cagr_vs_gold",
                                  "max_drawdown", "decisions", "switches",
                                  "switches_per_year")},
                source="m10_coin_premium",
                notes="prereg_sha256=" + prereg_hash[:12])
            rows.append(m)

    def passes(m: dict) -> bool:
        return (m["cagr_vs_gold"] > GATE_CAGR
                and m["max_drawdown"] > GATE_MDD
                and m["switches_per_year"] < GATE_SW)

    p_full = next(r for r in rows if r["coin"] == PRIMARY and r["window"] == "FULL")
    p_oos = next(r for r in rows if r["coin"] == PRIMARY and r["window"] == "OOS-2025")
    verdict = "PASS" if (passes(p_full) and passes(p_oos)) else "FAIL"

    lines = [
        "# M10 — coin premium mean-reversion verdict",
        "",
        f"Pre-registration sha256: `{prereg_hash}`",
        f"Trial registry rows after run: `{trials.count_trials()}`",
        "",
        f"**Verdict: {verdict}**",
        "",
        "Gate fixed before the run: cagr_vs_gold > +2% in FULL and OOS-2025,",
        "max_drawdown > -20%, switches/year < 12. Bahar is diagnostic only;",
        "it cannot be promoted after the fact without a fresh pre-registration.",
        "",
        "| coin | window | decisions | terminal/gold | CAGR vs gold | max DD | switches | switches/yr |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(
            f"| {r['coin'].replace('coin_','').replace('_irr_close','')} | {r['window']} | "
            f"{r['decisions']} | {r['terminal_gold_wealth']:.3f} | "
            f"{r['cagr_vs_gold']:+.4f} | {r['max_drawdown']:+.3f} | "
            f"{r['switches']} | {r['switches_per_year']:.2f} |")
    lines += [
        "",
        "Every row above is research / UNVALIDATED. No live order is placed.",
    ]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(REPORT)
    print(verdict)


if __name__ == "__main__":
    main()
