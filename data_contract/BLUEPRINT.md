# BLUEPRINT: gold-numeraire portfolio system for the Tehran Stock Exchange (TSE)

Version 1.0 · October 2026 · written for a coding agent and its human supervisor

## 0. How to use this file

1. Put it in the repo root as `BLUEPRINT.md`. The agent reads it fully once, then works one task at a time.
2. For each task, give the agent (a) the **Global rules** (§2) and (b) exactly one **module prompt** from §9. Each prompt names the specification sections (§5–§8) it depends on.
3. Do not start a milestone until the previous milestone's **gate** (§11) passes. Gates are about evidence, not about code being finished.
4. If the data contradicts this file (column names, units, time zones, session hours), the agent must stop and ask. A wrong guess here silently corrupts every later result.
5. Anything marked **VERIFY** is a market rule or parameter that matched public sources in October 2026 but is set by the regulator or your broker and can change. Re-check it before trusting any backtest.

## 1. Project brief

**Goal.** Manage capital across about 20 major TSE stocks, one gold vehicle, USD and rial cash so that wealth *measured in gold* grows. In other words, systematically outperform simply holding gold, net of TSE fees, price-limit (Damaneh Nosan) frictions and liquidity. Long-only, no leverage, no shorting, one decision per trading day.

**Data supplied by the owner**

| Source | Content |
|---|---|
| Stock bars | 5-minute Open, High, Low, Close, Volume, Trade Count for 20 major stocks, plus market-index and equal-weight-index series |
| Telegram | News and sentiment data in Parquet |
| Macro | Historical gold and USD price series for the Iranian market (daily) |

**Constraints and history.** Modest RAM. GPU optional (PyTorch CUDA). The codebase must run on both Windows and Ubuntu. Earlier attempts with plain LightGBM/XGBoost on raw tabular features did poorly, and large Hugging Face tabular foundation models failed on RAM. This blueprint avoids both routes.

**Four design ideas that everything else follows**

1. **Gold is the numeraire.** Divide every asset's rial price by the gold price. In those units gold is a flat line at 1.0 (the risk-free asset), and "beating gold" means growing gold-denominated wealth. Stocks, USD and rial cash are all risky assets relative to gold. The default state is "hold gold"; every departure must earn its place.
2. **Decide once a day on a multi-day horizon.** Costs make 5-minute or one-day direction unprofitable. The 5-minute bars are used for features (realized variance, limit state, liquidity) and for the execution simulator, not as a decision clock.
3. **Predict distributions, then optimize.** Small regularized models forecast gold-relative return quantiles, P(beat gold) and limit-lock probabilities. A convex allocator turns them into weights after costs, liquidity caps and price-limit constraints. "All-in" versus "diversified" falls out of conviction and uncertainty; it is not hard-coded.
4. **The simulator comes before the models.** Most TSE backtest alpha is an artifact of untradeable limit-up days, unadjusted corporate actions and timestamp leakage. The execution simulator, the baselines and the leakage tests are built first.

## 2. Global rules (paste at the top of every agent task)

```text
G1  No look-ahead. Every raw record carries event_ts and available_at (UTC). Any code that builds a
    feature or model input for decision time t may read only records with available_at <= t.
    Labels are the only objects allowed to look forward, and they live in labels.py only.
G2  Time. Store tz-aware UTC internally. Local time is Asia/Tehran via the tz database (Iran had DST
    until 2022, so old timestamps carry a summer offset). Convert Jalali <-> Gregorian only at I/O edges.
G3  Config-driven. Fees, bands, caps, horizons, thresholds and paths live in configs/*.yaml and are
    read through a typed Config (pydantic). No magic numbers in code.
G4  Memory discipline. float32 features. Use Polars lazy scans or DuckDB for anything larger than the
    daily panel. Never hold message-level embeddings, or all 5-minute bars x all features, in RAM at once.
    Process per symbol or per month and write Parquet partitions.
G5  Determinism. Seed everything from config.project.seed, log library versions, same inputs give same outputs.
G6  Contracts. Every stage validates input and output tables against the data contracts in BLUEPRINT.md §7
    (column names, dtypes, key uniqueness, sort order, forbidden nulls). Fail loudly. Never silently drop or fill.
G7  Tests first. Write the tests listed for the module before the implementation. `make test` must pass
    before moving on. Every feature is registered in the feature registry and covered by the
    truncation-invariance test.
G8  Units. Every docstring states units: rial vs gold units, log vs simple return, per-day vs H-day.
G9  Portability. pathlib everywhere, UTF-8 everywhere (Persian text), no shell-specific paths, and guard
    multiprocessing entrypoints with `if __name__ == "__main__":` (Windows uses spawn).
G10 Idempotent stages. Each CLI command reads declared inputs and writes declared outputs plus a manifest
    (input hashes, config hash, git commit, row counts). Re-running is safe.
G11 Auditability. The backtester writes a ledger of orders, fills, costs, blocked orders and stuck
    positions. No P&L may be unexplained by the ledger.
G12 Pessimism by default. When the data cannot tell you (queue position, intraday gold, true fill),
    assume the worse outcome and expose a config knob.
G13 No silent fallbacks. If a required column, symbol or date range is missing or ambiguous, stop and ask
    the human.
G14 Keep models small. No pretrained tabular foundation models. Neural nets stay at or below 0.5M
    parameters unless the human approves.
G15 Style. Type hints, ruff, small pure functions, no notebooks inside src/, plotting only in report.py.
```

## 3. Architecture

```text
 5-min bars ─┐
 Telegram ───┼─► clean + stamp available_at ─► point-in-time feature store ─┬─► signal models ──┐
 Gold/USD ───┘                                                              └─► risk + lock ────┤
                                                                                                ▼
                                          (optional RL: tunes risk knobs) ─► allocator (gold = numeraire)
                                                                                                ▼
                                                       execution simulator ─► gold-relative report
```

| Layer | What it does | Section |
|---|---|---|
| A. Data and features | Cleans bars, adjusts corporate actions, rebuilds price limits, aligns Telegram and macro data by `available_at`, builds a daily decision panel | §7, §8.1, §8.4, §8.5 |
| B. Signal models | Ridge, shallow LightGBM and a small sequence net forecast H-day gold-relative return quantiles and P(beat gold); a stacker blends and calibrates them | §8.6 |
| C. Risk and tradability | HAR-RV volatility from 5-minute data, shrunk covariance mapped to gold-relative space, limit-lock and halt probabilities | §8.7 |
| D. Allocator and governor | Convex, cost-aware, lock-aware weights in gold units, with a conviction gate for concentration and a risk governor that falls back to gold under stress | §8.8 |
| E. Execution simulator | Replays orders through 5-minute bars with fees, participation caps, queue locks and settlement lag | §8.9 |
| F. Optional RL | Tunes three risk knobs of the allocator, only after the plain allocator works | §9 (M4) |
| G. Reports | Gold-relative metrics, stress sweeps, overfitting controls | §8.10 |

**Deliberately not done.** No end-to-end RL on 5-minute bars. No tabular foundation models. No random or plain K-fold CV. No rial up/down labels. No shorting or leverage. No assumption that market orders fill at the displayed price. No trading on information from the bar being filled.

## 4. Repository layout, dependencies, execution flow

```text
tse_gold/
├─ BLUEPRINT.md
├─ pyproject.toml   requirements.txt   Makefile
├─ configs/
│  ├─ default.yaml            all knobs (§5)
│  ├─ universe.yaml           the 20 stocks and the asset definitions
│  ├─ band_overrides.csv      every period in which the regulator changed the price band
│  └─ lexicon.yaml            Persian entity and topic lexicon for Telegram linking
├─ src/tsegold/
│  ├─ config.py               typed Config (pydantic) and loaders
│  ├─ calendar.py             sessions, tz handling, Jalali conversion
│  ├─ tse_rules.py            pure functions: band, lock flags, fees, fill model
│  ├─ data_preprocessing.py   ingest, clean, adjust, band/lock, symbol_days, macro, audit
│  ├─ nlp_features.py         Telegram: normalize, dedupe, link, score, decayed aggregates
│  ├─ feature_engineering.py  feature families + registry -> panel_daily, context_daily
│  ├─ labels.py               executable gold-relative labels (the only code that looks forward)
│  ├─ cv.py                   purged walk-forward, CPCV, lockbox guard
│  ├─ model_training.py       ridge, LightGBM, sequence net, macro heads, stacker, calibration
│  ├─ risk_models.py          HAR-RV, shrunk covariance, lock/halt model
│  ├─ portfolio_allocator.py  conviction gate, governor, convex solve
│  ├─ backtester.py           execution simulator and baselines
│  ├─ metrics.py              gold-relative metrics, DSR, PBO, bootstrap
│  ├─ report.py               tear sheets and plots
│  ├─ rl_meta_controller.py   optional (milestone M4)
│  └─ cli.py                  typer commands
├─ tests/                     see §10
├─ data/{raw,interim,processed}/    never committed
└─ models/   runs/   reports/
```

**Dependencies** (pin exact versions in `requirements.lock` after the first successful install):

```text
polars>=1.0  pyarrow  duckdb  numpy  scipy  numba  scikit-learn  lightgbm
torch                      # CPU or CUDA build, install per platform
cvxpy  clarabel  statsmodels  optuna  pydantic>=2  pyyaml  typer  tzdata
jdatetime                  # or persiantools, for Jalali conversion at the edges
matplotlib  datasketch     # datasketch = MinHash near-duplicate detection
pytest  ruff
# optional, only if the milestone gate allows it:
sentence-transformers      # Telegram embeddings (M3)
hazm                       # Persian normalisation helpers (optional)
gymnasium  stable-baselines3   # optional RL (M4)
```

**Execution flow** (each command is gated by its tests, G7):

```text
make setup      venv, install requirements, editable install
make check      ruff + fast pytest
make audit      data audit report                           -> reports/data_audit.md
make data       raw -> data/interim/{bars_5m, sessions, symbol_days, macro_daily, tg_events}.parquet
make features   interim -> data/processed/{panel_daily, context_daily, tg_features_daily}.parquet
make labels     -> data/processed/labels.parquet
make train      walk-forward training -> models/<run_id>/, runs/<run_id>/oos_predictions.parquet
make risk       -> runs/<run_id>/risk_forecasts.parquet
make allocate   oos_predictions + risk_forecasts -> runs/<run_id>/weights.parquet
make backtest   weights + bars -> runs/<run_id>/{ledger, equity}.parquet, metrics.json
make report     -> reports/<run_id>/report.md + png
```

## 5. Configuration

Everything tunable lives in `configs/default.yaml`. Values below are starting points. `VERIFY` marks market rules that must be re-checked (§6), `SET` marks values only the owner can supply, and `CALIBRATE` marks assumptions to fit on real fills.

```yaml
project:
  seed: 42
  tz_local: Asia/Tehran

paths:
  raw: data/raw
  interim: data/interim
  processed: data/processed
  models: models
  runs: runs
  reports: reports

inputs:                              # adapt after inspecting the real files (G13)
  bars_5m: data/raw/bars_5m/*.parquet
  indices_5m: data/raw/indices_5m/*.parquet
  telegram: data/raw/telegram/*.parquet
  gold_series: data/raw/gold_daily.csv
  usd_series: data/raw/usd_daily.csv
  price_unit: rial                   # rial | toman. Everything is normalised to rial.

files:
  universe: configs/universe.yaml
  lexicon: configs/lexicon.yaml
  band_overrides: configs/band_overrides.csv

calendar:
  trading_weekdays: [sat, sun, mon, tue, wed]     # fallback only; real sessions come from the data
  fallback_session: {preopen: "08:45", open: "09:00", close: "12:30"}   # VERIFY
  min_symbols_for_trading_day: 0.5                # share of the universe that must have bars

universe:
  min_listing_age_days: 60                        # in_universe needs at least this much history

decision:
  decision_time_local: "08:30"       # pre-open decision
  exec_window_minutes: 75            # first N minutes of continuous trading
  mark_price: closing_reference      # closing_reference | last_price
  telegram_latency_minutes: 2        # added to every message's available_at
  macro_available: next_decision     # daily gold/usd usable from the next decision time

tse:
  band_pct_default: 0.03             # VERIFY. Time-varying, see band_overrides.csv
  lock_tolerance_ticks: 1
  fees:                              # fractions of traded value
    stock: {buy: 0.003712, sell: 0.0088}          # VERIFY. Sell side includes the 0.5% sales tax
    fund:  {buy: 0.00116,  sell: 0.0011875}       # VERIFY. Exchange-traded funds, tax-exempt
    gold_coin_or_gram: {buy: 0.0, sell: 0.0, half_spread: 0.0025}   # SET for your actual gold vehicle
    usd:   {buy: 0.0, sell: 0.0, half_spread: 0.0025}               # SET if USD is tradable for you
  participation_cap: 0.05            # max share of a bar's traded value per order slice
  adv_cap: 0.02                      # max position value as a share of 20-day average traded value
  slippage: {base_bps: 5.0, range_coef: 0.25}     # CALIBRATE on your own fills
  proceeds_reusable_same_day: false  # VERIFY with your broker
  cash_lag_days: 2                   # used when proceeds are not reusable (VERIFY)
  unfilled_buy_policy: cancel        # cancel | carry_next_day
  unfilled_sell_policy: carry_next_day
  gold_exec_mode: pessimistic        # pessimistic | mid | prev_close

assets:
  gold_drift_halflife_days: 250      # EWMA half-life for gold's rial drift (cash and USD views)
  gold_vehicle: fund                 # fund | coin | gram18k
  gold_fee_class: fund               # key under tse.fees
  usd_tradable: false                # USD still feeds signals when false
  cash_deposit_rate_annual: null     # SET. Yield of your actual rial cash vehicle

features:
  return_windows_days: [1, 3, 5, 10, 20, 60]
  har_windows_days: [1, 5, 22]
  news_half_lives_hours: [3, 24, 72]
  min_history_days: 120
  max_features: 100
  news_shock_baseline_days: 60

labels:
  horizons_days: [1, 3, 5]
  main_horizon: 3
  vol_halflife_days: 20
  clip_sigma: 5.0
  ref_order_frac_adv: 0.005          # reference order size for training-time fill ratios
  lock_horizon_days: 3               # sessions ahead scanned for lock-down sessions
  lock_session_threshold: 0.5        # lock_frac_down at or above this marks a lock-down session

cv:
  min_train_days: 500
  test_len_days: 21
  step_days: 21
  exec_lag_days: 1
  embargo_days: 5                    # used by CPCV
  lockbox_days: 126                  # final period, touched once
  cpcv: {n_groups: 8, n_test_groups: 2}

models:
  ridge: {alphas: [1, 10, 100, 1000]}
  lgbm:
    objective: huber
    learning_rate: 0.02
    n_estimators: 600
    early_stopping_rounds: 50
    num_leaves: 12
    min_data_in_leaf: 200
    feature_fraction: 0.5
    bagging_fraction: 0.7
    bagging_freq: 1
    lambda_l2: 10.0
    extra_trees: true
    max_bin: 63
    deterministic: true
    force_row_wise: true
  seqnet:
    window_days: 60
    hidden: 64
    tcn_dilations: [1, 2, 4]
    attn_heads: 2
    dropout: 0.2
    lr: 0.001
    weight_decay: 0.01
    epochs_max: 40
    patience: 6
    seeds: 5
    quantiles: [0.1, 0.5, 0.9]
    lock_loss_weight: 0.2
    max_params: 500000
  stack: {method: nnls, calibrate: isotonic}
  shrink: {window_days: 250, floor: 0.0, cap: 1.0}
  tuning: {optuna_trials_max: 40}

risk:
  har_fit_window_days: 500
  cov_halflife_days: 60
  shrinkage: ledoit_wolf_single_factor
  stress: {lock_breadth_threshold: 0.25, corr_blend: 0.5}

allocator:
  kelly_fraction: 0.33               # kappa = 1 / kelly_fraction
  base_single_name_cap: 0.25
  max_one_way_turnover: 0.25         # share of wealth bought per day (buys = sells)
  lambda_turnover: 0.0005
  min_trade_frac: 0.005              # drop trades smaller than this share of wealth
  conviction: {p0: 0.55, p1: 0.70, p_lock_max: 0.15, disagreement_max: 0.5}
  governor:
    kappa_mult: {lock_breadth: 3.0, news_shock: 0.5, corr_spike: 1.0}
    max_equity_weight_floor: 0.0
    no_new_buys_lock_breadth: 0.25

backtest:
  initial_wealth_rial: 1.0e9
  warmup: all_gold
  pessimism: {cost_mult: 1.0, fill_mult: 1.0, latency_bars: 0, band_shift: 0.0}
  baselines: [gold, equal_weight_stocks, fifty_fifty, trend_index_gold, momentum_top3]

metrics:
  trading_days_per_year: 235         # approximate: Saturday–Wednesday sessions minus holidays
  rolling_windows_days: [60, 120, 250]
  bootstrap: {kind: stationary, n_resamples: 2000, block_length: auto}
  dsr_trials_log: runs/trials.parquet

acceptance:                          # owner-adjustable (§8.10)
  bootstrap_ci_level: 0.90
  min_rolling_hit_rate_120d: 0.60
  max_rel_drawdown: 0.15
  stress_cost_mult: 2.0
  stress_fill_mult: 0.5
  min_dsr: 0.95
  max_pbo: 0.5
```

Starting points for the other config files:

```yaml
# configs/universe.yaml  (replace SYM01..SYM20 with the real symbols)
stocks:
  - {symbol: SYM01, name_fa: "", sector: "", segment: bourse_main, tick: null, listing_date: null}
  # ... 20 entries. tick: null means infer it (gcd of price differences), then confirm by hand.
indices:
  total: INDEX_TOTAL
  equal_weight: INDEX_EQW
```

```csv
start_date,end_date,symbol,band_pct,note
1900-01-01,,*,0.03,default; add one row for every period in which the regulator changed the band
```

```yaml
# configs/lexicon.yaml  (seed terms; extend with terms from your own corpus)
macro:
  usd: ["دلار", "نرخ ارز"]
  gold: ["طلا", "سکه"]
  geopolitics: ["تحریم", "مذاکرات", "برجام", "جنگ", "آتش بس"]
  rates: ["نرخ بهره"]
market:
  queues: ["صف خرید", "صف فروش"]
  band: ["دامنه نوسان"]
  halts: ["توقف نماد", "بازگشایی نماد"]
  index: ["شاخص کل", "شاخص هم وزن"]
corporate:
  dividends: ["سود نقدی", "مجمع"]
  capital: ["افزایش سرمایه", "حق تقدم"]
tickers: {}      # SYM01: ["short name", "company name", ...]
sectors: {}      # sector: [terms]
```

## 6. TSE market rules

These parameters matched public sources in October 2026. They are set by the regulator or your broker. Treat every row as **VERIFY** before a run you intend to trust.

| Rule | Found in public sources | Implementation note |
|---|---|---|
| Trading days | Saturday to Wednesday. Closed Thursday, Friday and official holidays | Derive per-date sessions from the data (§8.1). Config holds only a fallback |
| Hours | Pre-open 08:45–09:00, continuous trading 09:00–12:30. Hours have been changed several times in recent months, and funds, commodity funds and derivatives follow their own hours | Never hard-code. Index intraday features by minutes since that day's open |
| Closing-trade phase (TAL) | 12:45–13:00 for first- and second-market stocks, reinstated from 16 Khordad 1405 | Keep an `is_tal` flag. Never let TAL prints into features computed before the close |
| Price band (Damaneh Nosan) | ±3% for stocks and rights on Tehran and the main Farabourse boards (regulator statement, Ordibehesht 1405). The Base market and some funds differ. The regulator has cut the band to ±1% for many weeks during political stress | `band_pct(date, symbol)` from `band_overrides.csv`. Sensitivity test: band ±1 point |
| Band reference | Computed from the previous day's closing/reference price | Store `ref_price`. Prefer the published max/min allowed price fields if the source has them |
| Fees, stocks | Buy ≈ 0.3712%, sell ≈ 0.88% (sell includes the 0.5% sales tax). Round trip ≈ 1.25% | `tse.fees.stock` |
| Sales tax | Flat 0.5% of sale value (Article 143 bis, Direct Taxes Act) | Already inside the sell fee. Do not add it twice |
| Fees, tradable funds | Buy ≈ 0.116%, sell ≈ 0.11875%, tax-exempt | `tse.fees.fund`. Confirm the schedule of your specific gold fund |
| Rotation hurdle | Gold fund → stock → gold fund ≈ 1.486% (0.11875 + 0.3712 + 0.88 + 0.116) | Any stock position must clear this net of slippage. Unit-test the arithmetic |
| Cash reuse / settlement | Broker-specific | `proceeds_reusable_same_day`, `cash_lag_days`. Ask your broker |
| Tick size, order-size limits | Per symbol | `universe.yaml`. Infer the tick from data when missing |
| Halts, closures, reopening gaps | Frequent around political shocks and corporate events | `halted` flags, stuck-position logic, stress replay (§8.10) |
| Corporate actions | Dividends, capital increases and rights issues change prices mechanically | Adjustment factors (§8.1). Raw prices for limits and fills, adjusted prices for returns |

**Sources consulted (October 2026; URLs may move).** Charisma Brokerage learning pages (price band for 1405: `learning.charisma.ir/beginning-investing/` and the fee table at `learning.charisma.ir/?p=47076`); `enigma.ir/blog/?p=37255` (tradable-fund fees); Article 143 bis of the Direct Taxes Act (`edalatsara.com/rules/`); IRIB News and Tejarat News (trading hours and TAL reinstatement, Khordad 1405); Nabz Bourse (band cut to ±1% for fifteen consecutive weeks, and repeated hour changes).

**How the rules enter the system**

- Fees and the rotation hurdle feed the allocator's cost vectors and the simulator.
- The band and tick feed `tse_rules.band_limits` and the lock flags, which feed features, labels, fills and the risk model.
- Session hours feed the calendar, the execution window and every intraday feature.
- Cash-reuse settings feed the backtester's cash ledger.

## 7. Data contracts

Conventions for every table: Parquet, sorted ascending by the key, key unique, `ts_utc`-style columns are `datetime[us, UTC]`, `session_date` is a Gregorian `date` in Tehran local time, prices and values are `float32` unless stated (macro series use `float64`), and no nulls in key columns. Each stage also writes `<table>.manifest.json` (input hashes, config hash, git commit, row count, min/max keys). Contract violations raise `ContractError` with the table, column and a sample of offending rows (G6).

**Asset order.** `ASSET_ORDER = ["GOLD", "CASH", "USD", *stock_symbols]`. `GOLD` is index 0 everywhere (arrays, covariance matrices, weights).

### 7.1 `bars_5m` (interim) · key `(symbol, ts_utc)`

| Column | Type | Notes |
|---|---|---|
| `ts_utc` | datetime | Bar **end** time. Usable only at or after this time (G1) |
| `session_date` | date | |
| `symbol` | str | Categorical in memory |
| `open`, `high`, `low`, `close` | float32 | **Raw** traded prices, rial. Used for limits, locks and fills |
| `volume` | float32 | Shares |
| `value` | float32 | Rial traded. If the source lacks it: `volume * (high+low+close)/3` and `value_is_approx = true` |
| `value_is_approx` | bool | |
| `trade_count` | int32 | |
| `ref_price` | float32 | Session reference price for the band (previous official close/reference) |
| `lo`, `hi` | float32 | Session price limits, rial |
| `locked_up`, `locked_down` | bool | Bar entirely at the upper or lower limit, within `lock_tolerance_ticks` |
| `adj_factor` | float32 | Cumulative backward adjustment factor. Adjusted price = raw × `adj_factor` |
| `is_tal` | bool | Bar belongs to the closing-trade phase |

`index_bars_5m` · key `(index_name, ts_utc)`: `ts_utc`, `session_date`, `index_name` (`total` or `equal_weight`), `open`, `high`, `low`, `close`.

### 7.2 `sessions` (interim) · key `session_date`

`session_date`, `is_trading_day` (bool), `preopen_ts_utc`, `open_ts_utc`, `close_ts_utc` (end of continuous trading), `tal_start_ts_utc` and `tal_end_ts_utc` (nullable), `n_bars_expected` (int16), `band_pct_default` (float32), `source` (`data` or `fallback`).

### 7.3 `symbol_days` (interim) · key `(symbol, session_date)`

| Column | Type | Notes |
|---|---|---|
| `available_at_utc` | datetime | Session close (or TAL end). Features at decision time `t` may only use rows with `available_at_utc <= t` |
| `tradable`, `halted` | bool | `tradable` = at least one bar with volume > 0 in the continuous session and not halted |
| `n_bars` | int16 | |
| `volume`, `value`, `trade_count` | float32 | Day totals, continuous session |
| `open_raw`, `high_raw`, `low_raw`, `close_last_raw` | float32 | |
| `close_ref` | float32 | Official closing/reference price if the source has it, else last price |
| `vwap_day` | float32 | |
| `exec_px` | float32 | VWAP proxy over the execution window, null if no volume. Ex-post for that day |
| `exec_value` | float32 | Rial traded inside the execution window |
| `lock_frac_up`, `lock_frac_down` | float32 | Share of continuous-session bars pinned at a limit |
| `locked_up_window`, `locked_down_window` | bool | Pinned through the **entire** execution window |
| `first_trade_ts_utc` | datetime | Nullable |
| `adv20_value` | float32 | Mean daily value of the previous 20 sessions (excludes the day itself) |
| `in_universe` | bool | Listing date passed and trailing liquidity filter met (§12) |

### 7.4 `macro_daily` (interim) · key `date`

`date`, `gold_irr` (float64), `usd_irr` (float64), `gold_fund_price` (nullable), `gold_fund_nav` (nullable), `observation` (str, e.g. `close`), `available_at_utc` (the next decision time unless the source proves earlier), `unit_ok` (bool, passed the rial/toman and ×10 break checks).

### 7.5 `tg_events` (interim) · key `(channel_id, msg_id)`

`channel_id` (int64), `msg_id` (int64), `published_utc`, `available_utc` (= published + latency), `text_clean` (str), `sentiment` (float32, nullable), `sentiment_source` (str), `dup_cluster` (int64), `dup_count` (int32), `is_first_in_cluster` (bool), `entities` (list[str]), `topics` (list[str]).

### 7.6 `tg_features_daily` (processed) · key `(decision_ts, entity_key)`

`entity_key` is a symbol, `MARKET`, `SECTOR:<name>` or `MACRO:<usd|gold|geopolitics|rates>`. Feature columns follow `tg_<stat>_<halflife>` with `stat` in `sent`, `cnt`, `novelty`, `surprise`, `disp` and half-lives from config (e.g. `tg_sent_24h`), plus `tg_closed_accum` (news that arrived while the market was closed).

### 7.7 `context_daily` (processed) · key `decision_ts`

Market and macro features with no symbol dimension: index returns and volatility, breadth, lock breadth, average pairwise correlation, gold/USD features, gold-fund premium, calendar flags, market-level news. Feeds the macro heads, the sequence net and the governor.

### 7.8 `panel_daily` (processed) · key `(decision_ts, symbol)`

`decision_ts`, `session_date`, `symbol`, `in_universe`, `tradable_prev`, then feature columns (≤ `features.max_features`, float32). **Decision-time information only.** No ex-post fields (G1).

### 7.9 `labels` (processed) · key `(decision_ts, symbol)`

Ex-post fields, produced only by `labels.py`. Per horizon `h` in `labels.horizons_days`: `exec_px_t`, `exec_px_t_plus_h`, `r_goldrel_h{h}` (log, gold-relative), `sigma_hat` (decision-time vol), `y_h{h}` (vol-normalised, clipped), `y_exec_h{h}` (fill-weighted), `beat_gold_h{h}`, `beat_gold_net_h{h}`, `uniqueness_w_h{h}`. Also `fill_ratio_buy`, `fill_ratio_sell`, `lock_dn_next_k` (any limit-down lock in the next k sessions).

### 7.10 `oos_predictions` (runs) · key `(run_id, decision_ts, asset, h)`

`run_id`, `fold`, `decision_ts`, `asset`, `h`, `mu_raw` (H-day gold-relative log return, before shrinkage), `q10`, `q50`, `q90`, `p_beat_gold`, `p_lock_dn`, `disagreement` (std of q50 across models and seeds, in vol-normalised units), `model_version`.

### 7.11 `risk_forecasts` (runs) · key `(run_id, decision_ts)`

One row per decision date: `asset_order` (list[str]), `sigma_irr` (list[float32], per-asset H-day vol in rial terms), `cov_goldrel_flat` (list[float32], n×n row-major H-day gold-relative covariance in `ASSET_ORDER`), `lock_breadth`, `corr_avg`, `news_shock_z`, `stress_score`.

### 7.12 `weights` (runs) · key `(run_id, decision_ts, asset)`

`w_prev`, `w_target`, `cap`, `conviction`, `buy_ok`, `sell_ok`, `reason_codes` (list[str]: `blocked_lock`, `capped_liquidity`, `governor_stress`, `below_hurdle`, ...).

### 7.13 `ledger` (runs) · key `(run_id, order_id, slice_id)`

`session_date`, `asset`, `side`, `bar_ts_utc`, `qty`, `price`, `value`, `fee`, `slippage_cost`, `fill_status` (`filled`, `partial`, `blocked_lock`, `cap_participation`, `no_cash`, `halted`, `carried`), `stuck` (bool).

### 7.14 `equity` (runs) · key `(run_id, session_date)`

`wealth_rial`, `gold_price`, `wealth_gold` (= `wealth_rial / gold_price`, normalised to 1.0 at start), `w_<asset>` columns (end-of-day weights), `cost_cum`, `turnover_oneway`, `n_stuck`, `cash_pending` (unsettled proceeds).

### 7.15 `trials` (runs) · append-only

Every hyperparameter or configuration trial: `timestamp`, `model`, `params_hash`, `inner_score`, `n_trials_so_far`. Needed for the deflated Sharpe ratio (§8.10).

### 7.16 Feature registry · `data/processed/feature_registry.json`

One entry per feature: `name`, `family` (`ret`, `rv`, `ms`, `mkt`, `mac`, `tg`, `cal`), `lookback_days`, `sources`, `available_at_rule`, `normalization`, `ex_post` (always false), `function`. The truncation-invariance test iterates over this registry (§10).

## 8. Specifications

### 8.1 Clock, alignment and cleaning

**Decision and execution clock (v1).** For each trading day `D`:

- `t_D` = `decision.decision_time_local` (08:30 Tehran) on `D`, converted to UTC. The decision uses only records with `available_at <= t_D`.
- Execution window `W_D` = `[open_D, open_D + exec_window_minutes]`. Orders are sliced across the 5-minute bars of `W_D`.
- End-of-day mark = closing reference price (`mark_price`). Gold and USD are marked with the day's daily value.
- Wealth in gold units: `wealth_gold_D = wealth_rial_D / gold_irr_D`.

**`available_at` per source**

| Source | `available_at` |
|---|---|
| 5-minute bars and index bars | Bar end time |
| `symbol_days` rows | Session close (TAL end if present) |
| Telegram | `published_utc + telegram_latency_minutes`. Use the first-seen date, never `edit_date` |
| Gold / USD daily | The next decision time after the observation (`macro_available: next_decision`) |

So at `t_D` the model sees completed sessions before `D`, all Telegram messages up to 08:30 (including everything that accumulated overnight or while the market was closed) and the previous day's gold/USD. All as-of joins use `available_at`, never event time (`join_asof(strategy="backward")`).

**Session calendar from data.** For each date, derive open and close from the first and last continuous-session bar across the universe. A date is a trading day if at least `calendar.min_symbols_for_trading_day` of the symbols have bars. A Saturday–Wednesday date with no bars is *missing data or a closure*, and the audit must list it. Do not guess which. The fallback hours in config apply only when the data is silent.

**Corporate actions and price levels.** Keep raw and adjusted prices. Detect ex-dates from gaps larger than `band + 1 tick` that are not halts or reopenings, and from any adjusted-close field in the source. Store the backward factor in `adj_factor`.

- Returns and ratios use **adjusted** prices.
- Levels, price limits, locks, ticks and fills use **raw** prices.
- A return window never straddles a future ex-date, so backward adjustment does not leak into features computed at `t`.
- Treat cash dividends as total return (credit by adjustment). Never double count.

**Units.** Normalise everything to rial (`inputs.price_unit`). Flag any day-over-day ratio above 5 or below 0.2 in gold/USD as a possible unit break (rial/toman, redenomination).

### 8.2 The gold numeraire

```text
G(t)    gold price in rial, for the vehicle you would actually hold
ρ_i     gross gold-relative return of asset i over [t, t+h]
        ρ_i = [P_i(t+h) / P_i(t)] / [G(t+h) / G(t)]            gold itself: ρ = 1, variance 0
        g_i = ln ρ_i                                           gold-relative log return
USD     g_usd ≈ -(global gold return) - Δ(local gold premium)  USD is a short on global gold
CASH    g_cash = ln(1 + r_dep·h/365) - ln[G(t+h)/G(t)]         decays unless gold is about to fall
growth  W^g(t+h) / W^g(t) = Σ_i w_i·ρ_i - cost(w_prev -> w)   a value above 1 beats gold
```

Expected gold-relative returns for the allocator:

- GOLD: μ = 0, σ = 0 by construction.
- Stocks: from the stacked signal models (§8.6).
- USD: μ from the macro head for `r_usd - r_gold` over `h` days, defaulting to the EWMA drift of that difference.
- CASH: μ = `r_dep·h/365 - E[r_gold]`. By default `E[r_gold] = h × drift`, where `drift` is the EWMA (half-life `assets.gold_drift_halflife_days`) of gold's daily log return. This matters: gold has drifted up in rial terms, so assuming zero would make cash look better than gold. The macro head adds a tilt only while it passes its rolling out-of-sample check (§8.6). Cash variance equals gold's own variance (cash is deterministic in rial). If `assets.cash_deposit_rate_annual` is null, CASH is excluded from the asset set.

### 8.3 Execution prices and labels (`labels.py` is the only code allowed to look forward)

```text
tp_b          = (high_b + low_b + close_b) / 3                     per 5-minute bar
exec_px(D,i)  = Σ_b tp_b·value_b / Σ_b value_b   over bars in W_D  (volume if value is missing; null if no volume)
exec_adj      = exec_px × adj_factor                               use adjusted prices for returns
r_goldrel_h   = ln[exec_adj(D+h)/exec_adj(D)] - ln[G(D+h)/G(D)]    h = trading sessions ahead, not calendar days
sigma_hat     = EWMA(vol_halflife_days) of daily vol known at t_D  (5-minute RV + squared overnight gap, §8.7)
y_h           = clip( r_goldrel_h / (sigma_hat·√h), -clip_sigma, +clip_sigma )
```

- **Fill ratios.** `fill_ratio_buy(D,i)` is the fraction the backtester's fill model (§8.9) fills for a reference order of `ref_order_frac_adv × adv20_value` placed at the start of `W_D` and sliced across it. `fill_ratio_sell` likewise.
- **Executable target.** `y_exec_h = fill_ratio_buy × y_h`. The unfilled part stays in gold and earns zero gold-relative return, so the models cannot get credit for limit-up days they could never buy.
- **Auxiliary labels.** `beat_gold_h = 1[r_goldrel_h > 0]`. `beat_gold_net_h = 1[r_goldrel_h > hurdle]` with `hurdle` = the gold→stock→gold rotation cost plus two slippage terms (about 1.6% with the default config; always computed from config, never typed in). `lock_dn_next_k` = 1 if any of the next `labels.lock_horizon_days` sessions has `lock_frac_down >= labels.lock_session_threshold`.
- **Uniqueness weights.** For horizon `h`, each label spans `h` sessions. `uniqueness_w_h` = average over those sessions of `1 / (number of overlapping labels for that symbol)`. Use it as the training sample weight.
- **Gold clock.** If gold is only daily, `G(d)` is the day's daily value while stocks use window prices. This is a known approximation. The gold-clock sensitivity test (§8.10) shifts gold by ±1 day. If conclusions change, the edge was a clock artifact.

### 8.4 Features

All features use sessions strictly before `D`, plus Telegram up to `t_D`. Each is registered (§7.16) with its lookback and `available_at` rule.

| Family | Definition (stock `i`, decision day `D`) |
|---|---|
| `ret` | Adjusted log returns over `features.return_windows_days`; the same minus gold's log return over the window (`retg_*`); residual momentum `ret - β·ret_index` with β from a trailing 120-day regression (past data only) |
| `rv` | From adjusted 5-minute log returns `r_b` inside the continuous session (excluding TAL and the opening gap): `rv = Σ r_b²`; `bv = (π/2) Σ \|r_b\|·\|r_{b-1}\|`; `jump_share = max(rv − bv, 0)/rv`; `rskew = √n Σ r_b³ / rv^1.5`; `rkurt = n Σ r_b⁴ / rv²`; `rsj = (rv_up − rv_down)/rv`; Garman–Klass and Parkinson range estimators; squared overnight gap; HAR terms `ln rv_{D-1}`, `ln mean(rv, 5d)`, `ln mean(rv, 22d)` |
| `ms` | `value_z` (log traded value vs. its trailing mean and std), `vwap_dev = ln(close_ref/vwap_day)`, close location value, first-30-minute and last-30-minute volume shares, `avg_trade_value = value/trade_count`, Amihud `\|ret_1d\|/value`, zero-volume bar share, `lock_frac_up/down` (day and 5-day mean), consecutive limit-up and limit-down days, position of the last close inside its band `(close − lo)/(hi − lo)` |
| `mkt` (context) | Index and equal-weight-index returns and vol (from index 5-minute RV), breadth (share of stocks up), lock breadth (share of stocks with `lock_frac >= 0.5`), cross-sectional dispersion, mean pairwise correlation over 60 days, rolling 120-day betas to index, USD and gold (shrunk toward the cross-sectional mean) |
| `mac` (context) | Gold and USD returns and vol, gold/USD ratio returns (a global-gold proxy), USD acceleration `ret_5d − ret_20d/4`, expanding-window z-scores of `ln(index/gold)` and `ln(index/USD)`, gold-fund premium `price/NAV − 1` and its expanding z-score (if NAV exists) |
| `tg` | From §8.5, for the stock's own key, its sector key and the market and macro keys |
| `cal` | Day of week, sessions since last session, pre- and post-holiday flags, sessions since the last market-wide closure, AGM/dividend season flag (Farvardin–Khordad) |

**Normalisation (no global statistics).** Stock-level features: cross-sectional rank-gauss per date (median/MAD scaling as fallback, because 20 names is a small cross-section). Context features: expanding-window z-scores with at least `features.min_history_days` of history. Winsorise at the 1st and 99th percentiles of the training window only. Any scaler that uses cross-time statistics is fitted inside each CV fold on training rows only.

**Selection.** Keep at most `features.max_features` features. Rank by importance stability across *inner* validation folds, never by performance on the outer test folds.

**Optional, if available:** real-versus-legal (individual vs institutional) buy/sell volumes and counts. Net real money flow normalised by value traded and per-capita buyer/seller power are the usual forms, registered as family `ms`.

### 8.5 Telegram pipeline (`nlp_features.py`)

1. **Normalise Persian text.** Unify Arabic and Persian letterforms (ي→ی, ك→ک), strip tatweel and diacritics, convert Persian/Arabic digits to ASCII, normalise ZWNJ spacing, remove URLs and channel signatures. Keep hashtags as words.
2. **Timestamps.** Use the first-seen `date`. Verify the time zone with an hour-of-day histogram (activity should peak in Tehran daytime). Telethon returns UTC but other tools may return naive local time. Set `available_utc = published_utc + latency`.
3. **De-duplicate.** MinHash over 5-word shingles (`datasketch`, 64 permutations, Jaccard threshold 0.85). Keep the first message of each cluster as the event. Store `dup_count`. Virality counts as attention, not as repeated sentiment.
4. **Link entities.** Use `lexicon.yaml`: tickers and company names, sectors, macro and geopolitical topics, queue/halt/band chatter. A message may carry several entity keys.
5. **Score.** Start with the sentiment already in the Parquet. First check how it was produced: if the model or prompt could see later prices, it leaks. Add `sentiment_source`.
6. **Aggregate in event time** with the numba recurrence in §9 (P1.1). For each entity key and half-life `h` in `news_half_lives_hours`:
   - `tg_sent_h`: decayed sum of `sentiment × channel_weight` over first-in-cluster events;
   - `tg_cnt_h`: decayed count; `tg_attn_h`: decayed sum of `dup_count`;
   - `tg_novelty_h`: decayed mean of `1 − max cosine similarity` to the previous 30 days (hashed TF-IDF vectors until embeddings are approved);
   - `tg_surprise_h`: `(tg_cnt_h − EWMA baseline) / EWMA std`, baseline over `features.news_shock_baseline_days`;
   - `tg_disp_h`: decayed std of sentiment across channels, from decayed sums of `x` and `x²`;
   - `tg_closed_accum`: summed sentiment of messages published while the market was closed, since the last session close.
7. **`news_shock_z`** (market level): z-score of `decayed_count × max(0, −mean_sentiment)` against its trailing baseline. Feeds the governor.
8. **Channel weights.** Start with equal weights. Later (M3) use point-in-time reliability: a rolling past-only rank correlation between a channel's daily sentiment and the next-session gold-relative market move, shrunk toward equal weights.
9. **Embeddings (M3, only if an ablation shows lift).** A small multilingual encoder (for example `multilingual-e5-small`, or ParsBERT), fp16, `max_len` 128–256, streamed in chunks of at most 50k messages, written as per-month Parquet with float16 vectors. Reduce to about 32 dimensions with a learned projection inside the sequence net. Never join message-level embeddings into the panel. Supervised heads on embeddings are trained inside each walk-forward fold with out-of-fold predictions feeding the main model.

### 8.6 Models and training protocol (`model_training.py`)

**Targets.** *Decision target A* = `y_exec_h` (fill-weighted, §8.3), used by every mean-forecast model. *Distribution target B* = `y_h`, used by the quantile heads and for calibrating `p_beat_gold` against `beat_gold_net_h`. Models are pooled across symbols. v1 has **no symbol-id feature**, so models cannot memorise identities.

**Walk-forward protocol (per fold from `cv.purged_walk_forward`)**

1. Purge `max(labels.horizons_days) + exec_lag_days` sessions before each test block.
2. Fit scalers and feature selection on training rows only.
3. Inner validation = the last 15% of training days (after the purge). Tune with Optuna, at most `models.tuning.optuna_trials_max` trials per model, and append every trial to `runs/trials.parquet` (§7.15).
4. Refit on the full training window with the chosen parameters and early-stopped iteration count. Predict the test block. Stitch test blocks into `oos_predictions`.
5. The final `cv.lockbox_days` sessions are excluded from everything above and are used once (§8.10).

**Models**

| Model | Spec |
|---|---|
| Ridge | Rank-gauss features, target A, `uniqueness_w` sample weights, alpha from `models.ridge.alphas` on inner validation |
| LightGBM | Parameters from `models.lgbm`. Objective `huber` on target A |
| Sequence net | See below. Mean head on A, quantile heads on B, lock head. 5 seeds |
| Macro heads | Ridge on `context_daily` features for two series: gold's own `h`-day log return, and `r_usd − r_gold`. Used only while their trailing 250-day out-of-sample rank-IC is positive; otherwise they fall back to the drift defaults in §8.2 |
| Stacker | Non-negative least squares over the mean predictions, fitted on out-of-sample predictions of **previous** folds only (equal weights for the first folds) |
| Calibration | Isotonic regression of the stacked score on `beat_gold_net_h`, fitted on previous folds' resolved outcomes only, giving `p_beat_gold` |

**Sequence net (`models.seqnet`)**

- Input per date: tensor `[N_stocks, T, F]` where `T = window_days` and `F` stacks stock-level and context features. Batches are lists of dates, so cross-asset attention sees the whole cross-section.
- Per-stock encoder: input LayerNorm → linear to `hidden` → causal dilated `Conv1d` blocks (kernel 3, dilations from config) with residual, GELU and dropout → attention pooling over time.
- Cross-asset layer: `MultiheadAttention(hidden, attn_heads)` across the stocks of the same date, masked for stocks that are not tradable or not in the universe, with residual and LayerNorm. Optional: replace by a 1–2 layer GAT over a rolling-correlation plus sector graph.
- Heads: mean (Huber on A), three quantiles (pinball loss on B, quantiles from config), lock logit (BCE on `lock_dn_next_k`, weight `lock_loss_weight`).
- Training: AdamW, early stopping on inner validation (`patience`), `seeds` seeds averaged. Assert the parameter count is at most `max_params`.
- Data stays small: a `[days, assets, features]` float32 array of tens of MB. Windows are sliced on the fly.

**Outputs.** For each decision date, stock and horizon: `mu_raw = stacked_score × sigma_hat × √h` (gold-relative log return), `q10/q50/q90` from the sequence net (rescaled the same way), `p_beat_gold`, `p_lock_dn` (from the risk module's lock model blended with the net's lock head), `disagreement` (std of the mean predictions across models and seeds, in vol-normalised units).

**Shrinkage.** `beta_hat` = slope of realized `y_exec` on predicted stacked score over the trailing `shrink.window_days` of resolved out-of-sample observations (labels already resolved at `t`). Then `mu_tilde = clip(beta_hat, shrink.floor, shrink.cap) × mu_raw`. The prior is "no edge versus gold".

**Per-fold diagnostics** (`runs/<id>/fold_metrics.parquet`): out-of-sample rank-IC (Spearman between prediction and realized `y_exec`), IC by month, calibration slope, Brier score of `p_beat_gold`, top-minus-bottom-quintile spread, feature importance.

### 8.7 Risk model (`risk_models.py`)

1. **Stock volatility from 5-minute data.** Pooled OLS (trailing `risk.har_fit_window_days`) of `ln(mean daily rv over next h sessions)` on `ln rv_d`, `ln rv_w`, `ln rv_m` (HAR). Use only labels already resolved at `t`. Add the squared overnight gap: total daily variance = `exp(pred + 0.5 s²) + EWMA(gap²)`, where `s²` is the residual variance. H-day variance = `h ×` that.
2. **Gold and USD volatility.** EWMA of daily log returns, half-life `risk.cov_halflife_days`, scaled by `√h`.
3. **Correlation.** EWMA correlation of daily rial log returns over stocks, gold and USD. Shrink with Ledoit–Wolf toward a single-factor (market) target. Clip eigenvalues at 1e-6.
4. **Assemble in rial space.** `Σ_irr = D R D`. CASH is deterministic in rial, so zero variance and zero covariance.
5. **Map to gold-relative space.** For the `n` non-gold assets with gold last, `A = [I_n | −1_n]` and `Σ_g = A Σ_irr Aᵀ`. GOLD gets a zero row and column. Place everything in `ASSET_ORDER`. (This identity is unit-tested against a direct covariance of `r_i − r_gold`.)
6. **Stress overlay.** If `lock_breadth >= risk.stress.lock_breadth_threshold`, blend the correlation matrix toward all-ones: `R ← (1−λ)R + λ·J`, `λ = corr_blend`, then rebuild `Σ`.
7. **Lock/halt model.** Small GBM or logistic regression: `P(lock-down in next k sessions)` on `lock_dn_next_k` with the `ms`, `rv`, `mkt` and `tg` features. Also estimate `E[extra loss | lock]` as the average gold-relative return over the following sessions after past lock-down sessions (shrunk toward `band_pct × 2` when fewer than 30 samples). Stuck loss = `p_lock_dn × E[extra loss | lock]`.
8. **Stress indicators** stored with each forecast: `lock_breadth`, `corr_avg` (and its z-score against its trailing median), `news_shock_z`.

### 8.8 Allocator and governor (`portfolio_allocator.py`)

All quantities are in gold units over the horizon `h = labels.main_horizon`: `mu_tilde`, `Sigma_h = Σ_g` (H-day covariance), costs paid once per trade.

```text
maximize    mu_netᵀ w − (κ_eff/2)·wᵀ Σ_h w − c_buyᵀ b − c_sellᵀ s − λ·1ᵀ(b+s)
over        w = w_prev + b − s,   b ≥ 0, s ≥ 0
subject to  Σ b = Σ s                              (budget identity, fully invested across GOLD/CASH/USD/stocks)
            0 ≤ w ≤ cap                            (conviction and liquidity caps)
            b_i ≤ buy_ok_i,   s_i ≤ sell_ok_i·w_prev_i
            Σ b ≤ max_one_way_turnover
            Σ_stocks w ≤ max_equity_weight         (governor)
```

**Inputs and derived quantities**

- `mu_net_i = mu_tilde_i − stuck_loss_i` for stocks, `mu_tilde_i` for USD and CASH, 0 for GOLD.
- `κ = 1 / kelly_fraction`. `κ_eff = κ × (1 + m_lock·s_lock + m_news·s_news + m_corr·s_corr)` where each `s_j = clip(indicator_j / threshold_j, 0, 1)` and `m_j` come from `allocator.governor.kappa_mult`. Thresholds: `lock_breadth_threshold`, `news_shock_z = 3`, `corr_spike_z = 3`.
- `stress_score = max(s_lock, s_news, s_corr)`. `max_equity_weight = max(floor, 1 − stress_score)`.
- If `lock_breadth >= no_new_buys_lock_breadth`, set `buy_ok = 0` for every stock.
- Conviction (stocks):

```text
conv_i = clip((p_beat_i − p0)/(p1 − p0), 0, 1) × (1 − clip(disagreement_i/disagreement_max, 0, 1))
         × (1 − clip(p_lock_dn_i / p_lock_max, 0, 1))
cap_conv_i = base_cap + (1 − base_cap) × conv_i
cap_liq_i  = min(1, adv_cap × adv20_value_i / wealth_rial)
cap_i      = min(cap_conv_i, cap_liq_i)
```

- GOLD, CASH: cap 1. USD: cap 1 if `usd_tradable`, else cap 0 and `buy_ok = 0` (USD still informs signals).
- **Masks from the prior session** (decisions are pre-open): `buy_ok_i = 0` if the stock's last continuous bar was pinned at the upper limit, is halted, or is outside the universe. `sell_ok_i = 0` if its last bar was pinned at the lower limit or it is halted. Pessimistic by design (G12).
- **Cost vectors** from `tse.fees` by instrument class (stock, fund, coin/gram, USD). GOLD costs use the configured gold vehicle. CASH costs 0.
- **Post-processing.** Drop trades smaller than `allocator.min_trade_frac` of wealth, re-normalise, and attach `reason_codes`.
- **Failure handling.** If the solver fails or returns NaN, keep `w_prev`, log `solver_failed`, and never crash the backtest.
- **Winner-take-all.** It is not a mode. It appears when one asset's `mu_net` is large relative to `κ_eff·σ²` and its cap allows it. Stocks can only get there through the conviction gate; gold, USD and cash face no such gate.

### 8.9 Fill model and backtester (`tse_rules.fill_order`, `backtester.py`)

**Fill model (per order, per symbol, per session)**

```text
remaining = order_value                        (rial, positive)
for bar b in W_D, starting latency_bars after the window opens:
    pinned_against = (BUY  and low_b  >= hi − tol) or (SELL and high_b <= lo + tol)
    if pinned_against or value_b <= 0: continue
    take  = min(remaining, participation_cap × fill_mult × value_b)
    slip  = base_bps/1e4 + range_coef × (high_b − low_b)/close_b × take/(participation_cap × fill_mult × value_b)
    price = tp_b × (1 + slip) for BUY, tp_b × (1 − slip) for SELL, clipped to [lo, hi]
    fee   = fees[side] × take × cost_mult
    record slice; remaining −= take; stop when remaining == 0
unfilled = remaining
```

A pinned bar with tiny volume means the queue is locked; a pinned bar with heavy volume means the queue is being consumed, but without order-book data you cannot know your queue position, so the pinned side never fills.

**Daily loop**

1. Read `weights` at `t_D`. Convert to target values using the last end-of-day wealth. Order deltas = target − current.
2. Add unfilled sells carried from `D−1` (`unfilled_sell_policy`). A carried sell overrides a new target that wants more of that stock.
3. Release settled proceeds (`cash_lag_days`, or immediately if `proceeds_reusable_same_day`).
4. Execute sells, then buys limited by available cash. Stocks use the fill model. The gold and USD legs trade at one price per day by `gold_exec_mode`:
   - `pessimistic`: buy at `max(G_{D-1}, G_D)·(1 + half_spread)`, sell at `min(G_{D-1}, G_D)·(1 − half_spread)`;
   - `mid`: average of the two closes; `prev_close`: `G_{D-1}`.
   Apply the vehicle's fees (`gold_fee_class`).
5. Mark at the end of day: stocks at the closing reference, gold and USD at the daily value. Halted stocks stay at the last price. Positions are held in **adjusted shares** (shares × `adj_factor` at the trade date) and marked with adjusted prices, so dividends and splits are credited as total return. This assumes immediate reinvestment at the ex-date, which is slightly optimistic because dividends are paid later. Record this in the report.
6. Write ledger rows, equity, weights, cumulative costs, and the number of stuck positions.

**Invariants (tests)**

- Wealth conservation: `Δwealth = Σ position×Δprice − fees − slippage` within float tolerance.
- Cash is never negative; holdings are never negative.
- No fill when the order's side is pinned at the limit.
- Filled value per bar never exceeds `participation_cap × fill_mult × value_b`.
- `cost_mult = 2` exactly doubles fees (slippage unchanged).
- Same inputs, same ledger (determinism).
- 100% gold with no trades gives `wealth_gold = 1.0` exactly.

**Baselines (all run through the same simulator, same costs)**

| Name | Rule |
|---|---|
| `gold` | 100% gold |
| `equal_weight_stocks` | Equal weight across eligible stocks, rebalanced monthly |
| `fifty_fifty` | 50% gold, 50% equal-weight stocks, rebalanced monthly |
| `trend_index_gold` | Hold equal-weight stocks while `ln(index/gold)` is above its 100-day average (data before `D` only, 1% hysteresis), else gold |
| `momentum_top3` | Each month, the 3 stocks with the best 60-day gold-relative momentum (skipping the last 5 days), only if that momentum is positive, else gold |

**Pessimism knobs** (`backtest.pessimism`): `cost_mult`, `fill_mult`, `latency_bars`, `band_shift` (adds to the band percentage used for limits and locks).

### 8.10 Metrics, acceptance and stress (`metrics.py`, `report.py`)

All metrics are computed on gold-denominated wealth `W^g`. Daily gold-relative log return `rel_t = ln(W^g_t / W^g_{t−1})`.

- **Annualised excess** = `mean(rel) × tdy`, where `tdy = metrics.trading_days_per_year`. **IR** = `mean(rel)/std(rel) × √tdy`.
- **Confidence intervals**: stationary bootstrap (`metrics.bootstrap`) on `rel`, block length by Politis–White (fallback `ceil(T^(1/3))`).
- **Rolling hit rate**: share of rolling windows (`rolling_windows_days`) with positive cumulative `rel`.
- **Max relative drawdown** and **time under water**, both on `W^g`.
- **Cost drag, turnover, fill ratio, stuck days**, from the ledger and equity tables.
- **Attribution**: contribution of each asset's gold-relative return to `rel`, split into selection (stock vs. stock), timing (equity weight over time) and cost.
- **Deflated Sharpe ratio** (Bailey and López de Prado, 2014) from the per-period IR, skew, kurtosis, sample length and the trial count in `trials.parquet`.
- **PBO** by combinatorially symmetric cross-validation (Bailey, Borwein, López de Prado and Zhu, 2017) over the matrix of daily `rel` for all evaluated configurations (16 blocks).

**Acceptance (owner-adjustable defaults under `acceptance:` in config)**

1. Terminal gold-wealth ratio above 1 and annualised excess above 0, with the 90% bootstrap interval's lower bound above 0. If the sample is too short to reject zero, label the result *not proven* instead of passing it.
2. Beats every baseline on terminal gold-wealth and on IR, after costs.
3. Rolling 120-day outperformance hit rate at least 60%.
4. Maximum relative drawdown no larger than the owner's tolerance (`acceptance.max_rel_drawdown`, default 0.15).
5. Still at or above 1.0 gold-wealth under `cost_mult = 2` and `fill_mult = 0.5` together.
6. DSR at least 0.95 and PBO below 0.5.
7. Leakage suite green (§10).

**Stress sweeps (every report)**: `cost_mult ∈ {1, 1.5, 2}`; `fill_mult ∈ {1, 0.5}`; one extra day of latency; `band_shift = ±0.01`; drop the 10 best days; gold-clock shift of −1, 0, +1 days; eligible-universe-only results; and a **closure replay**: inject 3-day lock-down episodes at random dates on a random 20% of held stocks and report the damage.

**Statistical reality.** The t-statistic is about `IR × √years`. Telling a true IR of 1 from luck at `t = 2` takes roughly four years of out-of-sample data. Report intervals, not point estimates, and prefer fewer knobs.

**Lockbox.** The final `cv.lockbox_days` sessions are run once through the finished pipeline (`--lockbox`). The CLI writes `runs/lockbox_log.json` and refuses a second run unless `--force` is passed (which is also logged).

## 9. Module prompts (ready to paste)

Start every agent task with the Global rules (§2), then paste exactly one prompt below. The agent opens `BLUEPRINT.md`, reads the sections named under `READ FIRST`, writes the listed tests first, and stops at each milestone gate (§11).

### Milestone M0: foundations, simulator, baselines

```text
TASK P0.1: scaffold, typed config, data-contract validation, manifests, CLI skeleton
READ FIRST: BLUEPRINT.md §2, §4, §5, §7
DO
  1. Create the layout in §4 (empty modules with docstrings), pyproject.toml, requirements.txt, and a
     Makefile with the targets in §4.
  2. src/tsegold/config.py: pydantic v2 models mirroring §5 exactly (nested). Loader reads
     configs/default.yaml and accepts overrides such as `--set tse.participation_cap=0.03`. Unknown keys
     raise. Derived properties: kappa = 1/kelly_fraction, and rotation_hurdle (gold vehicle -> stock ->
     gold vehicle fees plus two stock-side slippage terms, §8.3).
  3. Contract tooling: ContractError; validate_table(df, contract) checking columns, dtypes, key
     uniqueness, sort order and forbidden nulls; Python dict contracts for every table in §7.
  4. Manifest writer/reader (input hashes, config hash, git commit, row counts, key min/max).
  5. JSON-lines logging, seed_everything(seed), and a per-stage timer plus peak-memory logger.
  6. cli.py with typer commands for every Makefile target. Stubs may raise NotImplementedError.
TESTS (write first): defaults load; unknown key fails; override works; validate_table catches a wrong
  dtype, a duplicate key, an unsorted key and a forbidden null; manifest hash is stable across runs;
  rotation_hurdle for default fees equals 0.0148595 + 2*5e-4 within 1e-9.
DONE WHEN: `make check` passes on the stubs.
DO NOT: implement any market logic here.
```

```text
TASK P0.2: src/tsegold/tse_rules.py (pure functions, depends only on numpy and the stdlib)
READ FIRST: BLUEPRINT.md §2, §5 (tse block), §6, §8.9
IMPLEMENT
  band_limits(ref_price, band_pct, tick) -> (lo, hi)         round inward to the tick
  infer_tick(prices) -> float                                 gcd of positive price differences, sanity-checked
  band_pct_for(date, symbol, overrides_df, default) -> float  '*' wildcard rows, open-ended end_date, later rows win
  lock_flags(low, high, lo, hi, tol) -> (up, down)            vectorised
  fee(side, instrument_class, value, cfg) -> float            fractions from cfg.tse.fees (half-spreads are the caller's job)
  rotation_hurdle(cfg) -> float                               same definition as in config.py
  fill_order(side, order_value, bars, lo, hi, cfg) -> (slices, unfilled_value)    the fill model in §8.9
Reference code for the two functions that are easy to get subtly wrong:

    def band_limits(ref_price, band_pct, tick, eps=1e-9):
        hi = np.floor(ref_price * (1 + band_pct) / tick + eps) * tick   # eps guards float error
        lo = np.ceil(ref_price * (1 - band_pct) / tick - eps) * tick
        return lo, hi

    def lock_flags(low, high, lo, hi, tol):
        up = low >= hi - tol        # whole bar printed at the upper limit
        down = high <= lo + tol     # whole bar printed at the lower limit
        return up, down

  If the data source has published max/min allowed prices, provide a separate helper that prefers them
  over reconstruction.
TESTS: stock round trip = 0.012512; gold fund -> stock -> gold fund = 0.0148595 (within 1e-12); band
  rounding for several ticks with 3% and 1% bands, compared with exact Fraction arithmetic over a grid of
  prices; override wildcard and date ranges; lock detection on synthetic bars, including a bar that
  touches the limit but is not pinned; fill_order: no fill on the pinned side, participation cap
  respected, slippage rises with participation, fill_mult=0.5 halves the filled value, latency_bars
  skips bars, prices clipped to [lo, hi], unfilled value reported exactly.
DONE WHEN: all tests pass.
```

```text
TASK P0.3: src/tsegold/calendar.py
READ FIRST: BLUEPRINT.md §2, §7.1–7.2, §8.1
IMPLEMENT
  local_to_utc(dt) / utc_to_local(ts)                    Asia/Tehran via zoneinfo + tzdata
  session_date_of(ts_utc) -> date                         Tehran local date
  jalali_to_gregorian(y, m, d) / gregorian_to_jalali(date)    jdatetime or persiantools, at the edges only
  build_sessions(bars_5m, cfg) -> sessions                §7.2. Open/close from the first/last continuous bar
                                                          across the universe; TAL bars kept separate;
                                                          source = 'data' or 'fallback'
  decision_ts(session_date, cfg), exec_window(session_row, cfg)
  trading_days_ahead(sessions, D, h) -> date              h sessions ahead, skipping closed days
  closed_market_intervals(sessions) -> [(start_utc, end_utc)]   for the closed-market news accumulation
TESTS: a summer-2021 timestamp resolves to UTC+4:30 and a summer-2023 timestamp to UTC+3:30 (Iran dropped
  DST in 2022); Jalali round trip for every day across a leap and a non-leap Jalali year, including
  Esfand 29/30; sessions from synthetic bars with a shortened day, a TAL phase and a missing day;
  trading_days_ahead skips Thursday, Friday and closures; fallback rows are flagged; a Saturday–Wednesday
  date with no bars is reported as 'missing_or_closed' and never silently dropped.
DONE WHEN: tests pass.
```

```text
TASK P0.4: src/tsegold/data_preprocessing.py and the data audit
READ FIRST: BLUEPRINT.md §2, §6, §7.1–7.5, §8.1, §12
STEP 1 (before any cleaning code): write `tsegold inspect`. For every raw input it prints columns, dtypes,
  row counts, min/max timestamps, null counts and 5 sample rows, and writes docs/DATA_NOTES.md. Compare
  with §7. If anything required is missing or ambiguous (time zone, raw vs adjusted prices, units, session
  hours, symbol names, Telegram timestamp field, sentiment provenance), STOP and ask the human (G13).
STEP 2: adapters read_bars_5m / read_indices / read_macro / read_telegram -> contract tables (§7.1, 7.4,
  7.5), read lazily (Polars scan) and per symbol.
STEP 3: cleaning in this order: dedupe + sort -> tz to UTC -> session assignment (calendar.py) -> unit
  normalisation -> OHLC sanity -> reference price and band limits (tse_rules) -> lock flags ->
  corporate-action detection and adj_factor -> symbol_days aggregates (exec_px, exec_value, lock
  fractions, window-lock flags, adv20_value excluding the day itself, in_universe) -> macro_daily with
  available_at and unit checks -> tg_events skeleton (normalised text, available_utc, first-seen date).
STEP 4: reports/data_audit.md following §12, listing every anomaly with counts and examples.
OUTPUTS: data/interim/{bars_5m, index_bars_5m, sessions, symbol_days, macro_daily, tg_events}.parquet + manifests.
TESTS: synthetic fixtures with a known ex-date (the adjusted return stays inside the band), a bar pinned at
  the limit, a halt and a shortened session; no bar crosses a session boundary; symbol_days aggregates
  equal manual sums; adv20_value never includes the current day (truncation test on symbol_days); the
  macro unit-break detector fires on a x10 jump; tz conversion across the 2022 DST change.
DONE WHEN: `make audit data` runs on the real files, the audit has no unexplained anomalies, and the human
  has signed off the assumptions in docs/DATA_NOTES.md.
DO NOT: forward-fill returns, drop rows silently, or guess units or time zones.
```

```text
TASK P0.5: src/tsegold/backtester.py (execution simulator + baselines)
READ FIRST: BLUEPRINT.md §2, §5, §6, §7.8–7.14, §8.1, §8.9
IMPLEMENT
  run_backtest(weights, bars, symbol_days, macro_daily, sessions, cfg, run_id) -> ledger, equity
  the daily loop in §8.9: fill model via tse_rules.fill_order, cash ledger with settlement lag, gold/USD
  legs by gold_exec_mode, adjusted-share positions, stuck/carry logic, halts
  the five baseline weight generators in §8.9, run through the same simulator
  CLI: `tsegold backtest --weights <path> | --baseline <name> --run-id <id> [--set backtest.pessimism.cost_mult=2]`
TESTS: every invariant listed in §8.9 (wealth conservation, cash >= 0, no negative holdings, no fill on the
  pinned side, per-bar participation cap, cost_mult doubles fees, determinism, 100% gold gives
  wealth_gold == 1.0); the cash lag blocks same-day reuse when configured; a carried sell exits when the
  limit-down lock ends; a halted stock stays at its last mark; the equal-weight baseline in a synthetic
  two-stock world matches a hand calculation.
DONE WHEN: all five baselines run end to end on real data and the ledger explains every rial of P&L.
DO NOT: fill at the closing price, or let any order fill on a bar where its side is pinned at the limit.
```

```text
TASK P0.6: src/tsegold/metrics.py and a minimal report.py
READ FIRST: BLUEPRINT.md §2, §8.10
IMPLEMENT
  rel_log_returns, annualised_excess, information_ratio, stationary_bootstrap_ci (Politis–White block length,
  fallback ceil(T**(1/3))), rolling_hit_rate, max_rel_drawdown, time_under_water, cost_drag, turnover,
  fill_ratio, attribution(ledger, equity)
  deflated_sharpe(sr, n_trials, T, skew, kurt, trial_sr_var) per Bailey & López de Prado (2014); SR in
  per-period units, kurtosis non-excess
  pbo_cscv(returns_matrix[T x N_configs], n_blocks=16) per Bailey, Borwein, López de Prado & Zhu (2017)
  report.py: markdown tear sheet + PNGs: gold-unit equity against the flat gold line, rolling 120-day
  relative return, relative drawdown, weights heatmap, turnover and cost drag, fill ratio and stuck days,
  stress-sweep table, baseline comparison table
TESTS: a zero-excess series gives IR 0 and hit rate near 0.5; a constant positive excess gives hit rate 1
  and drawdown 0; the bootstrap CI covers the true mean in at least 90% of 300 simulated series; DSR falls as
  n_trials grows; PBO is near 0.5 for pure-noise configs and near 0 when one config dominates every block;
  every metric returns identical values when run twice.
DONE WHEN: the five baselines have full tear sheets.
```

### Milestone M1: features, labels, validation, baseline models

```text
TASK P1.1: src/tsegold/nlp_features.py (Telegram, no embeddings yet)
READ FIRST: BLUEPRINT.md §2, §7.5–7.6, §8.1, §8.5
IMPLEMENT
  normalise_fa(text) -> str            letterforms, digits, ZWNJ, tatweel, diacritics, URLs, signatures; idempotent
  dedupe_events(df) -> df              MinHash (datasketch, 5-word shingles, 64 permutations, Jaccard 0.85);
                                       first-in-cluster wins; dup_count
  link_entities(df, lexicon) -> df     entities, topics
  decayed_sum(...) as below, and build_tg_features(events, decision_grid, cfg) -> tg_features_daily with all
  half-lives: sent, cnt, attn, novelty (hashed TF-IDF cosine), surprise, disp, closed_accum, news_shock_z
Core recurrence (O(n+m), cannot look ahead; float64 seconds, all arrays sorted; from numba import njit):

    @njit(cache=True)
    def decayed_sum(ev_t, ev_x, grid_t, half_life):
        out = np.zeros(len(grid_t))
        lam = np.log(2.0) / half_life
        state = 0.0
        last = ev_t[0] if len(ev_t) > 0 else 0.0
        j = 0
        for k in range(len(grid_t)):
            while j < len(ev_t) and ev_t[j] <= grid_t[k]:
                state = state * np.exp(-lam * (ev_t[j] - last)) + ev_x[j]
                last = ev_t[j]
                j += 1
            if state != 0.0:
                out[k] = state * np.exp(-lam * (grid_t[k] - last))
        return out

  ev_t must be available_utc, never published_utc. Dispersion comes from decayed sums of x and x^2.
TESTS: decayed_sum equals a brute-force sum (max abs error < 1e-9); truncation invariance (dropping events
  after grid time g never changes the value at g); empty event array; same output when the input is
  shuffled and then sorted; normalise_fa is idempotent and maps ي/ك and Persian digits; dedupe keeps the
  earliest message and counts duplicates; entity linking on the seed lexicon; an hour-of-day histogram
  utility (Tehran time and UTC, for human review) shows synthetic activity centred at 14:00 Tehran as
  10:30 UTC.
DONE WHEN: tests pass, and tg_features_daily on the real data passes the truncation test on 20 sampled
  decision dates.
DO NOT: use edit_date, use published_utc for availability, join messages to the panel at message level,
  or compute embeddings.
```

```text
TASK P1.2: src/tsegold/feature_engineering.py
READ FIRST: BLUEPRINT.md §2, §7.7–7.8, §7.16, §8.1, §8.4
IMPLEMENT
  one function per family (ret, rv, ms, mkt, mac, tg, cal), each registered with
  @register_feature(name, family, lookback_days, sources, available_at_rule)
  build_panel(interim_tables, tg_features, cfg) -> panel_daily, context_daily, feature_registry.json,
  computed per symbol, written as partitions, float32
  normalisation exactly as §8.4: rank-gauss per date for stock features, expanding z-scores for context
  features, no global statistics
  CLI: `tsegold build-features`
TESTS (tests/test_no_lookahead.py, parametrised over every registered feature):
  - truncation invariance: features computed on data truncated at t equal the full-run features at t, for
    at least 20 random probe dates per feature
  - panel_daily contains no ex-post columns (forbidden name patterns: exec_px*, fill_ratio*, y_*,
    r_goldrel*, beat_gold*, lock_dn_next*, uniqueness_w*)
  - canary: a pure-noise feature gets about zero importance in a quick LightGBM; a deliberately leaky
    feature (next-day return) is caught by the truncation test
  - no feature is constant, all-null or infinite; the null rate is documented per feature
  - peak RSS is logged and the build never loads all 5-minute bars at once
DONE WHEN: tests pass, the registry lists at most features.max_features features before selection, and
  `make features` completes inside the memory budget.
DO NOT: use global means or standard deviations, adjusted prices for level features, or any symbol_days
  row whose available_at_utc is after the decision time.
```

```text
TASK P1.3: src/tsegold/labels.py and src/tsegold/cv.py
READ FIRST: BLUEPRINT.md §2, §7.9, §8.3, §8.6, §8.10 (lockbox)
IMPLEMENT labels.py (the only module allowed to look forward):
  exec_px, r_goldrel_h, sigma_hat, y_h, y_exec_h, fill_ratio_buy/sell (tse_rules.fill_order on a
  reference order), beat_gold_h, beat_gold_net_h (hurdle from config), lock_dn_next_k, uniqueness_w_h.
  The panel must be a complete (symbol x trading day) grid; halts are rows with tradable = False.
  Horizons count trading sessions through calendar.trading_days_ahead, never by shifting rows on an
  incomplete grid.
IMPLEMENT cv.py:

    def purged_walk_forward(n_days, min_train=500, test_len=21, step=21, horizon=5, exec_lag=1):
        for test_start in range(min_train, n_days - test_len + 1, step):
            train_end = test_start - horizon - exec_lag    # train labels must resolve before the test opens
            yield np.arange(0, train_end), np.arange(test_start, test_start + test_len)

  plus cpcv_splits(n_days, n_groups, n_test_groups, horizon, embargo) (the embargo follows each test block,
  because CPCV has training data on both sides), assert_no_overlap(train_idx, test_idx, horizon, exec_lag),
  and lockbox_guard(run_log), which refuses a second lockbox run unless --force is passed (logged).
TESTS: for every fold max(train) + horizon + exec_lag < min(test); CPCV never leaves a train label that
  overlaps a test block or its embargo; labels are null for rows without enough future; one missing day in
  the grid changes labels only where it should; fill ratios use the same fill model as the backtester
  (identical results on a shared fixture); uniqueness weights are 1 for non-overlapping labels and below 1
  otherwise; label-shuffle harness (shuffle labels within each date, run a quick ridge, assert the
  out-of-sample IC is within 2 standard errors of 0); the lockbox guard blocks the second run.
DONE WHEN: tests pass.
```

```text
TASK P1.4: src/tsegold/model_training.py, stage A (ridge + LightGBM + stacker + calibration + shrinkage)
READ FIRST: BLUEPRINT.md §2, §5 (models, cv), §7.10, §8.6
IMPLEMENT
  walk-forward loop over cv.purged_walk_forward. Per fold: scalers and feature selection on train rows only,
  inner validation, Optuna (at most models.tuning.optuna_trials_max trials, every trial appended to
  runs/trials.parquet), refit, predict the test block
  RidgeModel and LGBMModel (no symbol-id feature), both fitted with uniqueness weights on target A
  stacker (NNLS on previous folds' out-of-sample predictions only), isotonic calibration for p_beat_gold
  (previous folds only), shrinkage with beta_hat over the trailing window (§8.6)
  outputs: runs/<run_id>/oos_predictions.parquet (§7.10), fold_metrics.parquet, per-fold artifacts under
  models/<run_id>/fold_k/
  CLI: `tsegold train --stage A --run-id <id>`
TESTS: no fold sees a label that resolves after its test_start; stacker weights at fold k use only folds
  before k; a model fitted on shuffled labels has out-of-sample IC within 2 standard errors of 0;
  deterministic given the seed; peak memory is logged; a fold with too few rows fails loudly instead of
  fitting.
DONE WHEN: oos_predictions covers every session after the warm-up (excluding the lockbox), fold_metrics
  shows the per-fold rank-IC, and gate M1 (§11) has been evaluated and recorded in docs/GATES.md.
DO NOT: tune on test folds, use a random split anywhere, or add features after seeing test-fold results
  without logging a new trial.
```

### Milestone M2: risk, allocator, integration

```text
TASK P2.1: src/tsegold/risk_models.py
READ FIRST: BLUEPRINT.md §2, §7.11, §8.7
IMPLEMENT: HAR-RV fit and forecast (pooled, resolved labels only), overnight-gap variance, EWMA vol for
  gold and USD, EWMA correlation with Ledoit–Wolf single-factor shrinkage, eigenvalue clipping, rial-space
  covariance, gold-relative mapping Σ_g = A Σ_irr Aᵀ with A = [I | -1], stress overlay, lock/halt model
  (small GBM or logistic) with E[extra loss | lock], stress indicators. Output
  runs/<run_id>/risk_forecasts.parquet
TESTS: Σ_g from the mapping equals np.cov of (r_i - r_gold) to 1e-12 on random data; Σ_g is PSD; the GOLD
  row and column are zero; CASH variance equals gold's variance; the stress overlay raises average
  correlation and never lowers it; HAR uses only resolved labels (truncation test); forecasts are finite
  for every date after the warm-up.
DONE WHEN: `make risk` writes forecasts for every out-of-sample date.
```

```text
TASK P2.2: src/tsegold/portfolio_allocator.py
READ FIRST: BLUEPRINT.md §2, §5 (allocator), §6, §7.12, §8.8
IMPLEMENT: build_inputs(oos_predictions, risk_forecasts, symbol_days, state) -> arrays in ASSET_ORDER;
  conviction gate and caps; governor (κ_eff, max_equity_weight, no-new-buys rule); masks from the prior
  session; cost vectors; solve(); post-processing (minimum trade size, renormalise, reason codes);
  allocate_day() and allocate_all() writing weights.parquet. If cash_deposit_rate_annual is null, drop CASH.
Reference solve (inputs in gold units over horizon h; index 0 is GOLD with mu = 0 and a zero row and column
in Sigma; symmetrise Sigma and add 1e-10 to its diagonal first; equity_mask is 1 for stocks, else 0):

    import cvxpy as cp, numpy as np
    def solve(mu, Sigma, w_prev, c_buy, c_sell, buy_ok, sell_ok, cap, kappa, lam,
              max_one_way, equity_mask, max_equity):
        n = len(mu)
        b = cp.Variable(n, nonneg=True)
        s = cp.Variable(n, nonneg=True)
        w = w_prev + b - s
        util = (mu @ w - 0.5 * kappa * cp.quad_form(w, cp.psd_wrap(Sigma))
                - c_buy @ b - c_sell @ s - lam * cp.sum(b + s))
        cons = [w >= 0, w <= cap, cp.sum(b) == cp.sum(s), b <= buy_ok, s <= sell_ok * w_prev,
                cp.sum(b) <= max_one_way, equity_mask @ w <= max_equity]
        cp.Problem(cp.Maximize(util), cons).solve()
        return w_prev if w.value is None else np.clip(np.asarray(w.value).ravel(), 0.0, 1.0)

TESTS (small hand-built problems): an edge below the rotation hurdle leaves 100% in gold; a large edge with
  cap = 1 and loose turnover goes all-in on one asset; the same edge at kappa = 6 splits across two
  assets; buy_ok = 0 on the best asset buys the second best; sell_ok = 0 keeps a position even when mu is
  very negative; caps are respected; max_equity binds under stress; solver failure returns w_prev; weights
  sum to 1 within 1e-9; the conviction gate is monotone in p_beat, disagreement and p_lock_dn. Validate the
  formulation against an independent scipy SLSQP solve on a 4-asset problem.
DONE WHEN: tests pass and `make allocate` writes weights for every out-of-sample date.
DO NOT: add shorting, leverage or any hard-coded all-in rule. Concentration comes only from the objective
  and the caps.
```

```text
TASK P2.3: integration run, stress sweeps, report
READ FIRST: BLUEPRINT.md §8.9, §8.10, §11 (gate M2)
IMPLEMENT: `tsegold run-all --run-id <id>` = train (stage A) -> risk -> allocate -> backtest -> baselines
  -> report. `tsegold stress --run-id <id>` runs every sweep in §8.10 (cost, fill, latency, band_shift,
  drop-best-10-days, gold-clock shift, eligible-universe-only, closure replay) and writes a table. Trial
  return matrices feed DSR and PBO.
TESTS: sweeps are monotone where they must be (higher cost never improves terminal gold-wealth); a
  gold-clock shift of 0 reproduces the main run exactly; the closure replay changes only the injected
  episodes.
DONE WHEN: reports/<run_id>/report.md has the baseline comparison, the stress table, DSR/PBO and the
  acceptance checklist (§8.10) marked pass, fail or not proven.
```

### Milestones M3–M5: richer models, optional RL, paper trading

```text
TASK P3.1: model_training.py stage B (sequence net, macro heads, stacker v2)
READ FIRST: BLUEPRINT.md §2, §5 (seqnet), §8.6
IMPLEMENT: dataset that builds [N_stocks, T, F] windows on the fly from a float32 array; SeqNet exactly as
  §8.6 (causal dilated conv encoder, attention pooling, masked cross-asset attention, mean / quantile /
  lock heads); training loop with early stopping and 5 seeds; parameter-count assertion; macro heads (ridge
  on context features) with the rolling-IC switch and drift fallbacks; stacker v2 that includes the SeqNet
  mean; quantiles and disagreement written to oos_predictions.
TESTS: parameter count <= models.seqnet.max_params; causality (changing a future day inside the window
  leaves earlier encoder states unchanged); masked stocks do not influence the others; quantiles are
  ordered (q10 <= q50 <= q90) after post-processing; the lock head output is in [0, 1]; deterministic
  given the seed; peak memory logged.
DONE WHEN: gate M3 (§11) is met, otherwise SeqNet stays disabled.
```

```text
TASK P3.2 (optional): Telegram embeddings
READ FIRST: BLUEPRINT.md §2, §8.5 item 9
IMPLEMENT: streamed encoder (sentence-transformers, small multilingual model), fp16, chunks of at most 50k
  messages, per-month Parquet with float16 vectors; learned projection inside the SeqNet (no PCA fitted on
  the full history); novelty switches from hashed TF-IDF to embedding cosine; out-of-fold supervised heads
  inside the walk-forward.
TESTS: chunked output equals un-chunked on a sample; peak memory stays below the logged budget; embedding
  rows align 1:1 with tg_events keys; no message-level embedding appears in panel_daily.
DONE WHEN: the ablation (with vs without embeddings) passes the same paired-bootstrap rule as P3.1.
  Otherwise delete the feature.
```

```text
TASK P4.1 (optional, only after gates M2 and M3 are recorded): src/tsegold/rl_meta_controller.py
READ FIRST: BLUEPRINT.md §2, §8.8, §8.9
IMPLEMENT: a gymnasium environment wrapping the backtester and allocator.
  State: ensemble summary statistics (top-k mu_net/sigma, mean p_beat, mean disagreement), stress
  indicators, current weights, relative drawdown, lock breadth.
  Action (continuous, 3 numbers): kappa multiplier in [0.5, 3], single-name cap in [0.1, 1.0],
  turnover-penalty multiplier in [0.5, 4].
  Reward: daily gold-relative log growth net of costs, minus a drawdown penalty.
  Start with a contextual bandit; use PPO (stable-baselines3, 64x64 MLP) only if multi-step effects matter.
  Train inside walk-forward windows with randomised costs and injected lock and closure episodes; evaluate
  only out of sample.
TESTS: env steps are deterministic given the seed; action bounds are respected; the reward equals the
  backtester's gold-relative growth; the policy never touches weights directly (only the allocator knobs).
DONE WHEN: gate M4 (§11) is met. Otherwise delete the module.
```

```text
TASK P5.1: daily paper-trading job
READ FIRST: BLUEPRINT.md §2, §8.1, §8.8, §11 (gate M5)
IMPLEMENT: `tsegold daily`, run before 08:30 Tehran time: incremental data update, features for the latest
  decision date, load the latest fold models, predict, allocate, and write
  orders/target_weights_<date>.csv (asset, current weight, target weight, reason codes, expected cost) for
  manual execution. After the session, ingest the actual fills (CSV) and compare with the simulator's
  predicted fills (fill ratio, slippage, costs). Monitor feature drift (population stability index),
  calibration slope, and realised versus simulated fill ratio.
TESTS: the daily job on a historical date reproduces the backtest weights for that date; a missing input
  file stops the job with a clear error; no future data is read.
DONE WHEN: several months of paper trading show realised fills and costs consistent with the simulator
  (the owner defines the tolerance).
```

## 10. Test suite specification

`make check` runs the fast tests. Mark slow tests with `@pytest.mark.slow`; they run before every milestone gate.

| File | What it proves |
|---|---|
| `test_config_contracts.py` | Config loads and rejects unknown keys; contract validation catches dtype, duplicate-key, sort and null violations; manifests are stable |
| `test_tse_rules.py` | Fee algebra, band rounding, wildcard overrides, lock detection, every fill-model property in P0.2 |
| `test_calendar.py` | Time-zone handling across the 2022 DST change, Jalali round trips, sessions from data, trading-days-ahead |
| `test_data_preprocessing.py` | Ex-date adjustment, session assignment, `symbol_days` aggregates, `adv20_value` excludes the current day, macro unit-break detection |
| `test_alignment.py` | As-of joins use `available_at`; Telegram latency; macro availability; `decayed_sum` equals brute force |
| `test_no_lookahead.py` | The leakage suite below |
| `test_labels_cv.py` | Purging, CPCV embargo, label nulls, shared fill model, uniqueness weights, lockbox guard |
| `test_models.py` | No fold sees unresolved labels, stacker uses previous folds only, determinism, parameter budget, causality of the sequence net |
| `test_risk.py` | Gold-relative covariance mapping, PSD, stress overlay, HAR uses resolved labels only |
| `test_allocator.py` | The hand-built problems in P2.2, caps, masks, failure fallback, SLSQP cross-check |
| `test_backtester.py` | Every invariant in §8.9, cash lag, carry logic, halts, baselines |
| `test_metrics.py` | Known-answer metrics, bootstrap coverage, DSR and PBO behaviour |

**Leakage suite (`test_no_lookahead.py`)**

1. **Truncation invariance** for every registered feature, for `symbol_days`, for `tg_features_daily` and for the risk forecasts: results at `t` computed from data truncated at `t` equal the full-run results at `t`.
2. **Label shuffle**: shuffle labels within each date, rerun a quick ridge; the out-of-sample IC must be within 2 standard errors of zero.
3. **Canaries**: a noise feature gets about zero importance; a deliberately leaky feature is caught by test 1.
4. **Extra shift**: shifting labels one additional session must not improve out-of-sample IC.
5. **Purge assertion** inside every training loop (`assert_no_overlap`).
6. **Schema guard**: `panel_daily` has none of the forbidden ex-post column patterns.
7. **Universe flag**: `in_universe` exists and the report states the eligible-universe results (survivorship).
8. **Gold-clock sensitivity** (slow): shifting gold by −1, 0 and +1 sessions does not flip the sign of the excess return.

Reference for test 1 (adapt to the table API in use):

```python
import polars as pl
from polars.testing import assert_frame_equal

def test_truncation_invariance(raw, build_features, probe_decisions):
    full = build_features(raw)
    for t in probe_decisions:
        cut = build_features(raw.truncate_by_available_at(t))     # drops every record with available_at > t
        a = full.filter(pl.col("decision_ts") == t).sort("symbol")
        b = cut.filter(pl.col("decision_ts") == t).sort("symbol")
        assert_frame_equal(a, b, check_exact=False, atol=1e-6)
```

## 11. Build order and gates

Record every gate decision (date, evidence, who signed off) in `docs/GATES.md`.

| Milestone | Content | Gate (all must hold) |
|---|---|---|
| **M0** foundations | P0.1–P0.6 | `DATA_NOTES.md` signed off and the audit has no unexplained anomalies. Every **VERIFY** item in §6 confirmed or consciously accepted. Fee, lock, fill and wealth-conservation tests green. The five baselines run end to end: `gold` gives wealth_gold exactly 1.0, and higher `cost_mult` never improves any baseline. If a baseline already beats gold convincingly after costs, record it as the bar to clear |
| **M1** signal exists | P1.1–P1.4 | Leakage suite green and the label shuffle collapses. Mean out-of-sample rank-IC (daily series, main horizon) is positive with a Newey–West t-statistic above 2 (lag = horizon). IC is positive in at least 60% of folds and stays positive without the 3 best folds. LightGBM beats ridge or is dropped. Calibration slope of the stacked score lies between 0.3 and 1.5. **If this fails, stop.** Revisit data quality, horizon (try 5 and 10) and features, and test structural sleeves (for example the gold-fund premium) before adding model complexity |
| **M2** beats gold after frictions | P2.1–P2.3 | The acceptance checklist in §8.10 is evaluated, criteria 1–5 pass or are marked *not proven* with the owner's decision. Gold-clock sensitivity does not flip the sign of the excess. Allocator review: gold is the default state, rotations are plausible in number, average one-way turnover stays below the cap, and no day goes all-in on a stock whose `p_lock_dn` exceeds `p_lock_max`. If the best baseline beats the system, ship the baseline |
| **M3** richer models | P3.1–P3.2 | For each addition (SeqNet, macro heads, embeddings), the paired bootstrap of the out-of-sample IR **difference** (with vs without, same folds) has a 90% interval above 0. Otherwise disable the component. Memory and runtime are recorded |
| **M4** optional RL | P4.1 | Same paired rule against the plain allocator on rolling windows, and no increase in maximum relative drawdown |
| **M5** paper trading | P5.1 | At least the owner-defined period (three months suggested) with realised fill ratio, slippage and costs within the owner's tolerance of the simulator, no pipeline failures, quiet drift monitors. The owner reviews before any real capital, and capital starts small |

## 12. Data audit checklist (`reports/data_audit.md`)

The audit lists every anomaly with counts, examples, severity and a decision (*fix*, *accept* or *ask the human*).

1. **Coverage.** Per symbol: first and last date, sessions present versus expected from the session table, missing-bar share per session, listing gaps.
2. **Calendar.** Saturday–Wednesday dates without bars; any trading on Thursday or Friday (a timestamp offset or Jalali error); open/close distribution per date (hour changes); TAL presence.
3. **Time zones.** Hour-of-day histogram of bars in Tehran time (activity must sit inside session hours); the same for Telegram; any naive timestamps.
4. **Prices.** OHLC consistency, zero or negative prices, bars outside `[lo, hi]` (wrong reference price or band), jumps larger than band + tick (ex-dates or errors), and whether prices are adjusted (check known ex-dates).
5. **Volume, value, trade count.** Zero-volume share, `trade_count = 0` with `volume > 0`, volume versus value consistency.
6. **Locks.** Share of pinned bars, per-symbol lock-day frequency, symbols that lock often (liquidity warning).
7. **Halts and closures.** Sessions with no bars while neighbouring symbols trade; reopening gaps.
8. **Indices.** Equal-weight index versus the average return of the 20 stocks (sanity); retroactive revisions if several vintages exist.
9. **Macro.** Gaps, duplicate dates, unit breaks (day-over-day ratio above 5 or below 0.2), correlation of gold and USD returns at lags −1, 0 and +1, implied global gold (`gold/USD`) sanity, and exactly which gold and USD series these are.
10. **Telegram.** Schema; timestamp zone; duplicate and forward rates; messages per day; null-sentiment share; sentiment distribution (saturation); provenance of the sentiment column; language mix; channel concentration; mentions per symbol.
11. **Universe.** Listing dates, liquidity ranks over time, whether the 20 symbols look like survivors (large and liquid at the end of the sample but not at the start), the `in_universe` definition, symbols with fewer than `universe.min_listing_age_days` of history.
12. **Corporate actions.** Detected ex-dates and factors, compared with any dividend calendar available.
13. **Size.** Rows and in-memory bytes per table and the planned peak RAM per stage.

## 13. Owner decisions and open items

Resolve these before M2; several change results materially.

1. **Gold vehicle**: fund, coin or 18k gram? Its fee schedule, trading hours, and whether NAV or an estimated NAV is available (premium/discount feature).
2. **USD**: can you actually hold it? Which rate is the series (free market, official)? Default: not tradable, signal only.
3. **Rial cash vehicle and yield** (`cash_deposit_rate_annual`). Null means CASH is excluded.
4. **Broker rules**: same-day reuse of sale proceeds, settlement lag, order-size limits, and whether fund sales settle differently from stock sales.
5. **Capital size**: sets how binding `adv_cap` and `participation_cap` are.
6. **Risk tolerance**: maximum relative drawdown versus gold, and the Kelly fraction.
7. **Universe rule**: how the 20 stocks were chosen (survivorship bias if chosen by today's size).
8. **Telegram**: provenance of the sentiment column, stability of the channel list, collection start dates.
9. **Extra data**: raw versus adjusted prices, real-versus-legal flows, published max/min allowed prices, intraday gold-fund data.
10. **Regulatory history**: band changes and trading-hour changes over the sample (fills `band_overrides.csv` and the session calendar).
11. **Hardware**: RAM and GPU model, which set the sequence-net and embedding budgets.
12. **Execution path** after paper trading: manual orders or a broker API (out of scope here).

## Glossary

- **Damaneh Nosan**: the daily price band (maximum allowed move from the reference price).
- **Reference price**: the base for the band, normally the previous day's official closing/reference price.
- **Queue (صف خرید / صف فروش)**: unfilled orders stacked at the upper or lower limit. A locked queue means the pinned side cannot trade.
- **TAL**: the closing-trade phase after continuous trading.
- **Tick**: the minimum price increment of a symbol.
- **ADV**: average daily value traded (here rial, 20 sessions).
- **IR**: information ratio, mean over standard deviation of the gold-relative return, annualised.
- **IC**: rank correlation between predictions and realised outcomes.
- **HAR-RV**: heterogeneous autoregressive model of realized variance (daily, weekly and monthly terms).
- **DSR / PBO / CPCV**: deflated Sharpe ratio, probability of backtest overfitting, combinatorial purged cross-validation.
- **PSI**: population stability index, used for drift monitoring.

*End of BLUEPRINT.md.*
