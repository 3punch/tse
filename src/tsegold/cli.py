"""CLI — typer commands for every Makefile target.

Implemented: inspect, data, backtest, baselines, report.
Later milestones raise NotImplementedError.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import typer

from tsegold import backtester as bt
from tsegold import data_preprocessing as dp
from tsegold import metrics as mt
from tsegold import report as rp
from tsegold.config import Config

app = typer.Typer(name="tsegold", help="TSE gold-numeraire portfolio system")


def _cfg(set_: list[str] | None):
    """Config with dotted-key overrides from repeated ``--set k=v`` flags."""
    overrides: dict[str, object] = {}
    for item in set_ or []:
        if "=" not in item:
            raise typer.BadParameter(f"--set expects k=v, got {item!r}")
        k, v = item.split("=", 1)
        if v.lower() in ("true", "false"):
            parsed: object = v.lower() == "true"
        else:
            try:
                parsed = float(v) if ("." in v or "e" in v.lower()) else int(v)
            except ValueError:
                parsed = v
        overrides[k.strip()] = parsed
    return Config.load(overrides=overrides)


def _interim(cfg):
    d = Path(cfg.paths.interim)
    need = ["bars_5m", "symbol_days", "sessions"]
    missing = [n for n in need if not (d / f"{n}.parquet").exists()]
    if missing:
        raise typer.BadParameter(f"missing interim tables {missing} — run `tsegold data`")
    bars = pd.read_parquet(d / "bars_5m.parquet")
    sd = pd.read_parquet(d / "symbol_days.parquet")
    sess = pd.read_parquet(d / "sessions.parquet")
    macro_path = d / "macro_daily.parquet"
    macro = pd.read_parquet(macro_path) if macro_path.exists() else None
    return bars, sd, sess, macro


@app.command()
def inspect(write_data_notes: bool = typer.Option(False, "--write-data-notes")):
    """Audit raw inputs and write docs/DATA_NOTES.md (P0.4 STEP 1)."""
    cfg = Config.load()
    questions = dp.inspect_inputs(cfg, write_data_notes=write_data_notes)
    if questions:
        raise typer.Exit(code=1)


@app.command()
def data(
    bars_ts_tz: str | None = typer.Option(
        None, "--bars-ts-tz",
        help="timezone of naive raw bars ts (G13), e.g. Asia/Tehran"),
):
    """Run data preprocessing (P0.4)."""
    cfg = Config.load()
    dp.run_data(cfg, bars_ts_tz=bars_ts_tz or cfg.inputs.bars_ts_tz)


@app.command()
def backtest(
    weights: str | None = typer.Option(None, "--weights", help="weights.parquet path"),
    baseline: str | None = typer.Option(None, "--baseline"),
    run_id: str = typer.Option("default", "--run-id"),
    set_: list[str] = typer.Option(None, "--set", help="dotted config override k=v"),
):
    """Run the execution simulator (P0.5)."""
    cfg = _cfg(set_)
    bars, sd, sess, macro = _interim(cfg)
    if baseline:
        w = bt.generate_baseline(baseline, sd, macro, sess, bars, cfg)
    elif weights:
        w = pd.read_parquet(weights)
    else:
        raise typer.BadParameter("pass --baseline or --weights")
    led, eq = bt.run_and_write(w, bars, sd, macro, sess, cfg, run_id)
    s = mt.summarise(eq, led, cfg)
    typer.echo(f"{run_id}: sessions={s['n_sessions']} "
               f"terminal_gold={s['terminal_gold_wealth']:.4f} "
               f"IR={s['information_ratio']:.2f} "
               f"cost={eq['cost_cum'].iloc[-1]:,.0f} rial")


@app.command()
def baselines(
    run_id_prefix: str = typer.Option("baseline", "--prefix"),
    set_: list[str] = typer.Option(None, "--set"),
):
    """Run every §8.9 baseline through the same simulator and compare."""
    cfg = _cfg(set_)
    bars, sd, sess, macro = _interim(cfg)
    rows = []
    for name in bt.BASELINES:
        w = bt.generate_baseline(name, sd, macro, sess, bars, cfg)
        led, eq = bt.run_and_write(w, bars, sd, macro, sess, cfg,
                                   f"{run_id_prefix}_{name}")
        s = mt.summarise(eq, led, cfg)
        s["baseline"] = name
        rows.append(s)
        typer.echo(f"{name:24s} terminal_gold={s['terminal_gold_wealth']:.4f} "
                   f"IR={s['information_ratio']:+.2f} maxDD={s['max_rel_drawdown']:.2%}")
    df = pd.DataFrame(rows).set_index("baseline")
    out = Path(cfg.paths.reports) / f"{run_id_prefix}_comparison.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out)
    typer.echo(f"wrote {out}")


@app.command()
def report(
    run_id: str = typer.Option("default", "--run-id"),
    set_: list[str] = typer.Option(None, "--set"),
):
    """Build the tear sheet (P0.6)."""
    cfg = _cfg(set_)
    md = rp.generate_report(run_id, cfg)
    typer.echo(f"wrote {md}")


@app.command()
def features():
    """Build features (M1)."""
    raise NotImplementedError("feature_engineering")


@app.command()
def labels():
    """Build labels (M1)."""
    raise NotImplementedError("labels")


@app.command()
def train():
    """Train models (M1)."""
    raise NotImplementedError("model_training")


@app.command()
def risk():
    """Build risk forecasts (M2)."""
    raise NotImplementedError("risk_models")


@app.command()
def allocate():
    """Build portfolio weights (M2)."""
    raise NotImplementedError("portfolio_allocator")


if __name__ == "__main__":
    app()
