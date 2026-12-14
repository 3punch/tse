"""Data contracts (BLUEPRINT §7, G6).

Each table is described by a dict: key columns (must be unique and sorted),
expected columns with dtypes, and forbidden-null columns. validate_table
fails loudly with the table name, the column, and a sample of bad rows.
Never silently drops or fills (G6).
"""

from __future__ import annotations

from typing import Any

import polars as pl


class ContractError(ValueError):
    """Raised when a table violates its data contract."""


def _sample(df: pl.DataFrame, mask: pl.Series | None = None, n: int = 3) -> str:
    view = df if mask is None else df.filter(mask)
    return str(view.head(n).to_dicts())


def validate_table(df: pl.DataFrame, contract: dict[str, Any], name: str) -> None:
    """Validate columns, dtypes, key uniqueness, sort order and nulls."""
    columns: dict[str, Any] = contract["columns"]
    key: list[str] = contract["key"]
    non_null: list[str] = contract.get("non_null", key)

    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise ContractError(f"[{name}] missing columns: {missing}")

    for col, dtype in columns.items():
        actual = df.schema[col]
        if actual != dtype:
            raise ContractError(
                f"[{name}] column {col!r} has dtype {actual}, expected {dtype}"
            )

    for col in non_null:
        n_null = df.get_column(col).null_count()
        if n_null:
            mask = pl.col(col).is_null()
            raise ContractError(
                f"[{name}] {n_null} null value(s) in key/forbidden-null column "
                f"{col!r}; sample: {_sample(df, df.select(mask).to_series())}"
            )

    if df.height == 0:
        return

    dup_mask = df.select(pl.struct(key).is_duplicated()).to_series()
    if dup_mask.any():
        raise ContractError(
            f"[{name}] duplicate key {key}; sample: {_sample(df, dup_mask)}"
        )

    sorted_ok = df.select(pl.struct(key).is_sorted()).item() if df.height > 1 else True
    if not sorted_ok:
        raise ContractError(f"[{name}] rows are not sorted ascending by key {key} (sort order)")


# ----- contracts for every table in BLUEPRINT §7 -----
# Only the key, dtype and null rules are encoded here. Stage-specific extras
# (e.g. the 5-minute bar OHLC checks) are added when those stages are built.

_UTC = pl.Datetime("us", "UTC")

CONTRACTS: dict[str, dict[str, Any]] = {
    "bars_5m": {
        "key": ["symbol", "ts_utc"],
        "columns": {
            "ts_utc": _UTC, "session_date": pl.Date, "symbol": pl.Categorical,
            "open": pl.Float32, "high": pl.Float32, "low": pl.Float32, "close": pl.Float32,
            "volume": pl.Float32, "value": pl.Float32, "value_is_approx": pl.Boolean,
            "trade_count": pl.Int32, "ref_price": pl.Float32, "lo": pl.Float32,
            "hi": pl.Float32, "locked_up": pl.Boolean, "locked_down": pl.Boolean,
            "adj_factor": pl.Float32, "is_tal": pl.Boolean,
        },
    },
    "index_bars_5m": {
        "key": ["index_name", "ts_utc"],
        "columns": {
            "ts_utc": _UTC, "session_date": pl.Date, "index_name": pl.Categorical,
            "open": pl.Float32, "high": pl.Float32, "low": pl.Float32, "close": pl.Float32,
        },
    },
    "sessions": {
        "key": ["session_date"],
        "columns": {
            "session_date": pl.Date, "is_trading_day": pl.Boolean,
            "preopen_ts_utc": _UTC, "open_ts_utc": _UTC, "close_ts_utc": _UTC,
            "tal_start_ts_utc": _UTC, "tal_end_ts_utc": _UTC,
            "n_bars_expected": pl.Int16, "band_pct_default": pl.Float32, "source": pl.Utf8,
        },
        "non_null": ["session_date", "is_trading_day", "source"],
    },
    "symbol_days": {
        "key": ["symbol", "session_date"],
        "columns": {
            "symbol": pl.Categorical, "session_date": pl.Date,
            "available_at_utc": _UTC, "tradable": pl.Boolean, "halted": pl.Boolean,
            "n_bars": pl.Int16, "volume": pl.Float32, "value": pl.Float32,
            "trade_count": pl.Float32, "open_raw": pl.Float32, "high_raw": pl.Float32,
            "low_raw": pl.Float32, "close_last_raw": pl.Float32, "close_ref": pl.Float32,
            "vwap_day": pl.Float32, "exec_px": pl.Float32, "exec_value": pl.Float32,
            "lock_frac_up": pl.Float32, "lock_frac_down": pl.Float32,
            "locked_up_window": pl.Boolean, "locked_down_window": pl.Boolean,
            "first_trade_ts_utc": _UTC, "adv20_value": pl.Float32, "in_universe": pl.Boolean,
        },
        "non_null": ["symbol", "session_date", "available_at_utc"],
    },
    "macro_daily": {
        "key": ["date"],
        "columns": {
            "date": pl.Date, "gold_irr": pl.Float64, "usd_irr": pl.Float64,
            "gold_fund_price": pl.Float64, "gold_fund_nav": pl.Float64,
            "observation": pl.Utf8, "available_at_utc": _UTC, "unit_ok": pl.Boolean,
        },
        "non_null": ["date", "gold_irr", "usd_irr", "available_at_utc"],
    },
    "tg_events": {
        "key": ["channel_id", "msg_id"],
        "columns": {
            "channel_id": pl.Int64, "msg_id": pl.Int64, "published_utc": _UTC,
            "available_utc": _UTC, "text_clean": pl.Utf8, "sentiment": pl.Float32,
            "sentiment_source": pl.Utf8, "dup_cluster": pl.Int64, "dup_count": pl.Int32,
            "is_first_in_cluster": pl.Boolean,
            "entities": pl.List(pl.Utf8), "topics": pl.List(pl.Utf8),
        },
        "non_null": ["channel_id", "msg_id", "published_utc", "available_utc"],
    },
    "tg_features_daily": {
        "key": ["decision_ts", "entity_key"],
        "columns": {"decision_ts": _UTC, "entity_key": pl.Utf8},
    },
    "context_daily": {
        "key": ["decision_ts"],
        "columns": {"decision_ts": _UTC},
    },
    "panel_daily": {
        "key": ["decision_ts", "symbol"],
        "columns": {
            "decision_ts": _UTC, "session_date": pl.Date, "symbol": pl.Categorical,
            "in_universe": pl.Boolean, "tradable_prev": pl.Boolean,
        },
    },
    "labels": {
        "key": ["decision_ts", "symbol"],
        "columns": {"decision_ts": _UTC, "symbol": pl.Categorical},
    },
    "oos_predictions": {
        "key": ["run_id", "decision_ts", "asset", "h"],
        "columns": {
            "run_id": pl.Utf8, "fold": pl.Int32, "decision_ts": _UTC, "asset": pl.Utf8,
            "h": pl.Int16, "mu_raw": pl.Float32, "q10": pl.Float32, "q50": pl.Float32,
            "q90": pl.Float32, "p_beat_gold": pl.Float32, "p_lock_dn": pl.Float32,
            "disagreement": pl.Float32, "model_version": pl.Utf8,
        },
    },
    "risk_forecasts": {
        "key": ["run_id", "decision_ts"],
        "columns": {
            "run_id": pl.Utf8, "decision_ts": _UTC,
            "asset_order": pl.List(pl.Utf8), "sigma_irr": pl.List(pl.Float32),
            "cov_goldrel_flat": pl.List(pl.Float32), "lock_breadth": pl.Float32,
            "corr_avg": pl.Float32, "news_shock_z": pl.Float32, "stress_score": pl.Float32,
        },
    },
    "weights": {
        "key": ["run_id", "decision_ts", "asset"],
        "columns": {
            "run_id": pl.Utf8, "decision_ts": _UTC, "asset": pl.Utf8,
            "w_prev": pl.Float32, "w_target": pl.Float32, "cap": pl.Float32,
            "conviction": pl.Float32, "buy_ok": pl.Boolean, "sell_ok": pl.Boolean,
            "reason_codes": pl.List(pl.Utf8),
        },
    },
    "ledger": {
        "key": ["run_id", "order_id", "slice_id"],
        "columns": {
            "run_id": pl.Utf8, "order_id": pl.Int64, "slice_id": pl.Int32,
            "session_date": pl.Date, "asset": pl.Utf8, "side": pl.Utf8,
            "bar_ts_utc": _UTC, "qty": pl.Float64, "price": pl.Float64,
            "value": pl.Float64, "fee": pl.Float64, "slippage_cost": pl.Float64,
            "fill_status": pl.Utf8, "stuck": pl.Boolean,
        },
    },
    "equity": {
        "key": ["run_id", "session_date"],
        "columns": {
            "run_id": pl.Utf8, "session_date": pl.Date, "wealth_rial": pl.Float64,
            "gold_price": pl.Float64, "wealth_gold": pl.Float64, "cost_cum": pl.Float64,
            "turnover_oneway": pl.Float64, "n_stuck": pl.Int32, "cash_pending": pl.Float64,
        },
    },
    "trials": {
        "key": ["timestamp", "params_hash"],
        "columns": {
            "timestamp": _UTC, "model": pl.Utf8, "params_hash": pl.Utf8,
            "inner_score": pl.Float64, "n_trials_so_far": pl.Int64,
        },
    },
}


# ---------------------------------------------------------------------------
# Names the older research tree used (`src/tsegold/contracts.py`)
#
# Both trees describe the same §7 tables; they only differ in how the mapping
# and the per-table constant are named. Keeping both spellings means a test or
# caller moved between the trees does not break on an import.
#
# `ALL_CONTRACTS` is the *complete* set for this tree, so it includes `trials`
# (the trials journal this copy added). Anything that asserts an exact set of
# fifteen tables is describing the older tree, not this one.
# ---------------------------------------------------------------------------

BARS_5M_CONTRACT = CONTRACTS["bars_5m"]
ALL_CONTRACTS: dict[str, dict[str, Any]] = dict(CONTRACTS)


def get_contract(table: str) -> dict[str, Any]:
    """Return the contract dict for a table name."""
    if table not in ALL_CONTRACTS:
        raise ContractError(table, "", f"unknown table '{table}'")
    return ALL_CONTRACTS[table]
