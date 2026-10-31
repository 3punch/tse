"""Execution simulator and baselines (P0.5) — BLUEPRINT.md §2, §5, §6,
§7.8–7.14, §8.1, §8.9.

``run_backtest`` replays target weights through the daily loop with the TSE
frictions: ``tse_rules.fill_order`` (participation cap, range slippage,
pinned-limit blocks), settlement lag, carried sells, halts, and the gold leg
priced by ``tse.gold_exec_mode``.

Units
-----
Wealth is rial.  Stock positions are held in **adjusted shares**
(shares x ``adj_factor`` at the trade date) and marked with the adjusted
closing reference, so dividends and splits are credited as total return
(§8.9 step 5; immediate reinvestment at the ex-date is slightly optimistic
because dividends are paid later — recorded in the report).  GOLD and USD
positions are held in vehicle units and marked at the daily ``macro_daily``
value.

Every rial of P&L is explainable from the ledger (G11): the equity table
carries ``cost_cum`` and the ledger carries one row per slice with its fee
and slippage.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from tsegold import tse_rules
from tsegold.calendar import _tehran_tz, decision_ts

GOLD = "GOLD"
CASH = "CASH"
USD = "USD"

# Blueprint §8.9 names, plus the aliases used in configs/default.yaml.
BASELINE_ALIASES = {
    "equal_weight": "equal_weight_stocks",
    "monthly_rebalance": "equal_weight_stocks",
    "momentum": "momentum_top3",
    "mean_reversion": "mean_reversion_bottom3",
}
BASELINES = [
    "gold",
    "equal_weight_stocks",
    "fifty_fifty",
    "trend_index_gold",
    "momentum_top3",
    "mean_reversion_bottom3",
]


# ---------------------------------------------------------------------------
# Price helpers
# ---------------------------------------------------------------------------


def _trading_sessions(sessions: pd.DataFrame) -> pd.DataFrame:
    s = sessions[sessions["is_trading_day"].astype(bool)].copy()
    s["session_date"] = pd.to_datetime(s["session_date"]).dt.date
    return s.sort_values("session_date").reset_index(drop=True)


def _adj_factors(bars: pd.DataFrame) -> pd.Series:
    if "adj_factor" not in bars.columns:
        raise ValueError("bars_5m lacks adj_factor — run `tsegold data` first")
    return (bars.groupby(["symbol", "session_date"], sort=True)["adj_factor"]
            .first().rename("adj_factor"))


def _price_frame(bars: pd.DataFrame, symbol_days: pd.DataFrame,
                 macro: pd.DataFrame | None) -> pd.DataFrame:
    """Wide adjusted-close matrix (index=session_date, columns=symbols) with
    GOLD and USD columns.  Gold is quoted on trading days; a gap is carried
    forward for marking only."""
    adj = _adj_factors(bars)
    sd = symbol_days.set_index(["symbol", "session_date"])[["close_ref"]]
    px = sd.join(adj, how="left")
    px["adj_close"] = px["close_ref"].astype("float64") * px["adj_factor"].fillna(1.0)
    wide = px["adj_close"].unstack("symbol").sort_index()
    if macro is not None and len(macro):
        m = macro.copy()
        m["date"] = pd.to_datetime(m["date"]).dt.date
        m = m.set_index("date")
        wide[GOLD] = m["gold_irr"].reindex(wide.index).astype("float64").ffill()
        wide[USD] = m["usd_irr"].reindex(wide.index).astype("float64").ffill()
    return wide


def _exec_bars(bars: pd.DataFrame, sessions: pd.DataFrame, cfg) -> dict:
    """Bars of the execution window per (symbol, session_date), ascending."""
    s = _trading_sessions(sessions)
    win = pd.Timedelta(minutes=cfg.decision.exec_window_minutes)
    b = bars[~bars["is_tal"].fillna(False).astype(bool)].copy()
    b["ts_utc"] = pd.to_datetime(b["ts_utc"], utc=True)
    b["session_date"] = pd.to_datetime(b["session_date"]).dt.date
    opens = s.set_index("session_date")["open_ts_utc"]
    b = b[b["session_date"].isin(set(opens.index))]
    start = b["session_date"].map(opens)
    b = b[(b["ts_utc"] > start) & (b["ts_utc"] <= start + win)]
    b = b.sort_values(["symbol", "session_date", "ts_utc"], kind="mergesort")
    out: dict[tuple[str, object], list[dict]] = {}
    for (sym, d), g in b.groupby(["symbol", "session_date"], sort=False):
        out[(sym, d)] = [
            {"high": float(r.high), "low": float(r.low), "close": float(r.close),
             "value": float(r.value), "ts_utc": r.ts_utc,
             "lo": float(r.lo), "hi": float(r.hi)}
            for r in g.itertuples(index=False)
        ]
    return out


@dataclass
class _Book:
    cash: float
    pos: dict[str, float] = field(default_factory=dict)
    pending: list[tuple[int, float]] = field(default_factory=list)

    def units(self, asset: str) -> float:
        return self.pos.get(asset, 0.0)

    def add(self, asset: str, qty: float) -> None:
        self.pos[asset] = self.pos.get(asset, 0.0) + qty
        if abs(self.pos[asset]) < 1e-9:
            self.pos.pop(asset, None)

    def pending_total(self) -> float:
        return float(sum(a for _, a in self.pending))

    def release(self, day_index: int) -> float:
        released = [a for i, a in self.pending if i <= day_index]
        self.pending = [(i, a) for i, a in self.pending if i > day_index]
        self.cash += float(sum(released))
        return float(sum(released))


def _leg_price(mode: str, p_prev: float | None, p_today: float,
               half_spread: float, side: str) -> float:
    """§8.9 step 4: one price per day for the gold and USD legs."""
    if p_prev is None or not np.isfinite(p_prev):
        p_prev = p_today
    if mode == "pessimistic":
        if side == "BUY":
            return max(p_prev, p_today) * (1.0 + half_spread)
        return min(p_prev, p_today) * (1.0 - half_spread)
    if mode == "mid":
        return 0.5 * (p_prev + p_today)
    if mode == "prev_close":
        return p_prev
    raise ValueError(f"unknown gold_exec_mode: {mode!r}")


def decision_ts_to_date(ts) -> object:
    """Tehran local date of a decision timestamp."""
    return pd.Timestamp(ts).tz_convert(_tehran_tz()).date()


def _band(bars_d: list[dict], cfg) -> tuple[float, float]:
    """Session limits for the fill model, widened by pessimism.band_shift."""
    lo = min(b["lo"] for b in bars_d)
    hi = max(b["hi"] for b in bars_d)
    shift = float(cfg.backtest.pessimism.band_shift)
    if shift:
        mid = 0.5 * (lo + hi)
        lo -= mid * shift
        hi += mid * shift
    return lo, hi


def _row(ledger, run_id, order_id, d, asset, side, bar_ts, price, value, fee,
         slip, status, stuck):
    ledger.append({
        "run_id": run_id, "order_id": order_id, "slice_id": 0,
        "session_date": d, "asset": asset, "side": side,
        "bar_ts_utc": bar_ts, "qty": (value / price if price else 0.0),
        "price": price, "value": value, "fee": fee, "slippage_cost": slip,
        "fill_status": status, "stuck": stuck,
    })


# ---------------------------------------------------------------------------
# The simulator
# ---------------------------------------------------------------------------


def run_backtest(weights: pd.DataFrame, bars: pd.DataFrame, symbol_days: pd.DataFrame,
                 macro_daily: pd.DataFrame | None, sessions: pd.DataFrame,
                 cfg, run_id: str = "default") -> tuple[pd.DataFrame, pd.DataFrame]:
    """Replay target weights through the §8.9 daily loop.

    A date with no weights row means "hold" (no orders), which is how monthly
    baselines express themselves.  Weights on a traded date must sum to 1.
    """
    sess = _trading_sessions(sessions)
    dates = list(sess["session_date"])
    day_index = {d: i for i, d in enumerate(dates)}

    px = _price_frame(bars, symbol_days, macro_daily).reindex(dates)
    stocks = [c for c in px.columns if c not in (GOLD, USD)]
    adj_map = _adj_factors(bars)

    exec_bars = _exec_bars(bars, sessions, cfg)
    sd = symbol_days.copy()
    sd["session_date"] = pd.to_datetime(sd["session_date"]).dt.date
    meta = sd.set_index(["symbol", "session_date"])

    w = weights.copy()
    w["decision_ts"] = pd.to_datetime(w["decision_ts"], utc=True)
    w["session_date"] = [decision_ts_to_date(t) for t in w["decision_ts"]]
    w = w[w["session_date"].isin(day_index)]
    by_day = {d: g for d, g in w.groupby("session_date")}

    book = _Book(cash=float(cfg.backtest.initial_wealth_rial))
    last_price: dict[str, float] = {}
    last_gold: float | None = None
    last_usd: float | None = None
    carried_sells: dict[str, float] = {}

    ledger: list[dict] = []
    equity: list[dict] = []
    cost_cum = 0.0
    order_seq = 0

    fee_class_gold = cfg.assets.gold_fee_class
    hs_gold = float(getattr(getattr(cfg.tse.fees, fee_class_gold), "half_spread", 0.0))
    hs_usd = float(cfg.tse.fees.usd.half_spread)
    usd_tradable = bool(cfg.assets.usd_tradable)
    cost_mult = float(cfg.backtest.pessimism.cost_mult)
    lag = 0 if cfg.tse.proceeds_reusable_same_day else int(cfg.tse.cash_lag_days)

    for d in dates:
        i = day_index[d]
        book.release(i)
        g_today = float(px.at[d, GOLD]) if GOLD in px.columns and pd.notna(px.at[d, GOLD]) else np.nan
        u_today = float(px.at[d, USD]) if USD in px.columns and pd.notna(px.at[d, USD]) else np.nan

        # decision-time wealth uses the previous session's marks (G1)
        def last_mark(a: str, _g=last_gold, _u=last_usd) -> float | None:
            if a == GOLD:
                return _g
            if a == USD:
                return _u
            return last_price.get(a)

        wealth_prev = book.cash + book.pending_total()
        for a, q in book.pos.items():
            p = last_mark(a)
            if p is not None and np.isfinite(p):
                wealth_prev += q * p
        if wealth_prev <= 0:
            wealth_prev = book.cash + book.pending_total()

        turnover_oneway = 0.0
        forced_sells = {a: v for a, v in carried_sells.items() if v > 1e-6}
        carried_sells = {}
        has_weights = d in by_day and wealth_prev > 0

        if (has_weights or forced_sells) and wealth_prev > 0:
            if has_weights:
                tgt = by_day[d].groupby("asset")["w_target"].sum()
                tgt = tgt[tgt.abs() > 1e-12]
                total = float(tgt.sum())
                if abs(total - 1.0) > 1e-6:
                    raise ValueError(f"weights on {d} sum to {total:.8f}, not 1.0 (G6)")

                def mark(a: str, _d=d) -> float:
                    p = last_mark(a)
                    if p is not None and np.isfinite(p):
                        return p
                    v = px.at[_d, a] if a in px.columns else np.nan
                    return float(v) if pd.notna(v) else np.nan

                targets = {a: float(tgt.get(a, 0.0)) * wealth_prev for a in tgt.index}
                for a in list(book.pos):
                    targets.setdefault(a, 0.0)
                current = {a: book.units(a) * mark(a) for a in targets}
                deltas = {a: targets[a] - current.get(a, 0.0) for a in targets}
            else:
                deltas = {}
            # a carried sell overrides a higher target (§8.9 step 2)
            for a, v in forced_sells.items():
                deltas[a] = -v

            sells = {a: -v for a, v in deltas.items() if v < -1e-6 and a != CASH}
            buys = {a: v for a, v in deltas.items() if v > 1e-6 and a != CASH}

            # ---- sells first ---------------------------------------------
            for a in sorted(sells, key=lambda x: -sells[x]):
                value = sells[a]
                order_seq += 1
                oid = f"{run_id}-{order_seq:06d}"
                if a in stocks:
                    meta_row = meta.loc[(a, d)] if (a, d) in meta.index else None
                    bars_d = exec_bars.get((a, d), [])
                    if meta_row is not None and bool(meta_row["halted"]):
                        _row(ledger, run_id, oid, d, a, "SELL", None, 0.0, value,
                             0.0, 0.0, "halted", True)
                        carried_sells[a] = value
                        continue
                    if not bars_d:
                        _row(ledger, run_id, oid, d, a, "SELL", None, 0.0, value,
                             0.0, 0.0, "blocked_lock", True)
                        carried_sells[a] = value
                        continue
                    lo, hi = _band(bars_d, cfg)
                    slices, unfilled = tse_rules.fill_order("SELL", value, bars_d,
                                                            lo, hi, cfg)
                    filled = 0.0
                    af = float(adj_map.get((a, d), 1.0))
                    for sl in slices:
                        raw_px = sl["price"]
                        q = sl["value"] / raw_px * af
                        book.add(a, -q)
                        proceeds = sl["value"] - sl["fee"]
                        if lag == 0:
                            book.cash += proceeds
                        else:
                            book.pending.append((i + lag, proceeds))
                        filled += sl["value"]
                        cost_cum += sl["fee"] + sl["slippage_cost"]
                        _row(ledger, run_id, oid, d, a, "SELL",
                             bars_d[sl["bar_index"]]["ts_utc"], raw_px, sl["value"],
                             sl["fee"], sl["slippage_cost"], "filled", False)
                    turnover_oneway += filled
                    if unfilled > 1e-6:
                        carried_sells[a] = unfilled
                        if filled == 0.0:
                            _row(ledger, run_id, oid, d, a, "SELL", None, 0.0,
                                 unfilled, 0.0, 0.0, "blocked_lock", True)
                else:
                    if a == USD and not usd_tradable:
                        continue
                    p_ref = g_today if a == GOLD else u_today
                    p_prev = last_gold if a == GOLD else last_usd
                    if not np.isfinite(p_ref):
                        continue
                    hs = hs_gold if a == GOLD else hs_usd
                    price = _leg_price(cfg.tse.gold_exec_mode, p_prev, p_ref, hs, "SELL")
                    fee_class = fee_class_gold if a == GOLD else "usd"
                    fee_amt = tse_rules.fee("SELL", fee_class, value, cfg) * cost_mult
                    book.add(a, -value / price)
                    proceeds = value - fee_amt
                    if lag == 0:
                        book.cash += proceeds
                    else:
                        book.pending.append((i + lag, proceeds))
                    cost_cum += fee_amt
                    turnover_oneway += value
                    _row(ledger, run_id, oid, d, a, "SELL", None, price, value,
                         fee_amt, 0.0, "filled", False)

            # ---- buys, limited by settled cash ---------------------------
            budget = max(0.0, book.cash)
            want = sum(buys.values())
            scale = min(1.0, budget / want) if want > 0 else 0.0
            for a in sorted(buys, key=lambda x: -buys[x]):
                value = buys[a] * scale
                if value <= 1e-6:
                    continue
                order_seq += 1
                oid = f"{run_id}-{order_seq:06d}"
                if a in stocks:
                    meta_row = meta.loc[(a, d)] if (a, d) in meta.index else None
                    if meta_row is not None and bool(meta_row["halted"]):
                        _row(ledger, run_id, oid, d, a, "BUY", None, 0.0, value,
                             0.0, 0.0, "halted", False)
                        continue
                    bars_d = exec_bars.get((a, d), [])
                    if not bars_d:
                        _row(ledger, run_id, oid, d, a, "BUY", None, 0.0, value,
                             0.0, 0.0, "blocked_lock", False)
                        continue
                    lo, hi = _band(bars_d, cfg)
                    slices, unfilled = tse_rules.fill_order("BUY", value, bars_d,
                                                            lo, hi, cfg)
                    af = float(adj_map.get((a, d), 1.0))
                    for sl in slices:
                        raw_px = sl["price"]
                        book.add(a, sl["value"] / raw_px * af)
                        book.cash -= sl["value"] + sl["fee"]
                        cost_cum += sl["fee"] + sl["slippage_cost"]
                        turnover_oneway += sl["value"]
                        _row(ledger, run_id, oid, d, a, "BUY",
                             bars_d[sl["bar_index"]]["ts_utc"], raw_px, sl["value"],
                             sl["fee"], sl["slippage_cost"], "filled", False)
                    if unfilled > 1e-6 and not slices:
                        _row(ledger, run_id, oid, d, a, "BUY", None, 0.0,
                             unfilled, 0.0, 0.0, "blocked_lock", False)
                else:
                    if a == USD and not usd_tradable:
                        continue
                    p_ref = g_today if a == GOLD else u_today
                    p_prev = last_gold if a == GOLD else last_usd
                    if not np.isfinite(p_ref):
                        continue
                    hs = hs_gold if a == GOLD else hs_usd
                    price = _leg_price(cfg.tse.gold_exec_mode, p_prev, p_ref, hs, "BUY")
                    fee_class = fee_class_gold if a == GOLD else "usd"
                    fee_amt = tse_rules.fee("BUY", fee_class, value, cfg) * cost_mult
                    if value + fee_amt > book.cash:
                        value = max(0.0, book.cash - fee_amt)
                        if value <= 1e-6:
                            continue
                    book.add(a, value / price)
                    book.cash -= value + fee_amt
                    cost_cum += fee_amt
                    turnover_oneway += value
                    _row(ledger, run_id, oid, d, a, "BUY", None, price, value,
                         fee_amt, 0.0, "filled", False)

        # ---- end-of-day mark ---------------------------------------------
        for a in stocks:
            v = px.at[d, a] if a in px.columns else np.nan
            if pd.notna(v):
                last_price[a] = float(v)
        if np.isfinite(g_today):
            last_gold = g_today
        if np.isfinite(u_today):
            last_usd = u_today

        wealth = book.cash + book.pending_total()
        row = {"run_id": run_id, "session_date": d}
        for a, q in book.pos.items():
            p = last_price.get(a) if a in stocks else (last_gold if a == GOLD else last_usd)
            if p is None or not np.isfinite(p):
                p = float(px.at[d, a]) if a in px.columns and pd.notna(px.at[d, a]) else 0.0
            wealth += q * p
        for a in [GOLD, CASH, USD] + stocks:
            p = last_price.get(a) if a in stocks else (last_gold if a == GOLD else last_usd)
            q = book.units(a)
            if a == CASH:
                row[f"w_{a}"] = (book.cash + book.pending_total()) / wealth if wealth > 0 else 0.0
            elif p is not None and np.isfinite(p) and wealth > 0:
                row[f"w_{a}"] = q * p / wealth
            else:
                row[f"w_{a}"] = 0.0
        row["wealth_rial"] = wealth
        row["gold_price"] = g_today
        row["wealth_gold"] = wealth / g_today if np.isfinite(g_today) else np.nan
        row["cost_cum"] = cost_cum
        row["turnover_oneway"] = turnover_oneway / wealth_prev if wealth_prev > 0 else 0.0
        row["n_stuck"] = sum(1 for r in ledger
                             if r["session_date"] == d and r["stuck"])
        row["cash_pending"] = book.pending_total()
        equity.append(row)

    eq = pd.DataFrame(equity)
    if len(eq) and eq["wealth_gold"].notna().any():
        # Normalise by the wealth the owner starts with, valued at the first
        # gold print: wealth_gold_0 = 1.0 means "the rial you started with,
        # expressed in gold units".  Entry costs are therefore visible
        # instead of being normalised away by the first post-trade row.
        first_gold = float(eq["gold_price"].dropna().iloc[0])
        base = float(cfg.backtest.initial_wealth_rial) / first_gold
        eq["wealth_gold"] = eq["wealth_gold"] / base
    led = pd.DataFrame(ledger)
    if len(led):
        led["slice_id"] = led.groupby(["run_id", "order_id"]).cumcount().astype("int32")
    return led, eq


# ---------------------------------------------------------------------------
# Baselines (§8.9)
# ---------------------------------------------------------------------------


def generate_baseline(name: str, symbol_days: pd.DataFrame,
                      macro_daily: pd.DataFrame | None, sessions: pd.DataFrame,
                      bars: pd.DataFrame, cfg) -> pd.DataFrame:
    """Target weights for one baseline in the `weights` table schema.

    Only rebalance dates carry a row; a date with no row means "hold".
    """
    name = BASELINE_ALIASES.get(name, name)
    if name not in BASELINES:
        raise ValueError(f"unknown baseline {name!r}; known: {BASELINES}")
    sess = _trading_sessions(sessions)
    dates = list(sess["session_date"])
    px = _price_frame(bars, symbol_days, macro_daily).reindex(dates)
    stocks = [c for c in px.columns if c not in (GOLD, USD)]

    sd = symbol_days.copy()
    sd["session_date"] = pd.to_datetime(sd["session_date"]).dt.date
    sd = sd.sort_values(["symbol", "session_date"], kind="mergesort")
    sd["tradable_prev"] = sd.groupby("symbol")["tradable"].shift(1).fillna(False)
    elig = (sd.pivot_table(index="session_date", columns="symbol",
                           values="in_universe", aggfunc="first")
            .reindex(dates).fillna(False).astype(bool))
    trad_prev = (sd.pivot_table(index="session_date", columns="symbol",
                                values="tradable_prev", aggfunc="first")
                 .reindex(dates).fillna(False).astype(bool))
    ok = elig & trad_prev

    rows: list[dict] = []

    def emit(d, wmap: dict[str, float]) -> None:
        ts = decision_ts(d, cfg)
        for a, v in wmap.items():
            if v > 1e-12:
                rows.append({"decision_ts": ts, "asset": a, "w_target": float(v)})

    month_first: dict[tuple[int, int], object] = {}
    for d in dates:
        month_first.setdefault((d.year, d.month), d)

    def eligible(d) -> list[str]:
        return [s for s in stocks if bool(ok.at[d, s])]

    if name == "gold":
        emit(dates[0], {GOLD: 1.0})
        return pd.DataFrame(rows)

    if name == "equal_weight_stocks":
        for d in month_first.values():
            sel = eligible(d)
            if sel:
                emit(d, {s: 1.0 / len(sel) for s in sel})
        return pd.DataFrame(rows)

    if name == "fifty_fifty":
        for d in month_first.values():
            sel = eligible(d)
            if not sel:
                # no eligible stock yet (listing-age filter): hold gold
                emit(d, {GOLD: 1.0})
                continue
            wmap = {GOLD: 0.5}
            wmap.update({s: 0.5 / len(sel) for s in sel})
            emit(d, wmap)
        return pd.DataFrame(rows)

    if name == "trend_index_gold":
        idx = px[stocks].pct_change().mean(axis=1).fillna(0.0)
        level = (1.0 + idx).cumprod()
        ratio = np.log(level / px[GOLD])
        ma = ratio.rolling(100, min_periods=20).mean()
        state = False
        for d in dates:
            r, m = ratio.get(d), ma.get(d)
            if pd.notna(r) and pd.notna(m):
                if not state and r > m + 0.01:
                    state = True
                elif state and r < m - 0.01:
                    state = False
            sel = eligible(d)
            if state and sel:
                emit(d, {s: 1.0 / len(sel) for s in sel})
            else:
                emit(d, {GOLD: 1.0})
        return pd.DataFrame(rows)

    look, skip = (60, 5) if name == "momentum_top3" else (20, 0)
    for d in month_first.values():
        i = dates.index(d)
        if i < look + skip + 1:
            continue
        d0, d1 = dates[i - look - skip], dates[i - skip]
        g = np.log(px.at[d1, GOLD] / px.at[d0, GOLD])
        if not np.isfinite(g):
            continue
        scores: dict[str, float] = {}
        for s in stocks:
            if not bool(ok.at[d, s]):
                continue
            a, b = px.at[d0, s], px.at[d1, s]
            if pd.isna(a) or pd.isna(b) or a <= 0:
                continue
            scores[s] = float(np.log(b / a) - g)
        if not scores:
            continue
        ranked = sorted(scores.items(), key=lambda kv: kv[1],
                        reverse=(name == "momentum_top3"))
        if name == "momentum_top3":
            top = [s for s, v in ranked[:3] if v > 0]
            if not top:
                emit(d, {GOLD: 1.0})
            else:
                emit(d, {s: 1.0 / len(top) for s in top})
        else:
            top = [s for s, _ in ranked[:3]]
            emit(d, {s: 1.0 / len(top) for s in top})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def run_and_write(weights: pd.DataFrame, bars, symbol_days, macro_daily, sessions,
                  cfg, run_id: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Run the simulator and persist ``runs/<run_id>/{ledger,equity,weights}``."""
    ledger, equity = run_backtest(weights, bars, symbol_days, macro_daily,
                                  sessions, cfg, run_id=run_id)
    out = Path(cfg.paths.runs) / run_id
    out.mkdir(parents=True, exist_ok=True)
    ledger.to_parquet(out / "ledger.parquet", index=False)
    equity.to_parquet(out / "equity.parquet", index=False)
    weights.to_parquet(out / "weights.parquet", index=False)
    return ledger, equity
