"""Tests for P0.1: config, contracts, manifests. Written before the implementation (G7)."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import polars as pl
import pytest
from pydantic import ValidationError

from tsegold.config import Config, load_config, rotation_hurdle
from tsegold.contracts import CONTRACTS, ContractError, validate_table
from tsegold.manifest import read_manifest, write_manifest

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_YAML = ROOT / "configs" / "default.yaml"


# ---------- config ----------

def test_defaults_load() -> None:
    cfg = load_config(DEFAULT_YAML)
    assert isinstance(cfg, Config)
    assert cfg.project.seed == 42
    assert cfg.project.tz_local == "Asia/Tehran"
    assert cfg.labels.main_horizon == 3


def test_unknown_key_fails(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    text = DEFAULT_YAML.read_text(encoding="utf-8")
    bad.write_text(text + "\nnot_a_real_section: {x: 1}\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_config(bad)


def test_override_works() -> None:
    cfg = load_config(DEFAULT_YAML, overrides=["tse.participation_cap=0.03"])
    assert cfg.tse.participation_cap == pytest.approx(0.03)


def test_override_unknown_key_fails() -> None:
    with pytest.raises(KeyError):
        load_config(DEFAULT_YAML, overrides=["tse.no_such_knob=1"])


def test_kappa_derived() -> None:
    cfg = load_config(DEFAULT_YAML)
    assert cfg.allocator.kappa == pytest.approx(1.0 / 0.33)


def test_tal_window_loads_and_is_ordered() -> None:
    cfg = load_config(DEFAULT_YAML)
    start = dt.time.fromisoformat(cfg.calendar.tal_window["start"])
    end = dt.time.fromisoformat(cfg.calendar.tal_window["end"])
    assert start == dt.time(12, 45)
    assert end == dt.time(13, 0)
    assert start < end


def test_tal_window_override() -> None:
    override = 'calendar.tal_window={start: "12:50", end: "13:00"}'
    cfg = load_config(DEFAULT_YAML, overrides=[override])
    assert cfg.calendar.tal_window["start"] == "12:50"


def test_rotation_hurdle_default() -> None:
    # gold fund -> stock -> gold fund, default fees, two stock-side slippage terms.
    cfg = load_config(DEFAULT_YAML)
    expected = 0.0148595 + 2 * 5e-4
    assert rotation_hurdle(cfg) == pytest.approx(expected, abs=1e-9)


# ---------- contracts ----------

def _good_bars() -> pl.DataFrame:
    return pl.DataFrame(
        {
            "symbol": ["A", "A", "B"],
            "ts_utc": [
                dt.datetime(2026, 10, 18, 6, 0, tzinfo=dt.UTC),
                dt.datetime(2026, 10, 18, 6, 5, tzinfo=dt.UTC),
                dt.datetime(2026, 10, 18, 6, 0, tzinfo=dt.UTC),
            ],
            "close": [1.0, 1.1, 2.0],
        }
    ).with_columns(pl.col("close").cast(pl.Float32))


MINI_CONTRACT = {
    "key": ["symbol", "ts_utc"],
    "columns": {"symbol": pl.Utf8, "ts_utc": pl.Datetime("us", "UTC"), "close": pl.Float32},
    "non_null": ["symbol", "ts_utc"],
}


def test_validate_accepts_good_table() -> None:
    validate_table(_good_bars(), MINI_CONTRACT, name="mini")


def test_validate_catches_wrong_dtype() -> None:
    df = _good_bars().with_columns(pl.col("close").cast(pl.Float64))
    with pytest.raises(ContractError, match="close"):
        validate_table(df, MINI_CONTRACT, name="mini")


def test_validate_catches_duplicate_key() -> None:
    df = pl.concat([_good_bars(), _good_bars().head(1)])
    with pytest.raises(ContractError, match="duplicate"):
        validate_table(df, MINI_CONTRACT, name="mini")


def test_validate_catches_unsorted_key() -> None:
    df = _good_bars().sort("ts_utc", descending=True)
    with pytest.raises(ContractError, match="sort"):
        validate_table(df, MINI_CONTRACT, name="mini")


def test_validate_catches_forbidden_null() -> None:
    df = _good_bars().with_columns(
        pl.when(pl.col("symbol") == "B").then(None).otherwise(pl.col("symbol")).alias("symbol")
    )
    with pytest.raises(ContractError, match="null"):
        validate_table(df, MINI_CONTRACT, name="mini")


def test_contract_error_includes_sample() -> None:
    df = _good_bars().with_columns(pl.col("close").cast(pl.Float64))
    with pytest.raises(ContractError) as info:
        validate_table(df, MINI_CONTRACT, name="mini")
    assert "mini" in str(info.value)


def test_all_blueprint_tables_have_contracts() -> None:
    for name in [
        "bars_5m", "sessions", "symbol_days", "macro_daily", "tg_events",
        "tg_features_daily", "context_daily", "panel_daily", "labels",
        "oos_predictions", "risk_forecasts", "weights", "ledger", "equity", "trials",
    ]:
        assert name in CONTRACTS, name


# ---------- manifests ----------

def test_manifest_hash_stable(tmp_path: Path) -> None:
    out = tmp_path / "t.parquet"
    df = _good_bars()
    df.write_parquet(out)
    m1 = write_manifest(out, input_paths=[], config_hash="abc", df=df, key=["symbol", "ts_utc"])
    m2 = write_manifest(out, input_paths=[], config_hash="abc", df=df, key=["symbol", "ts_utc"])
    assert m1["config_hash"] == m2["config_hash"]
    assert m1["row_count"] == 3
    assert read_manifest(out)["row_count"] == 3
    j = json.loads((tmp_path / "t.parquet.manifest.json").read_text(encoding="utf-8"))
    assert j["row_count"] == 3
