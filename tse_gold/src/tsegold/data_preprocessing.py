"""Ingest, clean, band/lock, sessions, bars, symbol_days, macro (BLUEPRINT §7, §8.1, P0.4).

Assumptions are logged in assumptions.yaml (A1-A9, plus Telegram notes). Nothing
is forward-filled. Extreme-gap rows are flagged and their label rows excluded,
never silently dropped (G6, G13).

Conventions:
- Raw `DateTime` is the bar START, naive Tehran local (A9). ts_utc is the bar END.
- Only traded bars (volume > 0) inside the continuous + TAL window define
  sessions, reference prices, limits and locks. Other traded prints are counted
  and reported, not silently removed.
- Reference price = previous TRADING session's last traded close (raw rial).
  If that session had no traded bars, the reference is null (no forward fill).
- Limits are reconstructed from reference price and band (A5); never published.
- value = volume * typical price (A4); value_is_approx = true on every bar.
- adj_factor = 1.0 everywhere (A1: no corporate-action calendar).
"""

from __future__ import annotations

import csv
import datetime as dt
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import polars as pl
import yaml

from tsegold import tse_rules
from tsegold.calendar import TRADING_WEEKDAYS, build_sessions, local_to_utc
from tsegold.config import Config
from tsegold.contracts import CONTRACTS, validate_table

BAR_MINUTES = 5
GAP_LO, GAP_HI = 0.6, 1.6  # A1: extreme opening gap, unclassifiable
DEFAULT_BAND_FALLBACK = 0.05  # A5: used when no band row matches
UNIT_BREAK_HI, UNIT_BREAK_LO = 5.0, 0.2
DECISION_TIME = dt.time(8, 30)  # decision.decision_time_local
UTC = pl.Datetime("us", "UTC")
TEHRAN = "Asia/Tehran"


# ---------------------------------------------------------------- loaders


def load_band_overrides(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8", newline="") as fh:
        for rec in csv.DictReader(fh):
            start = (rec.get("start_date") or "").strip()
            if not start or start.startswith("#"):
                continue
            end = (rec.get("end_date") or "").strip()
            rows.append(
                {
                    "start_date": dt.date.fromisoformat(start),
                    "end_date": dt.date.fromisoformat(end) if end else None,
                    "symbol": (rec.get("symbol") or "*").strip(),
                    "band_pct": float(rec["band_pct"]),
                }
            )
    if not rows:
        raise ValueError(f"{path} has no band rows")
    return rows


def load_universe(path: Path) -> dict[str, dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {row["symbol"]: row for row in data["stocks"]}


def load_raw_bars(paths: Sequence[Path]) -> pl.DataFrame:
    """Concatenate per-symbol 5-minute parquet files into snake_case columns."""
    raw = pl.concat([pl.read_parquet(p) for p in paths]).rename(
        {
            "Symbol": "symbol",
            "DateTime": "dt_local",
            "Open": "open",
            "High": "high",
            "Low": "low",
            "Close": "close",
            "Volume": "volume",
            "TradeCount": "trade_count",
        }
    )
    raw = raw.with_columns(
        pl.col("dt_local").cast(pl.Datetime("us")),
        pl.col("open", "high", "low", "close", "volume").cast(pl.Float64),
        pl.col("trade_count").cast(pl.Int64),
    )
    dups = raw.height - raw.select(["symbol", "dt_local"]).unique().height
    if dups:
        raise ValueError(f"raw bars have {dups} duplicate (symbol, DateTime) keys")
    return raw.sort(["symbol", "dt_local"])


def load_macro(
    market_daily_path: Path,
    gold_series_id: str,
    usd_series_id: str,
) -> pl.DataFrame:
    """Daily gold vehicle and USD (rial) from iran_market_daily.parquet (Q2).

    The numeraire G is `gold_series_id` (default coin_emami_irr_close); USD is
    `usd_series_id`. Dates are the Tehran-local calendar date. If a requested
    column is missing, stop and list the available columns (G13).
    """
    df = pl.read_parquet(market_daily_path)
    missing = [c for c in (gold_series_id, usd_series_id) if c not in df.columns]
    if missing:
        raise ValueError(
            f"{market_daily_path} is missing column(s) {missing}; "
            f"available columns: {df.columns}"
        )
    date_col = "timestamp_tehran" if "timestamp_tehran" in df.columns else "timestamp"
    return (
        df.select(
            pl.col(date_col).dt.date().alias("date"),
            pl.col(gold_series_id).cast(pl.Float64).alias("gold_irr"),
            pl.col(usd_series_id).cast(pl.Float64).alias("usd_irr"),
        )
        .unique(subset=["date"], keep="last")
        .sort("date")
    )


def macro_unit_ok(macro: pl.DataFrame) -> pl.DataFrame:
    """unit_ok = False when a day-over-day ratio breaks 5x or 0.2x (§8.1)."""
    out = macro.sort("date")
    broke = pl.lit(False)
    for col in ("gold_irr", "usd_irr"):
        ratio = pl.col(col) / pl.col(col).shift(1)
        broke = broke | ((ratio > UNIT_BREAK_HI) | (ratio < UNIT_BREAK_LO)).fill_null(False)
    return out.with_columns((~broke).alias("unit_ok"))


# ---------------------------------------------------------------- ticks and bands


def infer_ticks(raw: pl.DataFrame, universe: dict[str, dict[str, Any]]) -> dict[str, float]:
    """Tick per symbol: configured if present, otherwise inferred from traded closes."""
    ticks: dict[str, float] = {}
    for sym in sorted(raw["symbol"].unique().to_list()):
        configured = universe.get(sym, {}).get("tick")
        if configured:
            ticks[sym] = float(configured)
            continue
        prices = raw.filter((pl.col("symbol") == sym) & (pl.col("volume") > 0))["close"].unique()
        ticks[sym] = tse_rules.infer_tick(prices.to_numpy())
    return ticks


def band_used(
    sym: str, day: dt.date, overrides: list[dict[str, Any]], fallback: float
) -> tuple[float, bool]:
    """Band fraction in force, and whether any override row matched (A5)."""
    matched = any(
        r["start_date"] <= day
        and (r["end_date"] is None or day <= r["end_date"])
        and r["symbol"] in ("*", sym)
        for r in overrides
    )
    if not matched:
        return fallback, False
    return tse_rules.band_pct_for(day, sym, overrides, fallback), True


# ---------------------------------------------------------------- bars and sessions


def _window(cfg: Config) -> dict[str, dt.time | int]:
    fs = cfg.calendar.fallback_session
    tal = cfg.calendar.tal_window
    return {
        "preopen": dt.time.fromisoformat(fs["preopen"]),
        "open": dt.time.fromisoformat(fs["open"]),
        "tal_start": dt.time.fromisoformat(tal["start"]),
        "tal_end": dt.time.fromisoformat(tal["end"]),
    }


def prepare_bars(
    raw: pl.DataFrame, cfg: Config
) -> tuple[pl.DataFrame, pl.DataFrame, dict[str, int]]:
    """Traded bars inside [open, TAL end). Returns (bars, quarantine, counts).

    Traded prints outside the continuous+TAL window are not dropped silently:
    they are returned as a quarantine frame and written to
    quarantine_bars.parquet by the caller (owner decision, P0.4).
    """
    w = _window(cfg)
    counts: dict[str, int] = {"raw_rows": raw.height}
    counts["zero_volume_dropped"] = raw.filter(pl.col("volume") <= 0).height
    traded = raw.filter(pl.col("volume") > 0).with_columns(pl.col("dt_local").dt.time().alias("_t"))
    keep = (pl.col("_t") >= w["open"]) & (pl.col("_t") < w["tal_end"])
    off = traded.filter(~keep)
    counts["traded_off_window_dropped"] = off.height
    quarantine = off.select(
        pl.col("symbol"),
        pl.col("dt_local"),
        pl.col("dt_local").dt.date().alias("session_date"),
        pl.col("_t").cast(pl.Utf8).alias("bar_time_local"),
        pl.col("open"),
        pl.col("high"),
        pl.col("low"),
        pl.col("close"),
        pl.col("volume"),
        pl.col("trade_count"),
        pl.lit("traded_outside_session_window").alias("quarantine_reason"),
    ).sort(["symbol", "dt_local"])
    bars = traded.filter(keep).with_columns(
        pl.col("dt_local").dt.date().alias("session_date"),
        (pl.col("dt_local") + pl.duration(minutes=BAR_MINUTES))
        .dt.replace_time_zone(TEHRAN)
        .dt.convert_time_zone("UTC")
        .alias("ts_utc"),
        (pl.col("_t") >= w["tal_start"]).alias("is_tal"),
        (pl.col("volume") * (pl.col("high") + pl.col("low") + pl.col("close")) / 3.0).alias(
            "value"
        ),
        pl.lit(True).alias("value_is_approx"),
        ((pl.col("high") + pl.col("low") + pl.col("close")) / 3.0).alias("_tp"),
    )
    return bars, quarantine, counts


def _to_utc(date_expr: pl.Expr, time_expr: pl.Expr) -> pl.Expr:
    """Tehran-local date + time -> UTC datetime, via explicit string parse (no Duration casts)."""
    text = pl.concat_str([date_expr.cast(pl.Utf8), pl.lit(" "), time_expr.cast(pl.Utf8)])
    return (
        text.str.to_datetime("%Y-%m-%d %H:%M:%S", time_unit="us")
        .dt.replace_time_zone(TEHRAN)
        .dt.convert_time_zone("UTC")
    )


def build_sessions_table(
    bars: pl.DataFrame,
    n_symbols: int,
    cfg: Config,
    overrides: list[dict[str, Any]],
    fallback: float,
) -> pl.DataFrame:
    """Sessions contract (§7.2) from prepared traded bars. Gaps reported, never guessed."""
    w = _window(cfg)
    shim = bars.select(
        pl.col("dt_local").alias("DateTime"),
        pl.col("symbol").alias("Symbol"),
        pl.col("volume").alias("Volume"),
    )
    sess = build_sessions(
        shim, n_symbols=n_symbols, min_symbols_share=cfg.calendar.min_symbols_for_trading_day
    )
    tal_n = bars.filter(pl.col("is_tal")).group_by("session_date").agg(pl.len().alias("_tal_n"))
    sess = sess.join(tal_n, on="session_date", how="left").with_columns(
        pl.col("_tal_n").fill_null(0) > 0
    )
    n_expected = int(
        (
            dt.datetime.combine(dt.date.min, w["tal_end"])
            - dt.datetime.combine(dt.date.min, w["open"])
        ).total_seconds()
        // (BAR_MINUTES * 60)
    )
    d = pl.col("session_date")
    band_default = [
        band_used("*", day, overrides, fallback)[0] for day in sess["session_date"].to_list()
    ]
    sess = sess.with_columns(pl.Series("band_pct_default", band_default, dtype=pl.Float32))
    return sess.select(
        "session_date",
        "is_trading_day",
        _to_utc(d, pl.lit(w["preopen"].strftime("%H:%M:%S"))).alias("preopen_ts_utc"),
        _to_utc(d, pl.col("open_local")).alias("open_ts_utc"),
        (_to_utc(d, pl.col("close_local")) + pl.duration(minutes=BAR_MINUTES)).alias(
            "close_ts_utc"
        ),
        pl.when(pl.col("_tal_n"))
        .then(_to_utc(d, pl.lit(w["tal_start"].strftime("%H:%M:%S"))))
        .otherwise(None)
        .alias("tal_start_ts_utc"),
        pl.when(pl.col("_tal_n"))
        .then(_to_utc(d, pl.lit(w["tal_end"].strftime("%H:%M:%S"))))
        .otherwise(None)
        .alias("tal_end_ts_utc"),
        pl.when(pl.col("is_trading_day"))
        .then(pl.lit(n_expected))
        .otherwise(0)
        .cast(pl.Int16)
        .alias("n_bars_expected"),
        "band_pct_default",
        "source",
        "status",
    ).sort("session_date")


# ---------------------------------------------------------------- symbol days


def build_symbol_days(
    bars: pl.DataFrame,
    sessions: pl.DataFrame,
    ticks: dict[str, float],
    overrides: list[dict[str, Any]],
    cfg: Config,
    fallback: float,
    inferred_tick_symbols: frozenset[str] = frozenset(),
) -> tuple[pl.DataFrame, pl.DataFrame, dict[str, int]]:
    """Dense symbol x trading-session grid with limits, A1 flags, locks and exec window.

    Returns (bars_with_limits, symbol_days, counts). Symbols are Utf8 here and are
    cast to Categorical only at the output contract step.
    """
    w = _window(cfg)
    counts: dict[str, int] = {}
    tdays = sessions.filter(pl.col("is_trading_day")).select("session_date").sort("session_date")
    tday_set = set(tdays["session_date"].to_list())
    off_day = bars.filter(~pl.col("session_date").is_in(list(tday_set)))
    counts["bars_on_non_trading_days_dropped"] = off_day.height
    bars = bars.filter(pl.col("session_date").is_in(list(tday_set)))

    # 1. Daily aggregates over all in-window traded bars.
    daily = bars.group_by(["symbol", "session_date"]).agg(
        pl.len().cast(pl.Int16).alias("n_bars"),
        pl.col("volume").sum().alias("volume"),
        pl.col("value").sum().alias("value"),
        pl.col("trade_count").sum().cast(pl.Float64).alias("trade_count"),
        pl.col("open").sort_by("dt_local").first().alias("open_raw"),
        pl.col("high").max().alias("high_raw"),
        pl.col("low").min().alias("low_raw"),
        pl.col("close").sort_by("dt_local").last().alias("close_last_raw"),
        pl.when(pl.col("value").sum() > 0)
        .then((pl.col("_tp") * pl.col("value")).sum() / pl.col("value").sum())
        .otherwise(None)
        .alias("vwap_day"),
        pl.col("ts_utc").min().alias("first_trade_ts_utc"),
    )

    # 2. Dense grid over trading sessions for every universe symbol seen in the data.
    symbols = sorted(bars["symbol"].unique().to_list())
    grid = (
        pl.DataFrame({"symbol": symbols}, schema={"symbol": pl.Utf8})
        .join(tdays, how="cross")
        .join(daily, on=["symbol", "session_date"], how="left")
        .join(
            daily.group_by("symbol").agg(pl.col("session_date").min().alias("_first")),
            on="symbol",
            how="left",
        )
        .with_columns(
            pl.col("n_bars").fill_null(0).cast(pl.Int16),
            pl.col("volume").fill_null(0.0),
            pl.col("value").fill_null(0.0),
            pl.col("trade_count").fill_null(0.0),
            (pl.col("session_date") >= pl.col("_first")).fill_null(False).alias("listed"),
        )
        .sort(["symbol", "session_date"])
    )
    counts["grid_rows"] = grid.height

    # 3. Reference price: previous grid row (= previous trading session), only if it traded.
    grid = grid.with_columns(
        pl.col("close_last_raw").shift(1).over("symbol").alias("_prev_close"),
        pl.col("n_bars").shift(1).over("symbol").alias("_prev_n"),
    ).with_columns(
        pl.when((pl.col("_prev_n") > 0) & pl.col("_prev_close").is_not_null())
        .then(pl.col("_prev_close"))
        .otherwise(None)
        .alias("ref_price")
    )
    counts["ref_price_unknown_rows"] = grid.filter(
        pl.col("ref_price").is_null() & pl.col("listed")
    ).height

    # 4a. Strict A1 gap (ref = adjacent previous session's close; null across
    #     halts/closures because the previous grid row did not trade).
    gap_ratio = pl.col("open_raw") / pl.col("ref_price")
    grid = grid.with_columns(
        gap_ratio.alias("gap_ratio"),
        ((gap_ratio < GAP_LO) | (gap_ratio > GAP_HI)).fill_null(False).alias("is_extreme_gap"),
    )
    # 4b. Corporate-action suspect: reference = last traded close carried forward
    #     across halts/closures. This catches reopening gaps after a suspension
    #     that the strict rule (4a) nulls out. No corporate-action calendar
    #     exists, so these gaps stay unclassified: adj_factor = 1 (never adjusted)
    #     and the rows are excluded from labels. P1.3 honours corporate_action_
    #     suspect; P1.2 excludes them from RV/return features (owner Q1).
    grid = (
        grid.with_columns(pl.col("close_last_raw").forward_fill().over("symbol").alias("_ff_close"))
        .with_columns(pl.col("_ff_close").shift(1).over("symbol").alias("ref_ffill_prev"))
        .with_columns((pl.col("open_raw") / pl.col("ref_ffill_prev")).alias("gap_ratio_ffill"))
        .with_columns(
            (
                (pl.col("gap_ratio_ffill") < GAP_LO) | (pl.col("gap_ratio_ffill") > GAP_HI)
            )
            .fill_null(False)
            .alias("corporate_action_suspect")
        )
    )
    # 4c. Label exclusion: the flagged session and the next session, per symbol,
    #     for either flag. No forward fill of prices into features (G1).
    grid = grid.with_columns(
        (
            pl.col("is_extreme_gap")
            | pl.col("corporate_action_suspect")
            | pl.col("is_extreme_gap").shift(1).over("symbol").fill_null(False)
            | pl.col("corporate_action_suspect").shift(1).over("symbol").fill_null(False)
        ).alias("label_excluded")
    )
    counts["extreme_gap_sessions"] = grid.filter(pl.col("is_extreme_gap")).height
    counts["corporate_action_suspect_sessions"] = grid.filter(
        pl.col("corporate_action_suspect")
    ).height
    counts["label_excluded_rows"] = grid.filter(pl.col("label_excluded")).height

    # 5. Band and reconstructed limits (A5), row-aligned with grid.
    bands: list[float] = []
    matched: list[bool] = []
    lo_list: list[float | None] = []
    hi_list: list[float | None] = []
    tick_list: list[float] = []
    for row in grid.select("symbol", "session_date", "ref_price").iter_rows(named=True):
        sym, day, ref = row["symbol"], row["session_date"], row["ref_price"]
        band, m = band_used(sym, day, overrides, fallback)
        tick = ticks[sym]
        bands.append(band)
        matched.append(m)
        tick_list.append(tick)
        if ref is None:
            lo_list.append(None)
            hi_list.append(None)
        else:
            lo, hi = tse_rules.band_limits(float(ref), band, tick)
            lo_list.append(lo)
            hi_list.append(hi)
    grid = grid.with_columns(
        pl.Series("band_pct_used", bands, dtype=pl.Float64),
        pl.Series("band_matched", matched, dtype=pl.Boolean),
        pl.Series("tick", tick_list, dtype=pl.Float64),
        pl.Series("limit_price_min", lo_list, dtype=pl.Float64),
        pl.Series("limit_price_max", hi_list, dtype=pl.Float64),
    ).with_columns(
        pl.col("limit_price_min").is_not_null().alias("limit_is_reconstructed"),
    )
    counts["band_default_used_rows"] = grid.filter(~pl.col("band_matched")).height

    # 6. Bar-level limits and locks (§8.9 lock_flags, vectorised, Float64 comparisons).
    limits = grid.select(
        "symbol",
        "session_date",
        "ref_price",
        "limit_price_min",
        "limit_price_max",
        "tick",
        "limit_is_reconstructed",
    )
    lock_tol = cfg.tse.lock_tolerance_ticks
    bars = bars.join(limits, on=["symbol", "session_date"], how="left").with_columns(
        (
            pl.col("limit_is_reconstructed")
            & (pl.col("low") >= pl.col("limit_price_max") - lock_tol * pl.col("tick"))
        )
        .fill_null(False)
        .alias("locked_up"),
        (
            pl.col("limit_is_reconstructed")
            & (pl.col("high") <= pl.col("limit_price_min") + lock_tol * pl.col("tick"))
        )
        .fill_null(False)
        .alias("locked_down"),
    )

    # 7. Continuous-session lock shares and execution window aggregates.
    exec_end = (
        dt.datetime.combine(dt.date.min, w["open"])
        + dt.timedelta(minutes=cfg.decision.exec_window_minutes)
    ).time()
    cont = (
        bars.filter(~pl.col("is_tal"))
        .group_by(["symbol", "session_date"])
        .agg(
            pl.len().alias("_n_cont"),
            pl.col("locked_up").sum().alias("_n_up"),
            pl.col("locked_down").sum().alias("_n_dn"),
        )
    )
    win = (
        bars.filter((pl.col("dt_local").dt.time() < exec_end) & (~pl.col("is_tal")))
        .group_by(["symbol", "session_date"])
        .agg(
            pl.len().alias("_n_win"),
            pl.col("locked_up").sum().alias("_w_up"),
            pl.col("locked_down").sum().alias("_w_dn"),
            pl.col("value").sum().alias("exec_value"),
            pl.when(pl.col("value").sum() > 0)
            .then((pl.col("_tp") * pl.col("value")).sum() / pl.col("value").sum())
            .otherwise(None)
            .alias("exec_px"),
        )
    )
    grid = grid.join(cont, on=["symbol", "session_date"], how="left").join(
        win, on=["symbol", "session_date"], how="left"
    )
    grid = grid.with_columns(
        pl.col("_n_cont").fill_null(0),
        pl.col("_n_up").fill_null(0),
        pl.col("_n_dn").fill_null(0),
        pl.col("_n_win").fill_null(0),
        pl.col("_w_up").fill_null(0),
        pl.col("_w_dn").fill_null(0),
        pl.col("exec_value").fill_null(0.0),
    ).with_columns(
        pl.when(pl.col("_n_cont") > 0)
        .then(pl.col("_n_up") / pl.col("_n_cont"))
        .otherwise(0.0)
        .alias("lock_frac_up"),
        pl.when(pl.col("_n_cont") > 0)
        .then(pl.col("_n_dn") / pl.col("_n_cont"))
        .otherwise(0.0)
        .alias("lock_frac_down"),
        (
            pl.col("limit_is_reconstructed")
            & (pl.col("_n_win") > 0)
            & (pl.col("_w_up") == pl.col("_n_win"))
        ).alias("locked_up_window"),
        (
            pl.col("limit_is_reconstructed")
            & (pl.col("_n_win") > 0)
            & (pl.col("_w_dn") == pl.col("_n_win"))
        ).alias("locked_down_window"),
        pl.col("exec_px"),
    )

    # 8. Liquidity, universe and availability. ADV excludes the day itself (§7.3).
    adv_input = pl.when(pl.col("listed")).then(pl.col("value")).otherwise(None)
    grid = grid.with_columns(
        adv_input.shift(1)
        .rolling_mean(window_size=20, min_samples=20)
        .over("symbol")
        .alias("adv20_value"),
        pl.col("listed").cast(pl.Int32).cum_sum().over("symbol").alias("_listed_n"),
    ).with_columns(
        (
            pl.col("listed")
            & (pl.col("_listed_n") >= cfg.universe.min_listing_age_days)
            & (pl.col("_listed_n") >= 1)
        ).alias("in_universe"),
        (pl.col("listed") & (pl.col("n_bars") == 0)).alias("halted"),
        (pl.col("n_bars") > 0).alias("tradable"),
    )
    grid = grid.join(
        sessions.select(
            "session_date",
            pl.coalesce("tal_end_ts_utc", "close_ts_utc").alias("available_at_utc"),
        ),
        on="session_date",
        how="left",
    )
    if grid.filter(pl.col("available_at_utc").is_null()).height:
        raise ValueError("symbol_days grid has trading sessions without available_at")

    symbol_days = (
        grid.with_columns(
            pl.col("close_last_raw").alias("close_ref"),
            pl.col("trade_count").cast(pl.Float32),
            pl.col("ref_price").is_null().alias("limit_missing_no_ref_price"),
            pl.lit(True).alias("listing_date_is_proxied"),
            pl.col("symbol").is_in(list(inferred_tick_symbols)).alias("tick_is_inferred"),
        )
        .select(
            "symbol",
            "session_date",
            "available_at_utc",
            "tradable",
            "halted",
            "n_bars",
            "volume",
            "value",
            "trade_count",
            "open_raw",
            "high_raw",
            "low_raw",
            "close_last_raw",
            "close_ref",
            "vwap_day",
            "exec_px",
            "exec_value",
            "lock_frac_up",
            "lock_frac_down",
            "locked_up_window",
            "locked_down_window",
            "first_trade_ts_utc",
            "adv20_value",
            "in_universe",
            "ref_price",
            "gap_ratio",
            "is_extreme_gap",
            "gap_ratio_ffill",
            "corporate_action_suspect",
            "label_excluded",
            "limit_price_min",
            "limit_price_max",
            "limit_is_reconstructed",
            "limit_missing_no_ref_price",
            "listing_date_is_proxied",
            "tick_is_inferred",
            "band_pct_used",
            "band_matched",
            "tick",
        )
        .sort(["symbol", "session_date"])
    )

    bars_out = bars.select(
        "symbol",
        "session_date",
        "ts_utc",
        "open",
        "high",
        "low",
        "close",
        "volume",
        "value",
        "value_is_approx",
        "trade_count",
        pl.col("ref_price"),
        pl.col("limit_price_min").alias("lo"),
        pl.col("limit_price_max").alias("hi"),
        "limit_is_reconstructed",
        "locked_up",
        "locked_down",
        "is_tal",
        pl.lit(1.0).alias("adj_factor"),
    ).sort(["symbol", "ts_utc"])
    return bars_out, symbol_days, counts


# ---------------------------------------------------------------- macro


def _next_decision_utc(day: dt.date) -> dt.datetime:
    """08:30 Tehran on the next Saturday-Wednesday after `day` (holidays not modelled)."""
    d = day + dt.timedelta(days=1)
    while d.weekday() not in TRADING_WEEKDAYS:
        d += dt.timedelta(days=1)
    return local_to_utc(dt.datetime.combine(d, DECISION_TIME))


def build_macro(macro_raw: pl.DataFrame) -> tuple[pl.DataFrame, dict[str, int]]:
    """macro_daily (§7.4). Keep dates where both gold and USD exist; count the rest."""
    counts = {
        "macro_rows_raw": macro_raw.height,
        "gold_missing_dropped": macro_raw.filter(pl.col("gold_irr").is_null()).height,
        "usd_missing_dropped": macro_raw.filter(pl.col("usd_irr").is_null()).height,
    }
    both = macro_raw.filter(pl.col("gold_irr").is_not_null() & pl.col("usd_irr").is_not_null())
    both = macro_unit_ok(both)
    avail = [_next_decision_utc(d) for d in both["date"].to_list()]
    out = both.with_columns(
        pl.lit(None, dtype=pl.Float64).alias("gold_fund_price"),
        pl.lit(None, dtype=pl.Float64).alias("gold_fund_nav"),
        pl.lit("daily_value").alias("observation"),
        pl.Series("available_at_utc", avail, dtype=UTC),
    )
    counts["gold_flat_runs_ge_6"] = _flat_runs(out["gold_irr"].to_list(), 6)
    return out.select(
        "date",
        "gold_irr",
        "usd_irr",
        "gold_fund_price",
        "gold_fund_nav",
        "observation",
        "available_at_utc",
        "unit_ok",
    ).sort("date"), counts


def _flat_runs(values: list[float | None], min_len: int) -> int:
    runs, run = 0, 1
    for prev, cur in zip(values, values[1:], strict=False):
        run = run + 1 if cur is not None and cur == prev else 1
        if run == min_len:
            runs += 1
    return runs


# ---------------------------------------------------------------- output contracts


def run_data_stage(
    *,
    bar_paths: Sequence[Path],
    market_daily_path: Path,
    gold_series_id: str,
    usd_series_id: str,
    universe_path: Path,
    band_path: Path,
    out_dir: Path,
    cfg: Config,
    config_hash: str,
    repo: Path,
    telegram_dir: Path | None = None,
) -> dict[str, Any]:
    """raw -> interim tables with contracts and manifests (P0.4, G10)."""
    from tsegold.manifest import write_manifest

    out_dir.mkdir(parents=True, exist_ok=True)
    universe = load_universe(universe_path)
    overrides = load_band_overrides(band_path)
    fallback = DEFAULT_BAND_FALLBACK
    raw = load_raw_bars(list(bar_paths))
    ticks = infer_ticks(raw, universe)
    inferred = frozenset(s for s in ticks if not universe.get(s, {}).get("tick"))
    bars, quarantine, counts = prepare_bars(raw, cfg)
    sess = build_sessions_table(bars, raw["symbol"].n_unique(), cfg, overrides, fallback)
    sess = sess.with_columns(
        pl.when(pl.col("status") == "missing_or_closed")
        .then(pl.lit("unclassified"))
        .otherwise(None)
        .alias("closure_reason")
    )
    bars_out, sd, c2 = build_symbol_days(
        bars, sess, ticks, overrides, cfg, fallback, inferred_tick_symbols=inferred
    )
    macro, c3 = build_macro(
        load_macro(market_daily_path, gold_series_id, usd_series_id)
    )

    # Quarantine traded-but-off-window prints (owner decision, not dropped silently).
    quarantine_path = out_dir / "quarantine_bars.parquet"
    quarantine.write_parquet(quarantine_path)
    write_manifest(
        quarantine_path,
        input_paths=list(bar_paths),
        config_hash=config_hash,
        df=quarantine,
        key=["symbol", "dt_local"],
        repo=repo,
    )

    tables = {
        "bars_5m": (to_contract(bars_out, "bars_5m"), list(bar_paths)),
        "sessions": (to_contract(sess, "sessions"), list(bar_paths)),
        "symbol_days": (to_contract(sd, "symbol_days"), list(bar_paths)),
        "macro_daily": (to_contract(macro, "macro_daily"), [market_daily_path]),
    }
    summary: dict[str, Any] = {
        "counts": {**counts, **c2, **c3},
        "ticks": ticks,
        "quarantine_bars": quarantine.height,
        "gold_series_id": gold_series_id,
        "usd_series_id": usd_series_id,
    }
    for name, (df, inputs) in tables.items():
        path = out_dir / f"{name}.parquet"
        df.write_parquet(path)
        write_manifest(
            path,
            input_paths=inputs,
            config_hash=config_hash,
            df=df,
            key=CONTRACTS[name]["key"],
            repo=repo,
        )
        summary[name] = df.height
    return summary


def to_contract(df: pl.DataFrame, table: str) -> pl.DataFrame:
    """Sort by key first (Utf8 symbols), then cast to the contract dtypes and validate (G6)."""
    spec = CONTRACTS[table]
    key = spec["key"]
    df = df.sort(key)
    casts = [pl.col(c).cast(t) for c, t in spec["columns"].items() if c in df.columns]
    out = df.with_columns(casts)
    validate_table(out, spec, name=table)
    return out
