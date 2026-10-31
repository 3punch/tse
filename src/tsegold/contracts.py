"""Data-contract validation for every table defined in BLUEPRINT.md §7.

Each contract is a Python dict describing required columns, dtypes, key
columns, sort order, and forbidden-null columns.  Violations raise
``ContractError`` with the table name, column, and a sample of offending
rows (G6).
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


class ContractError(ValueError):
    """Raised when a DataFrame violates its table contract."""

    def __init__(self, table: str, column: str, message: str, sample: pd.DataFrame | None = None):
        self.table = table
        self.column = column
        self.message = message
        self.sample = sample
        super().__init__(f"[{table}] column '{column}': {message}")


def _dtype_matches(series: pd.Series, expected: str) -> bool:
    """Check whether a pandas Series dtype matches the expected type string."""
    if expected == "int64":
        return pd.api.types.is_integer_dtype(series)
    if expected == "int32":
        return pd.api.types.is_integer_dtype(series) and series.dtype == np.int32
    if expected == "int16":
        return pd.api.types.is_integer_dtype(series) and series.dtype == np.int16
    if expected == "float64":
        return pd.api.types.is_float_dtype(series) and series.dtype == np.float64
    if expected == "float32":
        return pd.api.types.is_float_dtype(series) and series.dtype == np.float32
    if expected == "bool":
        return pd.api.types.is_bool_dtype(series)
    if expected == "str":
        return pd.api.types.is_string_dtype(series) or pd.api.types.is_object_dtype(series)
    if expected == "datetime[us, UTC]":
        return pd.api.types.is_datetime64_any_dtype(series)
    if expected == "date":
        return series.dtype == object or pd.api.types.is_datetime64_any_dtype(series)
    if expected == "list[str]":
        return series.dtype == object
    return True


def validate_table(df: pd.DataFrame, contract: dict[str, Any], table: str = "table") -> None:
    """Validate a DataFrame against its contract.

    Contract keys:
        columns        : dict of {col_name: expected_dtype_str}
        key            : list of key column names (must be unique, sorted, no nulls)
        forbidden_nulls: list of column names that must not be null
        sort_key       : list of column names defining sort order (default = key)

    Raises ContractError on the first violation found.
    """
    columns = contract.get("columns", {})
    key = contract.get("key", [])
    forbidden_nulls = contract.get("forbidden_nulls", [])
    sort_key = contract.get("sort_key", key)

    # 1. All required columns exist
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise ContractError(table, ", ".join(missing), "missing columns", df.head())

    # 2. Dtype checks
    for col, expected in columns.items():
        series = df[col]
        if not _dtype_matches(series, expected):
            bad = df.loc[[i for i in range(min(5, len(df)))]]
            raise ContractError(
                table, col, f"expected dtype {expected}, got {series.dtype}", bad
            )

    # 3. No nulls in key columns
    for col in key:
        if col in df.columns and df[col].isna().any():
            bad = df[df[col].isna()].head()
            raise ContractError(table, col, "forbidden null in key column", bad)

    # 4. No nulls in forbidden_nulls columns
    for col in forbidden_nulls:
        if col in df.columns and df[col].isna().any():
            bad = df[df[col].isna()].head()
            raise ContractError(table, col, "forbidden null", bad)

    # 5. Key uniqueness
    if key:
        dups = df[df.duplicated(subset=key, keep=False)]
        if len(dups) > 0:
            raise ContractError(table, ", ".join(key), "duplicate key values", dups.head())

    # 6. Sort order (ascending by sort_key)
    if sort_key and len(df) > 1:
        sorted_df = df.sort_values(sort_key, kind="mergesort")
        if not df[sort_key].equals(sorted_df[sort_key]):
            bad = df.head(10)
            raise ContractError(
                table, ", ".join(sort_key), "not sorted ascending by key", bad
            )


# ---------------------------------------------------------------------------
# Contract dicts for every §7 table
# ---------------------------------------------------------------------------

BARS_5M_CONTRACT = {
    "table": "bars_5m",
    "key": ["symbol", "ts_utc"],
    "columns": {
        "symbol": "str",
        "ts_utc": "datetime[us, UTC]",
        "open": "float32",
        "high": "float32",
        "low": "float32",
        "close": "float32",
        "volume": "float32",
        "trade_count": "int32",
        "available_at": "datetime[us, UTC]",
    },
    "forbidden_nulls": ["symbol", "ts_utc"],
}

INDEX_BARS_5M_CONTRACT = {
    "table": "index_bars_5m",
    "key": ["index_name", "ts_utc"],
    "columns": {
        "ts_utc": "datetime[us, UTC]",
        "session_date": "date",
        "index_name": "str",
        "open": "float32",
        "high": "float32",
        "low": "float32",
        "close": "float32",
    },
    "forbidden_nulls": ["index_name", "ts_utc"],
}

SESSIONS_CONTRACT = {
    "table": "sessions",
    "key": ["session_date"],
    "columns": {
        "session_date": "date",
        "is_trading_day": "bool",
        "preopen_ts_utc": "datetime[us, UTC]",
        "open_ts_utc": "datetime[us, UTC]",
        "close_ts_utc": "datetime[us, UTC]",
        "tal_start_ts_utc": "datetime[us, UTC]",
        "tal_end_ts_utc": "datetime[us, UTC]",
        "n_bars_expected": "int16",
        "band_pct_default": "float32",
        "source": "str",
    },
    "forbidden_nulls": ["session_date"],
}

SYMBOL_DAYS_CONTRACT = {
    "table": "symbol_days",
    "key": ["symbol", "session_date"],
    "columns": {
        "symbol": "str",
        "session_date": "date",
        "exec_px": "float32",
        "exec_value": "float32",
        "lock_up": "bool",
        "lock_dn": "bool",
        "adv20_value": "float32",
        "in_universe": "bool",
    },
    "forbidden_nulls": ["symbol", "session_date"],
}

MACRO_DAILY_CONTRACT = {
    "table": "macro_daily",
    "key": ["date"],
    "columns": {
        "date": "date",
        "gold_irr": "float64",
        "usd_irr": "float64",
        "gold_fund_price": "float64",
        "gold_fund_nav": "float64",
        "observation": "str",
        "available_at_utc": "datetime[us, UTC]",
        "unit_ok": "bool",
    },
    "forbidden_nulls": ["date"],
}

TG_EVENTS_CONTRACT = {
    "table": "tg_events",
    "key": ["channel_id", "msg_id"],
    "columns": {
        "channel_id": "int64",
        "msg_id": "int64",
        "published_utc": "datetime[us, UTC]",
        "available_utc": "datetime[us, UTC]",
        "text_clean": "str",
        "sentiment": "float32",
        "sentiment_source": "str",
        "dup_cluster": "int64",
        "dup_count": "int32",
        "is_first_in_cluster": "bool",
        "entities": "list[str]",
        "topics": "list[str]",
    },
    "forbidden_nulls": ["channel_id", "msg_id"],
}

TG_FEATURES_DAILY_CONTRACT = {
    "table": "tg_features_daily",
    "key": ["decision_ts", "entity_key"],
    "columns": {
        "decision_ts": "datetime[us, UTC]",
        "entity_key": "str",
    },
    "forbidden_nulls": ["decision_ts", "entity_key"],
}

CONTEXT_DAILY_CONTRACT = {
    "table": "context_daily",
    "key": ["decision_ts"],
    "columns": {
        "decision_ts": "datetime[us, UTC]",
    },
    "forbidden_nulls": ["decision_ts"],
}

PANEL_DAILY_CONTRACT = {
    "table": "panel_daily",
    "key": ["decision_ts", "symbol"],
    "columns": {
        "decision_ts": "datetime[us, UTC]",
        "symbol": "str",
        "session_date": "date",
        "in_universe": "bool",
        "tradable_prev": "bool",
    },
    "forbidden_nulls": ["decision_ts", "symbol"],
}

LABELS_CONTRACT = {
    "table": "labels",
    "key": ["decision_ts", "symbol"],
    "columns": {
        "decision_ts": "datetime[us, UTC]",
        "symbol": "str",
    },
    "forbidden_nulls": ["decision_ts", "symbol"],
}

OOS_PREDICTIONS_CONTRACT = {
    "table": "oos_predictions",
    "key": ["run_id", "decision_ts", "asset"],
    "columns": {
        "run_id": "str",
        "decision_ts": "datetime[us, UTC]",
        "asset": "str",
    },
    "forbidden_nulls": ["run_id", "decision_ts", "asset"],
}

RISK_FORECASTS_CONTRACT = {
    "table": "risk_forecasts",
    "key": ["run_id", "decision_ts"],
    "columns": {
        "run_id": "str",
        "decision_ts": "datetime[us, UTC]",
    },
    "forbidden_nulls": ["run_id", "decision_ts"],
}

WEIGHTS_CONTRACT = {
    "table": "weights",
    "key": ["run_id", "decision_ts", "asset"],
    "columns": {
        "run_id": "str",
        "decision_ts": "datetime[us, UTC]",
        "asset": "str",
    },
    "forbidden_nulls": ["run_id", "decision_ts", "asset"],
}

LEDGER_CONTRACT = {
    "table": "ledger",
    "key": ["run_id", "order_id", "slice_id"],
    "columns": {
        "run_id": "str",
        "order_id": "str",
        "slice_id": "int32",
    },
    "forbidden_nulls": ["run_id", "order_id"],
}

EQUITY_CONTRACT = {
    "table": "equity",
    "key": ["run_id", "session_date"],
    "columns": {
        "run_id": "str",
        "session_date": "date",
    },
    "forbidden_nulls": ["run_id", "session_date"],
}

ALL_CONTRACTS = {
    "bars_5m": BARS_5M_CONTRACT,
    "index_bars_5m": INDEX_BARS_5M_CONTRACT,
    "sessions": SESSIONS_CONTRACT,
    "symbol_days": SYMBOL_DAYS_CONTRACT,
    "macro_daily": MACRO_DAILY_CONTRACT,
    "tg_events": TG_EVENTS_CONTRACT,
    "tg_features_daily": TG_FEATURES_DAILY_CONTRACT,
    "context_daily": CONTEXT_DAILY_CONTRACT,
    "panel_daily": PANEL_DAILY_CONTRACT,
    "labels": LABELS_CONTRACT,
    "oos_predictions": OOS_PREDICTIONS_CONTRACT,
    "risk_forecasts": RISK_FORECASTS_CONTRACT,
    "weights": WEIGHTS_CONTRACT,
    "ledger": LEDGER_CONTRACT,
    "equity": EQUITY_CONTRACT,
}


def get_contract(table: str) -> dict[str, Any]:
    """Return the contract dict for a table name."""
    if table not in ALL_CONTRACTS:
        raise ContractError(table, "", f"unknown table '{table}'")
    return ALL_CONTRACTS[table]