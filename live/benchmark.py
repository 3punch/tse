"""Fixed-window strategy league, measured in gold units.

Why this exists
---------------
A trading challenge ranks algorithms by "highest profit in a fixed window".
On this dataset that objective is backwards: gold compounded ~83%/yr over the
full research window (reports/FINAL_NUMBER.md), so almost every long-only
equity rule looks profitable in rials while *losing purchasing power*. Ranking
raw profit would reward exactly the mistake the whole project was built to
catch.

So this module keeps the useful part of a league -- a fixed window, several
strategies side by side, one unambiguous scoreboard -- and replaces the
objective with the project's own numeraire: **wealth measured in grams of
gold**. A reading of 0.40 means "you ended with 40% of the gold you started
with". 1.00 is the gold baseline. Anything below 1.00 lost to doing nothing.

Honesty rules (do not weaken these)
-----------------------------------
* Every number is computed at request time from local files. Nothing is
  hardcoded, no result is copied out of a report.
* Costs, slippage, next-session-open execution and the locked-up-open skip
  follow the frozen research rule (configs/frozen_rule.yaml).
* The h3 arm replays *stored out-of-sample probabilities*; it does NOT depend
  on the live engine running h3. The live engine runs whichever scorer passes
  verification at boot (h3 when models/h3.cbm is valid, otherwise momentum)
  and reports `scorer_actual` beside `scorer_declared` in /api/overview.
* The default preset uses the user's saved settings, so cadence / sleeve /
  cost can differ from the pre-registered experiment. This replay is a
  teaching instrument, NOT the authoritative backtest. Authoritative
  verdicts live in reports/M5_profit_levers.md, reports/regime_test.md and
  reports/FINAL_NUMBER.md.

Usage:
    python -m live.benchmark                 # prints the full-window league
    python -m live.benchmark --window 1y
"""

from __future__ import annotations

import argparse
import functools
import json

import numpy as np
import pandas as pd

from live import strategies
from live.config import COST_RT_MAIN, ROOT

# Frozen execution assumptions -- identical to scripts/regime_test.py and
# configs/frozen_rule.yaml. Changing any of these invalidates comparability.
TDY = 240.0                 # trading sessions per year
LOOKBACK = 5                # momentum lookback, matches live/scorer.py
GATE_Q = 0.90               # h3 expanding gate, matches REGIME_PREREG.md
SLIP_BASE = 5e-4
SLIP_RANGE = 0.25
PARTICIPATION = 0.20

WINDOWS: dict[str, dict] = {
    "1y":  {"label": "یک سال اخیر",       "sessions": 240},
    "3y":  {"label": "سه سال اخیر",       "sessions": 720},
    "5y":  {"label": "پنج سال اخیر",      "sessions": 1200},
    "all": {"label": "کل دورهٔ قابل ارزیابی", "sessions": 0},
}

PANEL_PATH = ROOT / "data" / "processed" / "panel_v2.parquet"
GOLD_PATH = ROOT / "data" / "raw" / "gold_daily.csv"
PROBA_PATH = ROOT / "data" / "processed" / "oos_proba_h3.parquet"

ARM_META = [
    {"id": "gold", "name": "نگهداری طلا (خط مبنا)",
     "plain": "هیچ معامله ای نمیکنی؛ فقط طلا نگه میداری. تمام ستون های دیگر نسبت به این سنجیده می شوند.",
     "rule": "buy & hold gold", "status": "baseline"},
    {"id": "equal_weight", "name": "سبد مساوی ۲۰ سهم",
     "plain": "از هر ۲۰ سهم به یک اندازه میخری و تا آخر نگه میداری. سادهترین شکل «پخش کردن پول».",
     "rule": "buy & hold equal-weight basket", "status": "baseline"},
    {"id": "momentum_top1", "name": "مومنتوم — بهترین سهم",
     "plain": "هر چند جلسه سراغ سهمی میروی که در ۵ جلسهٔ اخیر از بقیه بهتر بوده.",
     "rule": "baseline_momentum_v1", "status": "live"},
    {"id": "h3_top1", "name": "h3 — کران سهگانه (پیشبینی های ذخیره شده)",
     "plain": "همان کاری که مدل تحقیقاتی می کرد، ولی با احتمال هایی که قبلاً روی دادهٔ بروننمونه ذخیره شدهاند.",
     "rule": "h3_triple_barrier_v1", "status": "research"},
]

USER_ARM_META = {
    "id": "user_rule",
    "name": "قاعدهٔ کاربر (تأییدنشده)",
    "plain": "قاعده ای که خودت نوشت های. آزمایشی است، هیچ حکم پژوهشی پشت آن نیست "
             "و نباید به عنوان استراتژی سودآور تلقی شود.",
    "rule": "user-dsl",
    "status": "research",
}

# Idea 1 from docs/KAGGLE_INSPIRATION.html (Ubiquant-style cross-sectional
# market state). Research only: never enabled by default.
XS_ARM_META = {
    "id": "xs_momentum",
    "name": "مومنتوم + حالت بازار (پژوهش)",
    "plain": "همان مومنتوم، ولی متوسط بازده، درصد نماد های مثبت و رتبهٔ نوسان "
             "همان روز هم وارد تصمیم می شوند. فرضی های است که از مسابقهٔ Ubiquant "
             "الهام گرفته و هنوز تأیید نشده است.",
    "rule": "xs_market_state_v1",
    "status": "research",
}

# Idea from docs/LITERATURE_PROPOSAL.html: change execution before signal.
# A buy/hold band (partial adjustment) keeps the incumbent while it remains
# competitive, instead of switching to the new top-1 at every rebalance.
HYST_ARM_META = {
    "id": "hysteresis_top1",
    "name": "مومنتوم با باند نگهداری (پژوهش)",
    "plain": "نماد فعلی را تا وقتی جزء ۵ برتر است نگه می دارد و تنها زمانی عوض "
             "می کند که رتبهاش بدتر شود یا چالشگر اختلاف مشخصی داشته باشد. "
             "سیگنال همان مومنتوم است؛ فقط گردش معاملات کم می شود.",
    "rule": "hysteresis_top1_v1",
    "status": "research",
}


# ---------------------------------------------------------------------------
# Data -- loaded once, never hardcoded
# ---------------------------------------------------------------------------
@functools.lru_cache(maxsize=1)
def _data() -> tuple[pd.DataFrame, pd.Series, pd.DataFrame]:
    panel = pd.read_parquet(PANEL_PATH)
    panel["session_date"] = pd.to_datetime(panel["session_date"])
    gold = (pd.read_csv(GOLD_PATH, parse_dates=["date"])
            .set_index("date")["gold_irr"].sort_index())
    proba = pd.DataFrame(columns=["session_date", "symbol", "proba"])
    if PROBA_PATH.exists():
        proba = pd.read_parquet(PROBA_PATH)
        proba["session_date"] = pd.to_datetime(proba["session_date"])
    return panel, gold, proba


def sources() -> list[dict]:
    """Where the numbers came from, with file mtimes for traceability."""
    out = []
    for p in (PANEL_PATH, GOLD_PATH, PROBA_PATH):
        if p.exists():
            out.append({"path": str(p.relative_to(ROOT)).replace("\\", "/"),
                        "modified": pd.Timestamp(p.stat().st_mtime, unit="s").isoformat()})
    return out


# ---------------------------------------------------------------------------
# Signals -- decisions are made at session i, effective from session i+1
# ---------------------------------------------------------------------------
def _momentum_decisions(close_wide: pd.DataFrame, decision_idx: list[int],
                        *, market_state: bool = False) -> dict[int, str | None]:
    """Mirror of live/scorer.py::score_momentum, applied historically.

    Default path is byte-identical to the original baseline:

        score = 0.75 * pct_rank(5-session excess return)
              + 0.25 * pct_rank(price above its own 5-session mean)

    With ``market_state=True`` an opt-in research variant adds three
    cross-sectional summaries of the SAME session (no future data): the
    universe's mean 5-session return, the share of names with positive return,
    and each name's ranked 20-session volatility. In a weak tape the weight
    shifts toward relative strength and penalises high volatility; in a strong
    tape trend confirmation matters more. This is a hypothesis, not a finding.
    """
    out: dict[int, str | None] = {}
    for i in decision_idx:
        if i < LOOKBACK + 1:
            out[i] = None
            continue
        w = close_wide.iloc[: i + 1]
        base = w.iloc[-LOOKBACK - 1]
        last = w.iloc[-1]
        mom = (last / base - 1).replace([np.inf, -np.inf], np.nan)
        excess = (mom - mom.mean()).dropna()
        above = (last > w.iloc[-LOOKBACK:].mean()).astype(float)
        if excess.empty:
            out[i] = None
            continue
        rank_excess = excess.rank(pct=True)
        rank_above = above.reindex(excess.index).fillna(0).rank(pct=True)
        if not market_state:
            score = rank_excess * 0.75 + rank_above * 0.25
        else:
            tape = float(mom.mean())                     # cross-sectional mean
            breadth = float((mom > 0).mean())            # cross-sectional share
            tilt = float(np.tanh(tape / 0.02)) * (0.5 + 0.5 * breadth)
            w_above = float(np.clip(0.25 + 0.20 * tilt, 0.05, 0.45))
            vol = w.pct_change().iloc[-20:].std()
            rank_vol = vol.reindex(excess.index).fillna(0).rank(pct=True)
            score = (rank_excess * (1 - w_above) + rank_above * w_above
                     - 0.10 * max(0.0, -tilt) * rank_vol)
        out[i] = str(score.idxmax())
    return out


def _hysteresis_decisions(close_wide: pd.DataFrame,
                          decision_idx: list[int], *,
                          keep_top_k: int = 5,
                          switch_margin: float = 0.005) -> dict[int, str | None]:
    """Top-1 momentum with a buy/hold band (partial adjustment).

    The score is the ORIGINAL baseline momentum score -- no new signal is used.
    State is carried between decision dates: keep the incumbent while its rank
    is within ``keep_top_k`` and the leading challenger beats it by no more
    than ``switch_margin`` (score units, 0..1). This reduces turnover; it is
    not evidence of higher alpha.
    """
    if keep_top_k < 1:
        raise ValueError("keep_top_k must be >= 1")
    if not 0 <= switch_margin <= 1:
        raise ValueError("switch_margin must be within [0, 1]")

    out: dict[int, str | None] = {}
    current: str | None = None
    for i in decision_idx:
        if i < LOOKBACK + 1:
            out[i] = None
            continue
        w = close_wide.iloc[: i + 1]
        base = w.iloc[-LOOKBACK - 1]
        last = w.iloc[-1]
        mom = (last / base - 1).replace([np.inf, -np.inf], np.nan)
        excess = (mom - mom.mean()).dropna()
        above = (last > w.iloc[-LOOKBACK:].mean()).astype(float)
        if excess.empty:
            out[i] = None
            continue
        score = (excess.rank(pct=True) * 0.75
                 + above.reindex(excess.index).fillna(0).rank(pct=True) * 0.25)
        score = score.dropna().sort_values(ascending=False)
        if score.empty:
            out[i] = None
            continue

        best_sym = str(score.index[0])
        if current is not None and current in score.index:
            rank = int(score.index.get_loc(current)) + 1
            lead = float(score.iloc[0]) - float(score[current])
            if rank <= keep_top_k and lead <= switch_margin:
                out[i] = current
                continue
        out[i] = best_sym
        current = best_sym
    return out


def _h3_decisions(proba: pd.DataFrame, sessions: pd.DatetimeIndex,
                  decision_idx: list[int],
                  gate_min_rows: int = 200) -> dict[int, str | None]:
    """Pre-registered gate: expanding 90th pct of strictly prior probabilities.

    `gate_min_rows` is 200 in the pre-registration. It is a parameter only so
    tiny synthetic panels can be exercised in tests; production never overrides
    it.
    """
    if proba.empty or "proba" not in proba.columns:
        return {i: None for i in decision_idx}
    pw = (proba.pivot_table(index="session_date", columns="symbol",
                            values="proba", aggfunc="last")
          .reindex(sessions))
    # pandas >= 2.2 removed dropna= from stack(); the new implementation does
    # not emit NA rows, so stack() then dropna() works on both versions.
    stacked = pw.stack().dropna()
    out: dict[int, str | None] = {}
    for i in decision_idx:
        d = sessions[i]
        prior = stacked[stacked.index.get_level_values(0) < d]
        if len(prior) < gate_min_rows:
            out[i] = None
            continue
        gate = float(np.quantile(prior.to_numpy(), GATE_Q))
        row = pw.loc[d].dropna()
        if row.empty:
            out[i] = None
            continue
        sym = str(row.idxmax())
        out[i] = sym if float(row.max()) >= gate else None
    return out


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------
def _finite(v, default: float = 0.0) -> float:
    """float() that also rejects NaN/inf -- a NaN range_pct would poison a run."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if np.isfinite(f) else default


def _simulate(by_sym: dict[str, pd.DataFrame], sessions: pd.DatetimeIndex,
              r_gold: np.ndarray, decisions: dict[int, str | None],
              *, sleeve: float, cost_rt: float
              ) -> tuple[np.ndarray, list[dict], float]:
    """One arm. Returns (daily excess-vs-gold returns, trades, cost paid).

    A sleeve of `s` means s of the book is in the stock and (1-s) stays in
    gold. For a daily-rebalanced two-asset book the relative return is exactly
        (1 + s * ((1+r_stock)/(1+r_gold) - 1))
    so `rel = s * ((1+r_s)/(1+r_g) - 1)`. Costs are charged on the traded
    notional, i.e. s * cost_rt / 2 at entry and again at exit.
    """
    n = len(sessions)
    rel = np.zeros(n, dtype=float)
    order = sorted(decisions)
    trades: list[dict] = []
    cost_paid = 0.0

    for k, di in enumerate(order):
        sym = decisions[di]
        if sym is None or sym not in by_sym:
            continue
        e = di + 1
        x = order[k + 1] + 1 if k + 1 < len(order) else n
        if e >= n:
            break
        rows = by_sym[sym]
        d_e = sessions[e]
        if d_e not in rows.index:
            continue
        r_e = rows.loc[d_e]
        if bool(r_e.get("open_locked_up", False)):
            continue                                   # no fill on limit-up open
        op = float(r_e["open"])
        if not np.isfinite(op) or op <= 0:
            continue
        slip_in = SLIP_BASE + SLIP_RANGE * PARTICIPATION * _finite(
            r_e.get("range_pct"))
        entry = op * (1 + slip_in)
        cl_e = _finite(r_e["close"], default=-1.0)
        if cl_e <= 0:
            continue

        for i in range(e, min(x, n)):
            d_i = sessions[i]
            if d_i not in rows.index:
                continue
            r_ = rows.loc[d_i]
            if i == e:
                r_s = cl_e / entry - 1
            elif (i == x - 1 and x < n and sessions[x] in rows.index
                  and not bool(rows.loc[sessions[x]].get("open_locked_up", False))):
                rn = rows.loc[sessions[x]]
                slip_out = SLIP_BASE + SLIP_RANGE * PARTICIPATION * _finite(
                    rn.get("range_pct"))
                exit_px = _finite(rn["open"]) * (1 - slip_out)
                cl_i = _finite(r_["close"])
                r_s = exit_px / cl_i - 1 if exit_px > 0 and cl_i > 0 else 0.0
            else:
                r_s = _finite(r_.get("ret_cc"))
            rel[i] += sleeve * ((1 + r_s) / (1 + r_gold[i]) - 1)

        half = sleeve * cost_rt / 2
        rel[e] -= half
        rel[min(x, n - 1)] -= half
        cost_paid += 2 * half
        trades.append({"entry": str(sessions[e].date()),
                       "exit": str(sessions[min(x, n - 1)].date()),
                       "symbol": sym})
    return rel, trades, cost_paid


def _arm_metrics(rel: np.ndarray, sessions: pd.DatetimeIndex, meta: dict,
                 trades: list[dict], cost_paid: float,
                 curve_points: int = 180) -> dict:
    wealth = np.cumprod(1.0 + rel)
    n = len(wealth)
    terminal = float(wealth[-1])
    cagr = float(terminal ** (TDY / n) - 1) if terminal > 0 else -1.0
    dd = float((wealth / np.maximum.accumulate(wealth) - 1).min())

    years = pd.Series(rel, index=sessions).groupby(sessions.year)
    per_year = [{"year": int(y), "sessions": len(v),
                 "excess": float(np.prod(1.0 + v.to_numpy()) - 1)}
                for y, v in years]

    idx = np.unique(np.linspace(0, n - 1, min(curve_points, n)).astype(int))
    curve = [{"date": str(sessions[i].date()),
              "w": round(float(wealth[i]), 6)} for i in idx]

    return {
        **meta,
        "terminal_gold_wealth": round(terminal, 6),
        "cagr_vs_gold": round(cagr, 6),
        "max_drawdown": round(dd, 6),
        "hit_rate": round(float((rel > 0).mean()), 6),
        "trades": len(trades),
        "switches_per_year": round(len(trades) / (n / TDY), 3),
        "cost_paid": round(cost_paid, 6),
        "per_year": per_year,
        "curve": curve,
    }


# ---------------------------------------------------------------------------
# User DSL arm
# ---------------------------------------------------------------------------
def _custom_decisions(close_wide: pd.DataFrame, r_gold: np.ndarray,
                      decision_idx: list[int], custom_rule,
                      cost_rt: float = COST_RT_MAIN) -> dict[int, str | None]:
    """Drive a compiled DSL rule with a vetted numeric context.

    The rule never sees a path, a DB handle or another symbol's raw file — only
    the numbers listed here. Held-session counting lets an `exit` rule such as
    `held_sessions >= 3` actually fire. A decision is recorded only when the
    target actually changes, so the simulator does not double-charge a cost for
    simply continuing to hold the same name.
    """
    out: dict[int, str | None] = {}
    current: str | None = None
    held = 0
    g_level = np.cumprod(1.0 + r_gold)

    for i in decision_idx:
        if i < LOOKBACK + 1:
            continue
        w = close_wide.iloc[: i + 1]
        base = w.iloc[-LOOKBACK - 1]
        last = w.iloc[-1]
        mom = (last / base - 1).replace([np.inf, -np.inf], np.nan)
        excess = mom - mom.mean()
        above = (last > w.iloc[-LOOKBACK:].mean()).astype(float)
        score = (excess.rank(pct=True) * 0.75
                 + above.reindex(excess.index).fillna(0).rank(pct=True) * 0.25)
        vol = w.pct_change().iloc[-20:].std().fillna(0.0)
        gold5 = float(np.prod(1.0 + r_gold[max(0, i - LOOKBACK): i + 1]) - 1)
        gold_trend = (float(np.log(g_level[i] / g_level[i - 60]))
                      if i >= 60 and g_level[i - 60] > 0 else 0.0)

        actions: dict[str, str] = {}
        best_sym, best_score = None, -np.inf
        for sym in score.index:
            m = _finite(mom.get(sym))
            s = _finite(score.get(sym))
            ctx = {
                "symbol": str(sym),
                "score": s,
                "rank": s,
                "excess_5d": _finite(excess.get(sym)),
                "mom5": m,
                "above_mean": _finite(above.get(sym)),
                "gold_trend": gold_trend,
                "held_sessions": held if str(sym) == current else 0,
                "cost_rt": cost_rt,
                "vol": _finite(vol.get(sym)),
                "excess_vs_gold": m - gold5,
            }
            act = str(custom_rule(ctx).get("action", "HOLD"))
            actions[str(sym)] = act
            if act == "BUY" and s > best_score:
                best_sym, best_score = str(sym), s

        # An explicit exit wins over a fresh entry.
        if current is not None and actions.get(current) == "SELL":
            out[i] = None
            current, held = None, 0
            continue
        if best_sym is not None and best_sym != current:
            out[i] = best_sym
            current, held = best_sym, 0
        elif current is not None:
            held += 1
        # else: no position and no qualifying entry -> remain in gold

    return out


# ---------------------------------------------------------------------------
# Pure compute (testable with a synthetic panel)
# ---------------------------------------------------------------------------
def compute(panel: pd.DataFrame, gold: pd.Series, proba: pd.DataFrame, *,
            window: str = "all", cost_rt: float = 0.0125,
            rebalance_sessions: int = 10, sleeve: float = 0.30,
            gate_min_rows: int = 200, curve_points: int = 180,
            custom_rule=None, market_state: bool = False,
            hysteresis: bool = False, hysteresis_top_k: int = 5,
            hysteresis_margin: float = 0.005) -> dict:
    """Run the whole league. Pure: all inputs are DataFrames/Series/scalars."""
    if window not in WINDOWS:
        raise ValueError(f"unknown window: {window}")
    if not 0 <= sleeve <= 1:
        raise ValueError("sleeve must be within [0, 1]")
    if cost_rt < 0 or rebalance_sessions < 1:
        raise ValueError("cost_rt / rebalance_sessions out of range")
    if hysteresis and (hysteresis_top_k < 1
                       or not 0 <= hysteresis_margin <= 1):
        raise ValueError("hysteresis_top_k / hysteresis_margin out of range")

    panel = panel.copy()
    panel["session_date"] = pd.to_datetime(panel["session_date"])
    gold = gold.copy().sort_index()

    all_sessions = pd.DatetimeIndex(sorted(panel["session_date"].unique()))
    gold_ok = set(gold.dropna().index)
    scored = (set(proba.dropna(subset=["proba"])["session_date"].unique())
              if not proba.empty and "proba" in proba.columns else set())
    sessions = pd.DatetimeIndex(
        [d for d in all_sessions
         if d in gold_ok and (not scored or d in scored)])
    want = WINDOWS[window]["sessions"]
    if want and want < len(sessions):
        sessions = sessions[-want:]
    if len(sessions) < 12:
        raise ValueError(f"not enough sessions in window: {len(sessions)}")

    sub = panel[panel["session_date"].isin(sessions)]
    close_wide = (sub.pivot(index="session_date", columns="symbol",
                            values="close").reindex(sessions))
    by_sym = {str(s): g.set_index("session_date").sort_index()
              for s, g in sub.groupby("symbol")}

    g_level = gold.reindex(sessions).ffill()
    r_gold = g_level.pct_change().fillna(0.0).to_numpy()
    decision_idx = list(range(0, len(sessions), rebalance_sessions))

    arms: list[dict] = []

    # 1. gold -- flat by construction
    m = ARM_META[0]
    arms.append(_arm_metrics(np.zeros(len(sessions)), sessions, m, [], 0.0,
                             curve_points))

    # 2. buy & hold equal-weight basket
    level = (close_wide / close_wide.iloc[0]).mean(axis=1)
    r_basket = level.pct_change().fillna(0.0).to_numpy()
    rel_ew = sleeve * ((1 + r_basket) / (1 + r_gold) - 1)
    rel_ew[0] -= sleeve * cost_rt / 2
    rel_ew[-1] -= sleeve * cost_rt / 2
    arms.append(_arm_metrics(rel_ew, sessions, ARM_META[1], [{"symbol": "basket"}],
                             sleeve * cost_rt, curve_points))

    # 3 & 4. top-1 rules
    for meta, dec in (
        (ARM_META[2], _momentum_decisions(close_wide, decision_idx)),
        (ARM_META[3], _h3_decisions(proba, sessions, decision_idx,
                                    gate_min_rows=gate_min_rows)),
    ):
        rel, trades, paid = _simulate(by_sym, sessions, r_gold, dec,
                                      sleeve=sleeve, cost_rt=cost_rt)
        arms.append(_arm_metrics(rel, sessions, meta, trades, paid,
                                 curve_points))

    # 5. opt-in research arm: cross-sectional market state (idea 1)
    if market_state:
        dec = _momentum_decisions(close_wide, decision_idx, market_state=True)
        rel, trades, paid = _simulate(by_sym, sessions, r_gold, dec,
                                      sleeve=sleeve, cost_rt=cost_rt)
        arm = _arm_metrics(rel, sessions, XS_ARM_META, trades, paid,
                           curve_points)
        arm["verdict"] = "UNVALIDATED"
        arms.append(arm)

    # 6. opt-in research arm: partial-adjustment / buy-hold band
    if hysteresis:
        dec = _hysteresis_decisions(
            close_wide, decision_idx, keep_top_k=hysteresis_top_k,
            switch_margin=hysteresis_margin)
        rel, trades, paid = _simulate(by_sym, sessions, r_gold, dec,
                                      sleeve=sleeve, cost_rt=cost_rt)
        arm = _arm_metrics(rel, sessions, HYST_ARM_META, trades, paid,
                           curve_points)
        arm["verdict"] = "UNVALIDATED"
        arms.append(arm)

    # 7. optional user-authored DSL rule -- always research / UNVALIDATED
    if custom_rule is not None:
        rh = str(getattr(custom_rule, "rule_hash", "user-dsl-unknown"))
        spec = getattr(custom_rule, "spec", {}) or {}
        rule_sleeve = float(spec.get("weights", {}).get("sleeve", sleeve))
        dec = _custom_decisions(close_wide, r_gold, decision_idx, custom_rule,
                                cost_rt=cost_rt)
        rel, trades, paid = _simulate(by_sym, sessions, r_gold, dec,
                                      sleeve=rule_sleeve, cost_rt=cost_rt)
        meta = {**USER_ARM_META, "rule": rh}
        arm = _arm_metrics(rel, sessions, meta, trades, paid, curve_points)
        arm["verdict"] = "UNVALIDATED"
        arm["rule_hash"] = rh
        arms.append(arm)

    non_gold = [a for a in arms if a["status"] != "baseline"
                or a["id"] == "equal_weight"]
    best = max(non_gold, key=lambda a: a["cagr_vs_gold"])
    nominal_multiple = float(g_level.iloc[-1] / g_level.iloc[0])
    params: dict = {"cost_rt": cost_rt,
                    "rebalance_sessions": rebalance_sessions,
                    "sleeve": sleeve, "gate_q": GATE_Q,
                    "lookback": LOOKBACK, "sessions_per_year": TDY,
                    "market_state": market_state}
    if hysteresis:
        params.update({"hysteresis": True,
                       "hysteresis_top_k": hysteresis_top_k,
                       "hysteresis_margin": hysteresis_margin})

    return {
        "ok": True,
        "window": {"key": window, "label": WINDOWS[window]["label"],
                   "sessions": len(sessions),
                   "start": str(sessions[0].date()),
                   "end": str(sessions[-1].date()),
                   "limited_by": ("h3 scored sessions ∩ gold" if scored
                                  else "panel ∩ gold")},
        "params": params,
        "gold": {"nominal_multiple": round(nominal_multiple, 6),
                 "nominal_cagr": round(
                     float(nominal_multiple ** (TDY / len(sessions)) - 1), 6),
                 "note": "Nominal IRR return of gold over THIS window. The "
                         "+83.4%/yr in reports/FINAL_NUMBER.md covers a "
                         "different (longer) window; do not compare directly."},
        "arms": arms,
        "baseline_id": "gold",
        "verdict": {
            "best_non_gold": best["id"],
            "best_cagr_vs_gold": best["cagr_vs_gold"],
            "any_beat_gold": any(a["cagr_vs_gold"] > 0 for a in non_gold),
            "beating_count": sum(a["cagr_vs_gold"] > 0 for a in non_gold),
            "total_count": len(non_gold),
            "message": ("هیچ استراتژیای در این پنجره از طلا جلو نزد."
                        if not any(a["cagr_vs_gold"] > 0 for a in non_gold)
                        else "برخی استراتژی ها در این پنجره از طلا جلو زدند؛ "
                             "به هشدار انتخاب برنده توجه کنید."),
        },
        "context": dict(strategies.RESEARCH_CONTEXT),
        "sources": sources(),
        "disclosure": [
            ("همهٔ اعداد «بر حسب طلا» هستند: ۱ یعنی هماندازهٔ طلا ماند های، "
            "کمتر از ۱ یعنی از طلا عقب ماند های. سود ریالی در این دوره گمراهکننده است."),
            ("این یک بازپخش آموزشی روی دادهٔ تاریخی است، نه بکتستِ ازپیشثبتشدهٔ پروژه. "
            "حکم های معتبر در reports/FINAL_NUMBER.md و reports/regime_test.md هستند."),
            ("بازوی h3 از احتمال های بروننمون های ذخیره شده استفاده می کند، نه مدل زنده. "
            "موتور زنده بسته به سلامت artifact، h3 یا momentum اجرا می کند و «اعلانشده / واقعی» همیشه در /api/overview ثبت می شود."),
            ("پیشفرض از تنظیمات ذخیره شدهٔ شما استفاده می کند (دورهٔ بازنگری، سهم سهام، "
            "سناریوی هزینه). با preset=frozen مقادیر قفلشدهٔ پژوهش اعمال می شود."),
            ("دروازهٔ quantile در قانون top-1 هیچوقت بسته نمی شود (بالاترین رتبه = ۱٫۰)؛ "
            "برای همین در این بازپخش اعمال نشده است."),
            ("اجرا در قیمت بازگشایی جلسهٔ بعد، پر نشدن در صف خرید، لغزش ۵bp + ۰٫۲۵×دامنه×۰٫۲۰، "
            "نیمی از هزینه در ورود و نیمی در خروج."),
            ("برندهٔ یک پنجره مدرک نیست: با ۲۰ استراتژی، شانس محض می تواند شارپ ۱٫۰۷ بسازد، "
            "در حالی که شارپ طلا ۱٫۷۹ بوده است."),
            "معاملهٔ کاغذی است؛ هیچ سفارش واقعی ثبت نمی شود و نتیجهٔ گذشته آینده را تضمین نمی کند.",
        ] + ([("بازوی حالت بازار یک فرضیهٔ پژوهشی تازه است و UNVALIDATED است؛ "
               "فقط مشاهدهٔ مقطعی همان جلسه را استفاده می کند، ولی مدرکی بر برتر بودن آن وجود ندارد.")]
             if market_state else [])
        + ([("باند نگهداری یک تغییر در اجراست، نه کشف سیگنال جدید؛ "
               "کاهش گردش معاملات الزاماً سودآوری نمیآورد و UNVALIDATED است.")]
             if hysteresis else [])
        + ([("قاعدهٔ کاربر فقط شبیهسازی شده و UNVALIDATED است؛ "
              "هیچ حکم پژوهشی و هیچ مجوز معامله ای پشت آن نیست. "
              "فقط همان پارامتر های اجراشده را باور کن.")]
             if custom_rule is not None else []),
    }


# ---------------------------------------------------------------------------
# Runtime entry point
# ---------------------------------------------------------------------------
def _params(preset: str) -> tuple[float, int, float, str]:
    if preset == "frozen":
        # configs/frozen_rule.yaml / REGIME_PREREG.md
        return 0.0125, 3, 1.0, "frozen"
    from live import runtime  # lazy: avoids a cycle
    cfg = runtime.resolve()
    return (float(cfg["cost_rt"]), int(cfg["rebalance_sessions"]),
            float(cfg["sleeve"]), "settings")


def _load_custom_rule(rule_key: str):
    """Resolve a saved DSL artifact by id or canonical hash, then compile it."""
    from live import artifacts, rules  # lazy: keeps imports cheap
    art = artifacts.find_by_hash(rule_key)
    if art is None:
        raise ValueError(f"unknown rule: {rule_key}")
    if art.get("kind") != "dsl":
        raise ValueError("artifact is not a DSL rule")
    content = art.get("content", "")
    if art.get("fmt") == "yaml":
        import yaml
        spec = yaml.safe_load(content)
    else:
        spec = json.loads(content)
    return rules.compile_rule(spec)


@functools.lru_cache(maxsize=32)
def _cached(window: str, preset: str, cost_rt: float,
            rebalance_sessions: int, sleeve: float,
            rule_key: str = "") -> str:
    panel, gold, proba = _data()
    return json.dumps(compute(panel, gold, proba, window=window,
                              cost_rt=cost_rt,
                              rebalance_sessions=rebalance_sessions,
                              sleeve=sleeve,
                              custom_rule=(_load_custom_rule(rule_key)
                                           if rule_key else None)),
                      ensure_ascii=False)


def preview_settings(patch: dict, window: str = "all") -> dict:
    """Replay the league with a candidate patch without persisting it.

    This is a UX aid, not a new trial: it uses the same frozen replay data and
    the same historical arms. It must never claim that a better-looking point
    is a discovered strategy.
    """
    from live import runtime, strategies
    if window not in WINDOWS:
        raise ValueError(f"unknown window: {window}")
    merged = dict(strategies.load_settings())
    errors = []
    for k, v in (patch or {}).items():
        ok, why = strategies.validate(k, v)
        if ok:
            merged[k] = v
        else:
            errors.append(f"{k}: {why}")
    if errors:
        raise ValueError("; ".join(errors))
    cost = runtime.COST_RT.get(merged["cost_scenario"], COST_RT_MAIN)
    cadence = int(merged["rebalance_sessions"])
    sleeve = float(merged["sleeve"])
    out = json.loads(_cached(window, "settings", cost, cadence, sleeve))
    out["params"] = {
        "cost_rt": cost, "rebalance_sessions": cadence, "sleeve": sleeve,
        "preset": "preview", "preset_resolved": "unsaved candidate patch",
    }
    out["validation"] = _cross_check(out, "settings")
    out["preview"] = {
        "unsaved": True,
        "note": "این replay تاریخی است، پیشبینی آینده نیست. بهترین نقطهٔ این جدول را به عنوان تنظیم برنده انتخاب نکن.",
    }
    return out


def run(window: str = "all", preset: str = "settings",
        rule_hash: str | None = None) -> dict:
    """API-facing entry. Cached by (window, preset, resolved params, rule)."""
    if window not in WINDOWS:
        raise ValueError(f"unknown window: {window}; choose from {list(WINDOWS)}")
    if preset not in ("settings", "frozen"):
        raise ValueError("preset must be 'settings' or 'frozen'")
    cost, cadence, sleeve, resolved = _params(preset)
    key = rule_hash or ""
    out = json.loads(_cached(window, preset, cost, cadence, sleeve, key))
    if rule_hash:
        out["params"]["rule_hash"] = rule_hash
    out["params"]["preset"] = preset
    out["params"]["preset_resolved"] = resolved
    out["validation"] = _cross_check(out, preset)
    return out


def run_spec(spec: dict, window: str = "all",
             preset: str = "settings") -> dict:
    """Run an in-memory DSL spec. Used by the API for unsaved editor content."""
    from live import rules  # lazy, no import cycle
    fn = rules.compile_rule(spec)
    if window not in WINDOWS:
        raise ValueError(f"unknown window: {window}")
    cost, cadence, sleeve, resolved = _params(preset)
    panel, gold, proba = _data()
    out = compute(panel, gold, proba, window=window,
                  cost_rt=cost, rebalance_sessions=cadence, sleeve=sleeve,
                  custom_rule=fn)
    out["params"]["preset"] = preset
    out["params"]["preset_resolved"] = resolved
    return out


def _cross_check(out: dict, preset: str) -> dict:
    """Compare the h3 arm against the pre-registered control, if available.

    This is a real check, not a label: with preset=frozen the two experiments
    are the same rule, so their CAGR-vs-gold should agree. If they do not, the
    replay must not be trusted.
    """
    path = ROOT / "reports" / "regime_test" / "verdict.json"
    if not path.exists():
        return {"available": False, "reason": "verdict.json not found"}
    try:
        ref = json.loads(path.read_text(encoding="utf-8"))["r0"]["cagr_vs_gold"]
    except (KeyError, ValueError, OSError):
        return {"available": False, "reason": "verdict.json unreadable"}
    got = next(a["cagr_vs_gold"] for a in out["arms"] if a["id"] == "h3_top1")
    diff = abs(float(got) - float(ref))
    return {
        "available": True,
        "reference": "reports/regime_test/verdict.json · R0 control",
        "reference_cagr_vs_gold": float(ref),
        "replay_cagr_vs_gold": float(got),
        "abs_diff": round(diff, 6),
        "comparable": preset == "frozen" and out["window"]["key"] == "all",
        "matches": diff < 0.02,
        "note": ("با تنظیمات قفلشده، این بازپخش همان آزمایش ازپیشثبتشده است و "
                 "عددش باید با کنترل R0 یکی باشد." if preset == "frozen" else
                 "با تنظیمات شما (سهم سهام/دورهٔ بازنگری متفاوت) مقایسه با R0 "
                 "معنا ندارد؛ همین تفاوت خودش موضوع درس است."),
    }


def invalidate() -> None:
    """Call after user settings change so the league reflects the new config."""
    _cached.cache_clear()
    _sensitivity_cached.cache_clear()


# ---------------------------------------------------------------------------
# Parameter sensitivity -- "what actually happens if I raise this knob?"
# ---------------------------------------------------------------------------
SENSITIVITY: dict[str, dict] = {
    "sleeve": {
        "label": "سهم سهام از پول", "unit": "٪",
        "grid": [0.10, 0.20, 0.30, 0.50, 0.70, 1.00],
        "plain": "چقدر از پولت را به جای طلا میگذاری روی سهم. "
                 "بقیه همچنان طلا می ماند. عدد کوچک یعنی محتاط، عدد بزرگ یعنی پرریسک.",
        "low": "پول کمتری وارد سهم می شود؛ هم زیان احتمالی کمتر است هم سود احتمالی. "
               "هزینهٔ معامله هم کمتر می شود چون حجم معامله کوچکتر است.",
        "high": "همهٔ پول وارد سهم می شود. در این دوره چون طلا خیلی بهتر بود، "
                "هرچه بیشتر به سهم بدهی بیشتر عقب میمانی — و کارمزد هم بیشتر می دهی.",
    },
    "rebalance_sessions": {
        "label": "هر چند جلسه دوباره تصمیم بگیریم", "unit": "جلسه",
        "grid": [3, 5, 10, 20, 40],
        "plain": "فاصلهٔ بین دوبار بررسی کردن و عوض کردن سهم. "
                 "۳ یعنی تقریباً هر هفته، ۴۰ یعنی تقریباً هر دو ماه.",
        "low": "تصمیمگیری مکرر → معاملات زیاد → کارمزد زیاد. "
               "پروژه نشان داد حداکثر فرکانس قابل تحمل ماهانه است، نه هفتگی.",
        "high": "معاملات و کارمزد کمتر، ولی واکنش به تغییر بازار کندتر "
                "و ممکن است سهمی را خیلی دیر عوض کنی.",
    },
    "cost_rt": {
        "label": "هزینهٔ رفتوبرگشت معامله", "unit": "٪",
        "grid": [0.0, 0.00625, 0.0125, 0.020, 0.026],
        "plain": "کارمزد، مالیات و لغزش قیمتی که برای یک خرید و فروش کامل می دهی. "
                 "۰٪ یعنی دنیای خیالی بدون هزینه؛ ۲٫۶٪ سناریوی بدبینانه است.",
        "low": "نتیجه بهتر به نظر می رسد، ولی در دنیای واقعی وجود ندارد. "
               "از آن فقط برای فهمیدن اینکه «چقدر از ضررمان از هزینههاست» استفاده کن.",
        "high": "نتیجه بدتر می شود. مهارت انتخاب سهم در این پروژه حدود ۰٫۵۷۵٪ "
                "در ۳ جلسه بود، یعنی ۲٫۶ برابر کوچکتر از همین هزینه.",
    },
}


@functools.lru_cache(maxsize=32)
def _sensitivity_cached(param: str, window: str, preset: str,
                        cost_rt: float, cadence: int, sleeve: float,
                        rule_key: str = "") -> str:
    panel, gold, proba = _data()
    spec = SENSITIVITY[param]
    base = {"window": window, "cost_rt": cost_rt,
                "rebalance_sessions": cadence, "sleeve": sleeve,
                "custom_rule": (_load_custom_rule(rule_key)
                             if rule_key else None)}
    points = []
    for v in spec["grid"]:
        kw = dict(base)
        kw[param] = v
        r = compute(panel, gold, proba, **kw)
        points.append({
            "value": v,
            "arms": [{"id": a["id"], "name": a["name"],
                      "cagr_vs_gold": a["cagr_vs_gold"],
                      "terminal_gold_wealth": a["terminal_gold_wealth"],
                      "max_drawdown": a["max_drawdown"],
                      "trades": a["trades"]} for a in r["arms"]],
        })
    first, last = points[0]["arms"], points[-1]["arms"]
    deltas = [
        {"id": a["id"], "name": a["name"],
         "from": a["cagr_vs_gold"],
         "to": next(x["cagr_vs_gold"] for x in last if x["id"] == a["id"])}
        for a in first if a["id"] != "gold"
    ]
    for d in deltas:
        d["delta"] = round(d["to"] - d["from"], 6)
    return json.dumps({
        "ok": True,
        "param": param,
        "label": spec["label"], "unit": spec["unit"],
        "plain": spec["plain"], "low": spec["low"], "high": spec["high"],
        "window": window, "preset": preset,
        "base_params": base,
        "points": points,
        "deltas": deltas,
        "sources": sources(),
        "disclosure": [
            "همهٔ نقاط با دادهٔ یکسان و فقط با تغییر همین یک پارامتر محاسبه شدهاند.",
            "محور عمودی «بازده سالانه نسبت به طلا» است، نه سود ریالی.",
            ("این حساسیت نشان می دهد نتیجه چقدر به یک تصمیم ساده وابسته است؛ "
            "بهترین نقطهٔ نمودار را به عنوان «تنظیم برنده» انتخاب نکن."),
        ],
    }, ensure_ascii=False)


def sensitivity(param: str = "sleeve", window: str = "all",
                preset: str = "settings",
                rule_hash: str | None = None) -> dict:
    """Recompute the league across a grid of ONE parameter, all else fixed."""
    if param not in SENSITIVITY:
        raise ValueError(f"unknown param: {param}; choose from {list(SENSITIVITY)}")
    if window not in WINDOWS:
        raise ValueError(f"unknown window: {window}")
    if preset not in ("settings", "frozen"):
        raise ValueError("preset must be 'settings' or 'frozen'")
    cost, cadence, sleeve, _ = _params(preset)
    out = json.loads(_sensitivity_cached(param, window, preset,
                                         cost, cadence, sleeve,
                                         rule_hash or ""))
    if rule_hash:
        out["rule_hash"] = rule_hash
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", default="all", choices=list(WINDOWS))
    ap.add_argument("--preset", default="settings",
                    choices=("settings", "frozen"))
    a = ap.parse_args()
    r = run(a.window, a.preset)
    print(f"window {r['window']['start']} .. {r['window']['end']} "
          f"({r['window']['sessions']} sessions)  preset={a.preset}")
    print(f"gold nominal: {r['gold']['nominal_multiple']:.2f}x  "
          f"CAGR {r['gold']['nominal_cagr']:.2%}\n")
    print(f"{'arm':<34}{'wealth/gold':>14}{'CAGR vs gold':>16}"
          f"{'MaxDD':>10}{'trades':>9}")
    print("-" * 83)
    for x in r["arms"]:
        print(f"{x['name'][:33]:<34}{x['terminal_gold_wealth']:>14.4f}"
              f"{x['cagr_vs_gold']:>15.2%}{x['max_drawdown']:>10.1%}"
              f"{x['trades']:>9}")
    print("\n" + r["verdict"]["message"])


if __name__ == "__main__":
    main()
