"""Typed configuration (BLUEPRINT §5, G3).

Every knob lives in configs/default.yaml and is read through these models.
Unknown keys raise. Derived values (kappa, rotation hurdle) are properties,
so they cannot drift from the source fields.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict

#: This package's shipped configuration.
#:
#: IMPORTANT: the repository holds two independent copies of `tsegold`, each
#: paired with its own YAML schema:
#:
#:   src/tsegold/      + configs/default.yaml          (legacy research tree)
#:   tse_gold/src/tsegold/ + tse_gold/configs/default.yaml   (this copy)
#:
#: They are NOT interchangeable: validating the root `configs/default.yaml`
#: against this copy's models produces 67 errors, and vice versa. Point the
#: default at the YAML this copy was written for.
DEFAULT_CONFIG_PATH = (
    Path(__file__).resolve().parents[2] / "configs" / "default.yaml")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectCfg(_Strict):
    seed: int
    tz_local: str


class PathsCfg(_Strict):
    raw: str
    interim: str
    processed: str
    models: str
    runs: str
    reports: str


class InputsCfg(_Strict):
    bars_5m: str
    indices_5m: str
    telegram: str
    market_daily: str          # iran_market_daily.parquet: daily gold vehicles + USD (rial)
    gold_intraday_5m: str      # gold_dollar_5m.parquet: global gold + USD/toman (features only)
    price_unit: Literal["rial", "toman"]


class FilesCfg(_Strict):
    universe: str
    lexicon: str
    band_overrides: str


class CalendarCfg(_Strict):
    trading_weekdays: list[str]
    fallback_session: dict[str, str]
    min_symbols_for_trading_day: float
    tal_window: dict[str, str]


class UniverseCfg(_Strict):
    min_listing_age_days: int


class DecisionCfg(_Strict):
    decision_time_local: str
    exec_window_minutes: int
    mark_price: Literal["closing_reference", "last_price"]
    telegram_latency_minutes: float
    macro_available: str


class FeeSchedule(_Strict):
    buy: float
    sell: float
    half_spread: float = 0.0


class FeesCfg(_Strict):
    stock: FeeSchedule
    fund: FeeSchedule
    gold_coin_or_gram: FeeSchedule
    usd: FeeSchedule


class SlippageCfg(_Strict):
    base_bps: float
    range_coef: float


class TseCfg(_Strict):
    band_pct_default: float
    lock_tolerance_ticks: int
    fees: FeesCfg
    participation_cap: float
    adv_cap: float
    slippage: SlippageCfg
    proceeds_reusable_same_day: bool
    cash_lag_days: int
    unfilled_buy_policy: Literal["cancel", "carry_next_day"]
    unfilled_sell_policy: Literal["cancel", "carry_next_day"]
    gold_exec_mode: Literal["pessimistic", "mid", "prev_close"]


class AssetsCfg(_Strict):
    gold_drift_halflife_days: int
    gold_vehicle: Literal["fund", "coin", "gram18k"]
    gold_fee_class: Literal["stock", "fund", "gold_coin_or_gram", "usd"]
    usd_tradable: bool
    cash_deposit_rate_annual: float | None
    # Which column of inputs.market_daily is the numeraire G and the USD series.
    # gold_series_id_alt is the second numeraire used only for the sensitivity run.
    gold_series_id: str = "coin_emami_irr_close"
    gold_series_id_alt: str = "gold_18k_irr_close"
    usd_series_id: str = "usd_irr_close"


class FeaturesCfg(_Strict):
    return_windows_days: list[int]
    har_windows_days: list[int]
    news_half_lives_hours: list[float]
    min_history_days: int
    max_features: int
    news_shock_baseline_days: int


class LabelsCfg(_Strict):
    horizons_days: list[int]
    main_horizon: int
    vol_halflife_days: int
    clip_sigma: float
    ref_order_frac_adv: float
    lock_horizon_days: int
    lock_session_threshold: float


class CvCfg(_Strict):
    min_train_days: int
    test_len_days: int
    step_days: int
    exec_lag_days: int
    embargo_days: int
    lockbox_days: int
    cpcv: dict[str, int]


class LgbmCfg(_Strict):
    objective: str
    learning_rate: float
    n_estimators: int
    early_stopping_rounds: int
    num_leaves: int
    min_data_in_leaf: int
    feature_fraction: float
    bagging_fraction: float
    bagging_freq: int
    lambda_l2: float
    extra_trees: bool
    max_bin: int
    deterministic: bool
    force_row_wise: bool


class SeqnetCfg(_Strict):
    window_days: int
    hidden: int
    tcn_dilations: list[int]
    attn_heads: int
    dropout: float
    lr: float
    weight_decay: float
    epochs_max: int
    patience: int
    seeds: int
    quantiles: list[float]
    lock_loss_weight: float
    max_params: int


class RidgeCfg(_Strict):
    alphas: list[float]


class StackCfg(_Strict):
    method: str
    calibrate: str


class ShrinkCfg(_Strict):
    window_days: int
    floor: float
    cap: float


class TuningCfg(_Strict):
    optuna_trials_max: int


class ModelsCfg(_Strict):
    ridge: RidgeCfg
    lgbm: LgbmCfg
    seqnet: SeqnetCfg
    stack: StackCfg
    shrink: ShrinkCfg
    tuning: TuningCfg


class RiskStressCfg(_Strict):
    lock_breadth_threshold: float
    corr_blend: float


class RiskCfg(_Strict):
    har_fit_window_days: int
    cov_halflife_days: int
    shrinkage: str
    stress: RiskStressCfg


class ConvictionCfg(_Strict):
    p0: float
    p1: float
    p_lock_max: float
    disagreement_max: float


class GovernorCfg(_Strict):
    kappa_mult: dict[str, float]
    max_equity_weight_floor: float
    no_new_buys_lock_breadth: float


class AllocatorCfg(_Strict):
    kelly_fraction: float
    base_single_name_cap: float
    max_one_way_turnover: float
    lambda_turnover: float
    min_trade_frac: float
    conviction: ConvictionCfg
    governor: GovernorCfg

    @property
    def kappa(self) -> float:
        """Risk aversion, κ = 1 / kelly_fraction (§8.8)."""
        return 1.0 / self.kelly_fraction


class PessimismCfg(_Strict):
    cost_mult: float
    fill_mult: float
    latency_bars: int
    band_shift: float


class BacktestCfg(_Strict):
    initial_wealth_rial: float
    warmup: str
    pessimism: PessimismCfg
    baselines: list[str]


class BootstrapCfg(_Strict):
    kind: str
    n_resamples: int
    block_length: str | int


class MetricsCfg(_Strict):
    trading_days_per_year: int
    rolling_windows_days: list[int]
    bootstrap: BootstrapCfg
    dsr_trials_log: str


class AcceptanceCfg(_Strict):
    bootstrap_ci_level: float
    min_rolling_hit_rate_120d: float
    max_rel_drawdown: float
    stress_cost_mult: float
    stress_fill_mult: float
    min_dsr: float
    max_pbo: float


class Config(_Strict):
    project: ProjectCfg
    paths: PathsCfg
    inputs: InputsCfg
    files: FilesCfg
    calendar: CalendarCfg
    universe: UniverseCfg
    decision: DecisionCfg
    tse: TseCfg
    assets: AssetsCfg
    features: FeaturesCfg
    labels: LabelsCfg
    cv: CvCfg
    models: ModelsCfg
    risk: RiskCfg
    allocator: AllocatorCfg
    backtest: BacktestCfg
    metrics: MetricsCfg
    acceptance: AcceptanceCfg

    @property
    def rotation_hurdle(self) -> float:
        """Round-trip cost as a property, mirroring the module function.

        Two spellings of the same number existed in the two copies of this
        package; both are supported so callers do not have to know which one
        they imported.
        """
        return rotation_hurdle(self)

    # ---- loading ----------------------------------------------------------

    @classmethod
    def load(cls, config_path: str | Path | None = None,
             overrides: dict[str, Any] | list[str] | None = None) -> Config:
        """Load `configs/default.yaml`, optionally with overrides.

        Accepts both override spellings used in the repo: a mapping of
        dotted keys (`{"tse.band_pct_default": 0.04}`) and the CLI list form
        (`["tse.band_pct_default=0.04"]`). The module-level `load_config` stays
        the primary entry point; this is the convenience wrapper that callers
        and tests already expect.
        """
        if isinstance(overrides, dict):
            raw = yaml.safe_load(
                Path(config_path or DEFAULT_CONFIG_PATH).read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError(f"config root must be a mapping: {config_path}")
            _apply_overrides(raw, overrides)
            return cls.model_validate(raw)
        return load_config(config_path or DEFAULT_CONFIG_PATH, overrides)


def _parse_scalar(text: str) -> Any:
    """Parse an override value with YAML rules (0.03 -> float, true -> bool)."""
    return yaml.safe_load(text)


def _apply_overrides(data: dict[str, Any], overrides: dict[str, Any]) -> None:
    """Apply a mapping of dotted keys to a nested dict, in place.

    `overrides["tse.band_pct_default"] = 0.04` is the dictionary spelling of
    `--set tse.band_pct_default=0.04`. Unknown keys raise KeyError, matching the
    string variant, so a typo cannot silently have no effect.
    """
    for dotted, value in overrides.items():
        keys = str(dotted).strip().split(".")
        node: Any = data
        for k in keys[:-1]:
            if not isinstance(node, dict) or k not in node:
                raise KeyError(f"unknown config key in override: {dotted}")
            node = node[k]
        if not isinstance(node, dict) or keys[-1] not in node:
            raise KeyError(f"unknown config key in override: {dotted}")
        node[keys[-1]] = value


def _apply_override(data: dict[str, Any], dotted: str) -> None:
    if "=" not in dotted:
        raise ValueError(f"override must look like key.path=value, got {dotted!r}")
    path, _, raw = dotted.partition("=")
    keys = path.strip().split(".")
    node: Any = data
    for k in keys[:-1]:
        if not isinstance(node, dict) or k not in node:
            raise KeyError(f"unknown config key in override: {path}")
        node = node[k]
    if not isinstance(node, dict) or keys[-1] not in node:
        raise KeyError(f"unknown config key in override: {path}")
    node[keys[-1]] = _parse_scalar(raw)


def load_config(path: str | Path, overrides: list[str] | None = None) -> Config:
    """Load YAML, apply `--set key.path=value` overrides, validate strictly."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"config root must be a mapping: {path}")
    for item in overrides or []:
        _apply_override(raw, item)
    return Config.model_validate(raw)


def config_hash(cfg: Config) -> str:
    """Stable SHA-256 of the canonical config, used in manifests (G10)."""
    canon = json.dumps(cfg.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def rotation_hurdle(cfg: Config) -> float:
    """Gold fund -> stock -> gold fund round-trip cost (§6, §8.3).

    Sum of: gold-vehicle sell, stock buy, stock sell, gold-vehicle buy,
    plus two stock-side slippage terms (base_bps each, as fractions).
    """
    g = cfg.tse.fees.fund
    s = cfg.tse.fees.stock
    fee_part = g.sell + s.buy + s.sell + g.buy
    slippage_part = 2.0 * cfg.tse.slippage.base_bps / 1e4
    return fee_part + slippage_part
