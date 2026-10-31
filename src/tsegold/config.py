"""Typed configuration — pydantic v2 models mirroring BLUEPRINT.md §5 exactly.

Loader reads ``configs/default.yaml`` and accepts dotted-key overrides such as
``--set tse.participation_cap=0.03``.  Unknown keys raise.

Derived properties:
    kappa = 1 / kelly_fraction
    rotation_hurdle = gold vehicle -> stock -> gold vehicle fees
                      + two stock-side slippage terms (§8.3)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pydantic
import yaml

CONFIG_PATH = Path(__file__).resolve().parents[2] / "configs" / "default.yaml"


# ---------------------------------------------------------------------------
# Leaf models
# ---------------------------------------------------------------------------


class FeeSchedule(pydantic.BaseModel):
    buy: float
    sell: float
    half_spread: float = 0.0


class Slippage(pydantic.BaseModel):
    base_bps: float
    range_coef: float


class TSEFees(pydantic.BaseModel):
    stock: FeeSchedule
    fund: FeeSchedule
    gold_coin_or_gram: FeeSchedule
    usd: FeeSchedule


class Pessimism(pydantic.BaseModel):
    cost_mult: float
    fill_mult: float


class Bootstrap(pydantic.BaseModel):
    n_bootstrap: int
    block_length: int | None = None


# ---------------------------------------------------------------------------
# Section models
# ---------------------------------------------------------------------------


class Project(pydantic.BaseModel):
    seed: int
    tz_local: str


class Paths(pydantic.BaseModel):
    raw: str
    interim: str
    processed: str
    models: str
    runs: str
    reports: str


class Inputs(pydantic.BaseModel):
    bars_5m: str | None
    indices_5m: str | None
    bars_ts_tz: str | None = None  # timezone of naive raw ts columns (G13)
    telegram: str | None
    gold_series: str | None
    usd_series: str | None
    price_unit: str
    universe: str
    lexicon: str
    band_overrides: str
    # If a volume>0 bar falls outside [preopen, tal_end] or on Thu/Fri:
    #   stop   -> raise ValueError (default; future files)
    #   quarantine -> write rows to data/interim/quarantine_bars.parquet
    #                  and keep bars_5m clean
    outside_session_traded_policy: str = "stop"


class FallbackSession(pydantic.BaseModel):
    """Hours used only when the data is silent (BLUEPRINT.md §5, §8.1).

    tal_start / tal_end also drive is_tal inference for raw sources that
    carry no TAL flag (section 6: TAL 12:45-13:00, VERIFY).
    """

    preopen: str
    open: str
    close: str
    tal_start: str = "12:45"
    tal_end: str = "13:00"


class Calendar(pydantic.BaseModel):
    trading_weekdays: list[str]
    fallback_session: FallbackSession
    min_symbols_for_trading_day: float  # share of the universe with bars


class Universe(pydantic.BaseModel):
    min_listing_age_days: int


class Decision(pydantic.BaseModel):
    decision_time_local: str
    exec_window_minutes: int
    mark_price: str
    telegram_latency_minutes: int
    macro_available: str


class TSE(pydantic.BaseModel):
    band_pct_default: float
    # "vwap" (default) uses the previous session's volume-weighted closing
    # price as the band reference — the official payani price — instead of
    # the last 5-minute print, which is noisier and manufactured false
    # limit-locks and ex-dates.  "last" restores the old behaviour.
    ref_price_source: str = "vwap"
    lock_tolerance_ticks: int
    fees: TSEFees
    participation_cap: float
    adv_cap: float
    slippage: Slippage
    proceeds_reusable_same_day: bool
    cash_lag_days: int
    unfilled_buy_policy: str
    unfilled_sell_policy: str
    gold_exec_mode: str


class Assets(pydantic.BaseModel):
    gold_drift_halflife_days: int
    gold_vehicle: str
    gold_fee_class: str
    usd_tradable: bool
    cash_deposit_rate_annual: float


class Features(pydantic.BaseModel):
    return_windows_days: list[int]
    har_windows_days: list[int]
    news_half_lives_hours: list[int]
    min_history_days: int
    max_features: int
    news_shock_baseline_days: int


class Labels(pydantic.BaseModel):
    horizons_days: list[int]
    main_horizon: int
    vol_halflife_days: int
    clip_sigma: float
    ref_order_frac_adv: float
    lock_horizon_days: int
    lock_session_threshold: float


class CV(pydantic.BaseModel):
    min_train_days: int
    test_len_days: int
    step_days: int
    exec_lag_days: int
    embargo_days: int
    lockbox_days: int
    cpcv: bool


class Ridge(pydantic.BaseModel):
    alphas: list[float]


class LGBM(pydantic.BaseModel):
    objective: str
    n_estimators: int
    learning_rate: float
    num_leaves: int
    min_child_samples: int
    subsample: float
    colsample_bytree: float


class SeqNet(pydantic.BaseModel):
    window_days: int
    hidden: int
    heads: int
    layers: int
    dropout: float
    seeds: int


class Stack(pydantic.BaseModel):
    method: str


class Shrink(pydantic.BaseModel):
    lw_target: str
    eigen_clip: float


class Tuning(pydantic.BaseModel):
    optuna_trials_max: int


class Models(pydantic.BaseModel):
    ridge: Ridge
    lgbm: LGBM
    seqnet: SeqNet
    stack: Stack
    shrink: Shrink
    tuning: Tuning


class RiskStress(pydantic.BaseModel):
    news_shock_z_threshold: float
    lock_breadth_threshold: float


class Risk(pydantic.BaseModel):
    har_fit_window_days: int
    cov_halflife_days: int
    shrinkage: float
    stress: RiskStress


class Conviction(pydantic.BaseModel):
    p_beat_gold_min: float
    hurdle_bps: float


class Governor(pydantic.BaseModel):
    news_shock_z_max: float
    lock_breadth_max: float
    p_lock_dn_max: float


class Allocator(pydantic.BaseModel):
    kelly_fraction: float
    base_single_name_cap: float
    max_one_way_turnover: float
    lambda_turnover: float
    min_trade_frac: float
    conviction: Conviction
    governor: Governor


class BacktestPessimism(pydantic.BaseModel):
    cost_mult: float
    fill_mult: float
    latency_bars: int = 0
    band_shift: float = 0.0


class Backtest(pydantic.BaseModel):
    initial_wealth_rial: float
    warmup_days: int
    pessimism: BacktestPessimism
    baselines: list[str]


class Metrics(pydantic.BaseModel):
    trading_days_per_year: int
    rolling_windows_days: list[int]
    bootstrap: Bootstrap
    dsr_trials_log: str


class Acceptance(pydantic.BaseModel):
    bootstrap_ci_level: float
    min_rolling_hit_rate_120d: float
    max_rel_drawdown: float
    stress_cost_mult: float
    stress_fill_mult: float
    min_dsr: float
    max_pbo: float


# ---------------------------------------------------------------------------
# Top-level config
# ---------------------------------------------------------------------------


class Config(pydantic.BaseModel):
    project: Project
    paths: Paths
    inputs: Inputs
    calendar: Calendar
    universe: Universe
    decision: Decision
    tse: TSE
    assets: Assets
    features: Features
    labels: Labels
    cv: CV
    models: Models
    risk: Risk
    allocator: Allocator
    backtest: Backtest
    metrics: Metrics
    acceptance: Acceptance

    # ---- derived properties ----------------------------------------------

    @property
    def kappa(self) -> float:
        """1 / kelly_fraction."""
        return 1.0 / self.allocator.kelly_fraction

    @property
    def rotation_hurdle(self) -> float:
        """Gold vehicle -> stock -> gold vehicle fees plus two stock-side
        slippage terms (§8.3).

        Equals fund.sell + stock.buy + stock.sell + fund.buy
        + 2 * (slippage.base_bps / 1e4).
        """
        return (
            self.tse.fees.fund.sell
            + self.tse.fees.stock.buy
            + self.tse.fees.stock.sell
            + self.tse.fees.fund.buy
            + 2.0 * (self.tse.slippage.base_bps / 1e4)
        )

    # ---- loading ----------------------------------------------------------

    @classmethod
    def load(cls, config_path: Path | str = CONFIG_PATH, overrides: dict[str, Any] | None = None) -> Config:
        """Load config from YAML, apply dotted-key overrides, validate.

        Unknown keys in ``overrides`` raise ``KeyError``.
        """
        with open(config_path) as f:
            raw = yaml.safe_load(f)

        if overrides:
            raw = _apply_overrides(raw, overrides)

        return cls.model_validate(raw)


# ---------------------------------------------------------------------------
# Override application
# ---------------------------------------------------------------------------


def _apply_overrides(raw: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """Apply dotted-key overrides to a nested dict in place.

    Unknown keys raise KeyError.
    """
    import copy

    result = copy.deepcopy(raw)
    for dotted_key, value in overrides.items():
        parts = dotted_key.split(".")
        _set_nested(result, parts, value)
    return result


def _set_nested(d: dict[str, Any], parts: list[str], value: Any) -> None:
    """Set ``d[parts[0]][parts[1]]...`` = value, creating intermediate dicts.

    Raises KeyError if an intermediate key is missing (unknown override key).
    """
    key = parts[0]
    if key not in d:
        raise KeyError(f"unknown config key: {'.'.join(parts)}")
    if len(parts) == 1:
        d[key] = value
    else:
        if not isinstance(d[key], dict):
            raise KeyError(
                f"cannot override '{'.'.join(parts)}': parent '{key}' is not a section"
            )
        _set_nested(d[key], parts[1:], value)