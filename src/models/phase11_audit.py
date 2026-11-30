"""Phase-11 audit: decompose net return into TRADING alpha vs ASSUMED defensive yield,
and compare the regime-source variants side by side."""
import json
from pathlib import Path

import pandas as pd

RUNS = [
    ("A  pure-cash floor   (yield = 0,      regime = ew20)",
     ".cache/phase11/phase11_metrics.json"),
    ("B  gold proxy        (yield = 40.59,  regime = ew20)",
     ".cache/phase11/gold_scenario/phase11_metrics.json"),
    ("C  pure-cash floor   (yield = 0,      regime = sector)",
     ".cache/phase11/sector_scenario/phase11_metrics.json"),
]

loaded = []
for tag, path in RUNS:
    p = Path(path)
    if not p.exists():
        print(f"MISSING {path}")
        continue
    r = json.loads(p.read_text(encoding="utf-8"))
    d = pd.DataFrame(r["per_year"])
    loaded.append((tag, r, d))

    print("=" * 122)
    print("  " + tag)
    print("=" * 122)
    cols = ["year", "config", "thr_quantile", "sessions_defensive", "cumulative_return_pct",
            "defensive_contribution_pct", "max_drawdown_pct", "sharpe", "profit_factor",
            "win_rate_pct", "avg_holding_days", "num_trades", "swing_auc", "swing_lift_x"]
    print(d[cols].to_string(index=False))
    a = r["aggregate"]
    print("  cum %+.2f %% | ANN %+.2f %% | Iran CPI ann %+.2f %% | REAL %+.2f %% (%.2f pp/yr)"
          % (a["cumulative_return_pct"], a["annualised_return_pct"], a["cpi_annualised_pct"],
             a["real_cumulative_pct"], a["real_annualised_pp"]))
    print("  worst DD %.2f %% | mean Sharpe %.3f | mean PF %.3f | mean hold %.2f sess | "
          "%d trades | fees %.0f | gaps %d"
          % (a["worst_maxdd_pct"], a["mean_sharpe"], a["mean_profit_factor"],
             a["mean_holding_days"], a["total_trades"], a["total_fees"], a["total_gap_fills"]))
    d["trading_only_pct"] = d["cumulative_return_pct"] - d["defensive_contribution_pct"]
    tr = ((1.0 + d["trading_only_pct"] / 100.0).prod() - 1.0) * 100.0
    gross = a["cumulative_return_pct"]
    share = 100.0 * (1.0 - (1 + tr / 100.0) / (1 + gross / 100.0)) if gross != -100 else float("nan")
    print("  --- TRADING vs ASSUMED-YIELD decomposition ---")
    print(d[["year", "cumulative_return_pct", "defensive_contribution_pct",
             "trading_only_pct"]].to_string(index=False))
    print("  TRADING-ONLY cumulative %+.2f %%  |  assumed-yield share of gross: %.1f %%"
          % (tr, share))
    print()

print("=" * 122)
print("  HEADLINE COMPARISON")
print("=" * 122)
rows = []
for tag, r, d in loaded:
    a = r["aggregate"]
    d = d.copy()
    d["trading_only_pct"] = d["cumulative_return_pct"] - d["defensive_contribution_pct"]
    tr = ((1.0 + d["trading_only_pct"] / 100.0).prod() - 1.0) * 100.0
    rows.append({"scenario": tag.split("  ")[0], "gross_cum_pct": a["cumulative_return_pct"],
                 "trading_only_cum_pct": round(tr, 2),
                 "ann_pct": a["annualised_return_pct"],
                 "cpi_ann_pct": a["cpi_annualised_pct"], "real_cum_pct": a["real_cumulative_pct"],
                 "worst_dd_pct": a["worst_maxdd_pct"], "mean_sharpe": a["mean_sharpe"],
                 "mean_pf": a["mean_profit_factor"], "mean_hold": a["mean_holding_days"],
                 "trades": a["total_trades"], "years_beat_cpi": "%d/%d" % (
                     a["years_beating_cpi"], a["n_years"])})
print(pd.DataFrame(rows).to_string(index=False))
