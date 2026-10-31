"""Tear sheet (P0.6) — BLUEPRINT.md §8.10.

Markdown + PNGs for one run: gold-unit equity against the flat gold line,
rolling 120-day relative return, relative drawdown, weights heatmap,
turnover and cost drag, fill ratio and stuck days.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from tsegold import metrics as mt


def _load(run_dir: Path):
    eq = pd.read_parquet(run_dir / "equity.parquet")
    led_path = run_dir / "ledger.parquet"
    led = pd.read_parquet(led_path) if led_path.exists() else pd.DataFrame()
    eq["session_date"] = pd.to_datetime(eq["session_date"])
    return eq, led


def _plots(eq: pd.DataFrame, out: Path) -> list[str]:
    made: list[str] = []
    d = eq["session_date"]
    wealth = eq["wealth_gold"].astype(float)
    rel = np.log(wealth / wealth.shift(1)).dropna()

    fig, ax = plt.subplots(figsize=(9, 4))
    ax.plot(d, wealth, lw=1.6, color="#b3261e", label="strategy (gold units)")
    ax.axhline(1.0, color="#666", ls="--", lw=1.0, label="hold gold")
    ax.set_title("Gold-denominated wealth (1.0 = the gold you started with)")
    ax.set_ylabel("wealth / gold")
    ax.legend(loc="best", fontsize=8)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(out / "equity_gold.png", dpi=120)
    plt.close(fig)
    made.append("equity_gold.png")

    fig, ax = plt.subplots(figsize=(9, 3))
    roll = rel.rolling(120).sum()
    ax.plot(d.iloc[len(d) - len(roll):], roll, lw=1.3, color="#1f5fbf")
    ax.axhline(0, color="#666", lw=0.8)
    ax.set_title("Rolling 120-session gold-relative log return")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(out / "rolling_120.png", dpi=120)
    plt.close(fig)
    made.append("rolling_120.png")

    fig, ax = plt.subplots(figsize=(9, 3))
    peak = wealth.cummax()
    dd = wealth / peak - 1.0
    ax.fill_between(d, dd, 0, color="#b3261e", alpha=0.35)
    ax.set_title("Drawdown in gold units")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(out / "drawdown.png", dpi=120)
    plt.close(fig)
    made.append("drawdown.png")

    wcols = [c for c in eq.columns if c.startswith("w_")]
    if wcols:
        mat = eq[wcols].astype(float).T
        fig, ax = plt.subplots(figsize=(10, 0.22 * len(wcols) + 1.5))
        im = ax.imshow(mat.to_numpy(), aspect="auto", cmap="YlOrRd",
                       interpolation="nearest")
        ax.set_yticks(range(len(wcols)))
        ax.set_yticklabels([c[2:] for c in wcols], fontsize=6)
        ax.set_title("End-of-day weights")
        fig.colorbar(im, ax=ax, fraction=0.02)
        fig.tight_layout()
        fig.savefig(out / "weights.png", dpi=120)
        plt.close(fig)
        made.append("weights.png")

    fig, ax = plt.subplots(figsize=(9, 3))
    ax.plot(d, eq["turnover_oneway"].cumsum(), lw=1.3, label="cumulative one-way turnover")
    if "cost_cum" in eq:
        ax2 = ax.twinx()
        ax2.plot(d, eq["cost_cum"] / 1e6, color="#b3261e", lw=1.3, label="cost (m rial)")
        ax2.set_ylabel("cost, million rial")
    ax.set_title("Turnover and cost drag")
    ax.legend(loc="upper left", fontsize=8)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(out / "turnover_cost.png", dpi=120)
    plt.close(fig)
    made.append("turnover_cost.png")
    return made


def generate_report(run_id: str, cfg) -> Path:
    """Write ``reports/<run_id>/report.md`` plus PNGs; return the md path."""
    run_dir = Path(cfg.paths.runs) / run_id
    if not (run_dir / "equity.parquet").exists():
        raise FileNotFoundError(f"no equity.parquet in {run_dir} — run the backtest first")
    eq, led = _load(run_dir)
    out = Path(cfg.paths.reports) / run_id
    out.mkdir(parents=True, exist_ok=True)
    made = _plots(eq, out)

    s = mt.summarise(eq, led, cfg)
    rel = mt.rel_log_returns(eq)
    lines = [
        f"# Run `{run_id}` — gold-numeraire tear sheet",
        "",
        (f"Sessions: **{s['n_sessions']}** · from "
         f"{eq['session_date'].iloc[0].date()} to "
         f"{eq['session_date'].iloc[-1].date()}"),
        "",
        "## Headline (all in gold units)",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Terminal gold wealth | {s['terminal_gold_wealth']:.4f} |",
        f"| Annualised excess vs gold | {s['annualised_excess']:+.2%} |",
        f"| Information ratio | {s['information_ratio']:.2f} |",
        f"| Mean daily relative log return | {s['mean_daily_rel']:+.5f} |",
        f"| 90% stationary-bootstrap CI (daily) | [{s['ci_low']:+.5f}, {s['ci_high']:+.5f}] |",
        f"| Max relative drawdown | {s['max_rel_drawdown']:.2%} |",
        f"| Time under water | {s['time_under_water']:.1%} |",
        f"| Rolling 120d hit rate | {s['rolling_hit_rate_120d']:.2f} |",
        f"| Cost drag (cost / final wealth) | {s['cost_drag']:.2%} |",
        f"| Mean daily one-way turnover | {s['mean_turnover']:.2%} |",
        f"| Stock fill ratio | {s['fill_ratio']:.2%} |"
        if np.isfinite(s["fill_ratio"]) else "| Stock fill ratio | n/a |",
        f"| Stuck (blocked) order-days | {s['stuck_days']} |",
        "",
        "## Notes and caveats",
        "",
        "- Gold is marked with the daily series; the intraday gold clock is a known",
        "  approximation (BLUEPRINT §8.3), tested by the gold-clock shift sweep.",
        "- Positions are held in adjusted shares and marked with adjusted prices, so",
        "  dividends are credited at the ex-date (slightly optimistic: cash arrives later).",
        "- Entry costs are included: a 100% gold run ends below 1.0 by the purchase fee.",
        "- With one calendar year of data the acceptance thresholds cannot be proven;",
        "  see docs/GATES.md.",
        "",
        "## Figures",
        "",
    ]
    for f in made:
        lines.append(f"![{f}]({f})")
        lines.append("")
    if len(led):
        lines += ["## Execution summary", "",
                  f"- orders: {led['order_id'].nunique()}, slices: {len(led)}",
                  f"- fees: {led['fee'].sum():,.0f} rial, slippage: {led['slippage_cost'].sum():,.0f} rial",
                  "- fill status: " + ", ".join(
                      f"{k}={v}" for k, v in led["fill_status"].value_counts().items()),
                  ""]
    md = out / "report.md"
    md.write_text("\n".join(lines), encoding="utf-8")

    pd.DataFrame([s]).to_csv(out / "metrics.csv", index=False)
    rel.rename("rel_log_return").to_csv(out / "rel_returns.csv")
    return md
