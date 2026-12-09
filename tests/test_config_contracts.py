"""Tests for config loading, contract validation, and manifests (P0.1).

Written first, per BLUEPRINT.md §9 TASK P0.1.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tsegold.config import Config
from tsegold.contracts import (
    ALL_CONTRACTS,
    BARS_5M_CONTRACT,
    ContractError,
    validate_table,
)
from tsegold.manifest import hash_dataframe, manifest_hash, write_manifest

# ---------------------------------------------------------------------------
# Config tests
# ---------------------------------------------------------------------------

def test_defaults_load():
    """Config loads from configs/default.yaml without overrides."""
    cfg = Config.load()
    assert cfg is not None
    assert cfg.project.seed == 42
    assert cfg.tse.band_pct_default == 0.05  # corrected from 3%: see data_audit §4
    assert cfg.tse.ref_price_source == "vwap"


def test_unknown_key_fails():
    """Unknown override key raises KeyError."""
    with pytest.raises(KeyError):
        Config.load(overrides={"tse.unknown_key": 0.5})


def test_unknown_top_level_key_fails():
    """Unknown top-level key raises KeyError."""
    with pytest.raises(KeyError):
        Config.load(overrides={"nonexistent_section.foo": 1})


def test_override_works():
    """Dotted-key override replaces the value."""
    cfg = Config.load(overrides={"tse.participation_cap": 0.03})
    assert cfg.tse.participation_cap == 0.03


def test_override_nested_float():
    """Override a nested float value."""
    cfg = Config.load(overrides={"tse.slippage.base_bps": 10.0})
    assert cfg.tse.slippage.base_bps == 10.0


def test_kappa_derived():
    """kappa = 1 / kelly_fraction."""
    cfg = Config.load()
    expected = 1.0 / cfg.allocator.kelly_fraction
    assert abs(cfg.kappa - expected) < 1e-12


def test_rotation_hurdle_default():
    """rotation_hurdle = 0.0148595 + 2 * 5e-4 within 1e-9."""
    cfg = Config.load()
    expected = 0.0148595 + 2 * 5e-4
    assert abs(cfg.rotation_hurdle - expected) < 1e-9


def test_rotation_hurdle_after_override():
    """rotation_hurdle reflects changed slippage base_bps (in basis points)."""
    cfg = Config.load(overrides={"tse.slippage.base_bps": 10.0})
    base = (
        cfg.tse.fees.fund.sell
        + cfg.tse.fees.stock.buy
        + cfg.tse.fees.stock.sell
        + cfg.tse.fees.fund.buy
    )
    expected = base + 2.0 * (10.0 / 1e4)
    assert abs(cfg.rotation_hurdle - expected) < 1e-9


# ---------------------------------------------------------------------------
# Contract validation tests
# ---------------------------------------------------------------------------

def _make_bars_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "symbol": ["A", "A", "B"],
            "ts_utc": pd.to_datetime(
                ["2024-01-01 09:00", "2024-01-01 09:05", "2024-01-01 09:00"],
                utc=True,
            ),
            "open": np.array([100.0, 101.0, 200.0], dtype=np.float32),
            "high": np.array([101.0, 102.0, 201.0], dtype=np.float32),
            "low": np.array([99.0, 100.0, 199.0], dtype=np.float32),
            "close": np.array([100.5, 101.5, 200.5], dtype=np.float32),
            "volume": np.array([1000.0, 1100.0, 900.0], dtype=np.float32),
            "trade_count": np.array([10, 11, 9], dtype=np.int32),
            "available_at": pd.to_datetime(
                ["2024-01-01 09:01", "2024-01-01 09:06", "2024-01-01 09:01"],
                utc=True,
            ),
        }
    )


def test_validate_table_passes():
    """A well-formed bars_5m frame passes validation."""
    df = _make_bars_df()
    validate_table(df, BARS_5M_CONTRACT, table="bars_5m")


def test_validate_table_wrong_dtype():
    """Wrong dtype on a column raises ContractError."""
    df = _make_bars_df()
    df["volume"] = df["volume"].astype("int64")  # expected float32
    with pytest.raises(ContractError):
        validate_table(df, BARS_5M_CONTRACT, table="bars_5m")


def test_validate_table_duplicate_key():
    """Duplicate key values raise ContractError."""
    df = _make_bars_df()
    df = pd.concat([df, df.iloc[:1]], ignore_index=True)  # duplicate (A, ts)
    with pytest.raises(ContractError):
        validate_table(df, BARS_5M_CONTRACT, table="bars_5m")


def test_validate_table_unsorted_key():
    """Unsorted key raises ContractError."""
    df = _make_bars_df()
    df = df.iloc[[2, 0, 1]].reset_index(drop=True)  # unsorted by (symbol, ts_utc)
    with pytest.raises(ContractError):
        validate_table(df, BARS_5M_CONTRACT, table="bars_5m")


def test_validate_table_forbidden_null():
    """Null in a key column raises ContractError."""
    df = _make_bars_df()
    df.loc[0, "symbol"] = None
    with pytest.raises(ContractError):
        validate_table(df, BARS_5M_CONTRACT, table="bars_5m")


def test_validate_table_missing_column():
    """Missing required column raises ContractError."""
    df = _make_bars_df()
    df = df.drop(columns=["volume"])
    with pytest.raises(ContractError):
        validate_table(df, BARS_5M_CONTRACT, table="bars_5m")


# ---------------------------------------------------------------------------
# Manifest tests
# ---------------------------------------------------------------------------

def test_manifest_hash_stable():
    """Same inputs produce the same manifest hash."""
    df = _make_bars_df()
    h1 = hash_dataframe(df)
    h2 = hash_dataframe(df.copy())
    assert h1 == h2


def test_write_manifest_stable():
    """write_manifest produces stable output across calls."""
    import os
    import tempfile

    df = _make_bars_df()
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "test_table.parquet")
        df.to_parquet(p, index=False)
        m1 = write_manifest(
            table="bars_5m",
            path=p,
            input_files=[p],
            config_hash="abc123",
            row_count=len(df),
            key_min="A|2024-01-01",
            key_max="B|2024-01-01",
        )
        m2 = write_manifest(
            table="bars_5m",
            path=p,
            input_files=[p],
            config_hash="abc123",
            row_count=len(df),
            key_min="A|2024-01-01",
            key_max="B|2024-01-01",
        )
        assert manifest_hash(m1) == manifest_hash(m2)


def test_all_contracts_defined():
    """Every §7 table has a contract."""
    expected = {
        "bars_5m", "index_bars_5m", "sessions", "symbol_days", "macro_daily",
        "tg_events", "tg_features_daily", "context_daily",
        "panel_daily", "labels", "oos_predictions",
        "risk_forecasts", "weights", "ledger", "equity",
    }
    assert set(ALL_CONTRACTS.keys()) == expected

def test_compose_binds_web_to_loopback_by_default():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    txt = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "${BIND_HOST:-127.0.0.1}:${PORT:-8000}:8000" in txt
    assert "${PORT:-8000}:8000" not in txt.replace(
        "${BIND_HOST:-127.0.0.1}:${PORT:-8000}:8000", "")



def test_workbench_exposes_data_freshness_badge():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    html = (root / "live" / "static" / "index.html").read_text(encoding="utf-8")
    js = (root / "live" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'id="freshness-badge"' in html
    # The simplified view derives the badge from the analysis snapshot date.
    assert "freshness-badge" in js
