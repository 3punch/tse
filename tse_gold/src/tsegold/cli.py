"""Typer CLI. Every Makefile target maps to a command (BLUEPRINT §4).

P0.1 ships the skeleton. Commands that need market logic raise
NotImplementedError until their module task is done.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from tsegold.config import load_config
from tsegold.logging_utils import seed_everything, setup_logging

app = typer.Typer(help="TSE gold-numeraire portfolio system.", no_args_is_help=True)

DEFAULT_CONFIG = Path("configs") / "default.yaml"
ConfigOpt = Annotated[Path, typer.Option("--config", help="Path to the YAML config.")]
SetOpt = Annotated[
    list[str] | None,
    typer.Option("--set", help="Override key.path=value. Repeatable."),
]


def _boot(config: Path, overrides: list[str] | None):  # type: ignore[no-untyped-def]
    setup_logging()
    cfg = load_config(config, overrides)
    seed_everything(cfg.project.seed)
    return cfg


def _todo(stage: str) -> None:
    raise NotImplementedError(f"'{stage}' is not implemented yet (see BLUEPRINT §9)")


@app.command()
def check(config: ConfigOpt = DEFAULT_CONFIG, set_: SetOpt = None) -> None:
    """Validate the config and report the resolved project settings."""
    cfg = _boot(config, set_)
    typer.echo(f"config ok: seed={cfg.project.seed} tz={cfg.project.tz_local}")


@app.command()
def inspect(config: ConfigOpt = DEFAULT_CONFIG, set_: SetOpt = None) -> None:
    """Profile raw inputs (P0.4). Not yet implemented."""
    _boot(config, set_)
    _todo("inspect")


@app.command()
def audit(config: ConfigOpt = DEFAULT_CONFIG, set_: SetOpt = None) -> None:
    """Write reports/data_audit.md (P0.4). Not yet implemented."""
    _boot(config, set_)
    _todo("audit")


@app.command()
def data(
    config: ConfigOpt = DEFAULT_CONFIG,
    set_: SetOpt = None,
) -> None:
    """raw -> interim tables (P0.4). All paths come from the config (G3)."""
    import hashlib
    from glob import glob

    from tsegold.data_preprocessing import run_data_stage

    cfg = _boot(config, set_)
    cfg_hash = hashlib.sha256(config.read_bytes()).hexdigest()
    bar_paths = sorted(Path(p) for p in glob(cfg.inputs.bars_5m))
    if not bar_paths:
        raise typer.BadParameter(f"no parquet files match inputs.bars_5m={cfg.inputs.bars_5m!r}")
    summary = run_data_stage(
        bar_paths=bar_paths,
        market_daily_path=Path(cfg.inputs.market_daily),
        gold_series_id=cfg.assets.gold_series_id,
        usd_series_id=cfg.assets.usd_series_id,
        universe_path=Path(cfg.files.universe),
        band_path=Path(cfg.files.band_overrides),
        out_dir=Path(cfg.paths.interim),
        cfg=cfg,
        config_hash=cfg_hash,
        repo=Path("."),
    )
    typer.echo(str(summary))


@app.command()
def features(config: ConfigOpt = DEFAULT_CONFIG, set_: SetOpt = None) -> None:
    """interim -> processed features (P1.2). Not yet implemented."""
    _boot(config, set_)
    _todo("features")


@app.command()
def labels(config: ConfigOpt = DEFAULT_CONFIG, set_: SetOpt = None) -> None:
    """Executable labels (P1.3). Not yet implemented."""
    _boot(config, set_)
    _todo("labels")


@app.command()
def train(
    stage: Annotated[str, typer.Option("--stage")] = "A",
    run_id: Annotated[str, typer.Option("--run-id")] = "dev",
    config: ConfigOpt = DEFAULT_CONFIG,
    set_: SetOpt = None,
) -> None:
    """Walk-forward training (P1.4). Not yet implemented."""
    _boot(config, set_)
    _todo(f"train --stage {stage} --run-id {run_id}")


@app.command()
def risk(config: ConfigOpt = DEFAULT_CONFIG, set_: SetOpt = None) -> None:
    """Risk forecasts (P2.1). Not yet implemented."""
    _boot(config, set_)
    _todo("risk")


@app.command()
def allocate(config: ConfigOpt = DEFAULT_CONFIG, set_: SetOpt = None) -> None:
    """Allocator weights (P2.2). Not yet implemented."""
    _boot(config, set_)
    _todo("allocate")


@app.command()
def backtest(config: ConfigOpt = DEFAULT_CONFIG, set_: SetOpt = None) -> None:
    """Execution simulator (P0.5). Not yet implemented."""
    _boot(config, set_)
    _todo("backtest")


@app.command()
def report(config: ConfigOpt = DEFAULT_CONFIG, set_: SetOpt = None) -> None:
    """Tear sheets (P0.6). Not yet implemented."""
    _boot(config, set_)
    _todo("report")


if __name__ == "__main__":
    app()
