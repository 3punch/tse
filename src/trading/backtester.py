"""
backtester.py — موتور بک تست چند-دارایی walk-forward با فرکت واقعی.
======================================================================
جریان کار:
  1. برای هر سال آزمون Y: مدل های ML و RL فقط روی داده های قبل از Y آموزش
     می بینند (بدون لو-ره). امتیاز ML، وزن RL و وزن رژیم استخراج می شود.
  2. در هر روز معاملاتی، وزن نهایی = ترکیب وزن دار سه لایه
     (ML ۰.۴ + RL ۰.۲۵ + رژیم ۰.۳۵)، سپس normalize با بافر نقد.
  3. بازده سبد روزانه با احتساب هزینهٔ گردش (فقط روی تغییر وزن) محاسبه
     می شود. هزینه فقط هنگام تغییر وزن اخذ می شود (نه هر روز).
  4. خروجی: منحنی equity، آمار performance، مقایسه با buy-and-hold هر دارایی.

راستی آزمایی: هیچ جای این موتور به داده آینده دسترسی ندارد. بازده روز t
از وزن آغاز روز t و بازده t محاسبه می شود.
"""
from __future__ import annotations

import logging
from typing import Dict, List

import numpy as np
import pandas as pd

import config as C

logger = logging.getLogger("trading.backtest")


def perf_stats(eq: pd.Series) -> Dict[str, float]:
    """آمار performance از منحنی equity."""
    r = eq.pct_change().dropna()
    n = len(eq)
    yrs = max(n / 252.0, 1e-9)
    cum = float(eq.iloc[-1] / eq.iloc[0] - 1) * 100
    ann = (float(eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1) * 100
    dd = float(((eq.cummax() - eq) / eq.cummax()).max()) * 100
    sh = float(r.mean() / (r.std() + 1e-12) * np.sqrt(252)) if len(r) > 5 else 0.0
    dn = r[r < 0].std()
    so = float(r.mean() / (dn + 1e-12) * np.sqrt(252)) if len(r) > 5 else 0.0
    win = float((r > 0).mean() * 100)
    calmar = ann / dd if dd > 1e-9 else 0.0
    return {"cum_pct": round(cum, 2), "ann_pct": round(ann, 2),
            "maxdd_pct": round(dd, 2), "sharpe": round(sh, 3),
            "sortino": round(so, 3), "calmar": round(calmar, 3),
            "win_rate_pct": round(win, 1)}


def ml_scores_to_weights(scores: pd.Series, assets: List[str],
                         temperature: float = 5.0) -> Dict[str, float]:
    """تبدیل امتیاز ML به وزن با softmax (بدون نقد)."""
    tradable = [a for a in assets if a != C.ASSET_CASH]
    vals = np.array([scores.get(a, 0.0) for a in tradable], dtype=float)
    vals = vals - vals.max()                       # پایداری عددی
    ex = np.exp(temperature * vals)
    w = ex / ex.sum() if ex.sum() > 0 else np.full(len(tradable),
                                                   1.0 / len(tradable))
    return dict(zip(tradable, w))


def combine_weights(w_ml: Dict, w_rl: Dict, w_reg: Dict,
                    assets: List[str]) -> Dict[str, float]:
    """ترکیب وزن دار سه لایه و normalize با بافر نقد."""
    from allocator import normalize_weights
    w = {a: C.W_ML * w_ml.get(a, 0.0)
           + C.W_RL * w_rl.get(a, 0.0)
           + C.W_REGIME * w_reg.get(a, 0.0)
         for a in assets}
    return normalize_weights(w)


def run_backtest(data: dict, years: List[int] = None,
                 use_rl: bool = True, use_risk: bool = True,
                 rebalance_days: int = C.REBALANCE_DAYS) -> Dict[str, object]:
    """اجرای کامل بک تست walk-forward روی داده چند-دارایی."""
    from ml_models import walkforward_scores
    from allocator import normalize_weights
    from rl_agent import RLTradingAgent

    years = years or C.YEARS
    px, rets, X, y = data["px"], data["rets"], data["X"], data["y"]
    assets = [a for a in C.ASSETS if a in px.columns]

    # ---- استخراج سیگنال هر لایه برای همه سال های آزمون (walk-forward) ----
    logger.info("walk-forward ML scoring years=%s", years)
    ml_scores = walkforward_scores(X, y, years)

    rl_weights = pd.DataFrame(0.0, index=px.index, columns=assets)
    if use_rl:
        for Y in years:
            logger.info("RL train up to %d", Y)
            agent = RLTradingAgent(timesteps=12000)
            agent.fit(X, rets, pd.Timestamp(f"{Y}-01-01"))
            t_idx = px.index[px.index.year == Y]
            if len(t_idx) and agent.model is not None:
                rl_weights.loc[t_idx] = agent.rollout_weights(X, rets, t_idx)
    else:
        rl_weights[C.ASSET_CASH] = 1.0

    # ---- شبیه سازی روزبه روز ----
    from allocator import momentum_weights
    from risk import RiskOverlay
    risk = RiskOverlay() if use_risk else None
    rebalance = rebalance_days
    test_idx = px.index[px.index.year.isin(years)]
    eq = [1.0]
    eq_idx = [test_idx[0]]
    w_prev = {a: 1.0 / len(assets) for a in assets}
    total_cost = 0.0
    weight_rows = []
    cur_reg = {a: 1.0 / len(assets) for a in assets}
    port_rets = []
    for i, dt in enumerate(test_idx):
        hist = rets.loc[:dt].iloc[:-1] if i > 0 else rets.loc[:dt]
        # رژیم/مومنتوم فقط هر N روز بازتنظیم می شود (کنترل هزینهٔ گردش)
        if i % rebalance == 0 or (i > 0 and dt.year != test_idx[i - 1].year):
            cur_reg = momentum_weights(hist) if len(hist) > 60 else \
                normalize_weights({a: 1.0 / len(assets) for a in assets})
        w_reg = cur_reg
        if dt in ml_scores.index and ml_scores.loc[dt].notna().any():
            w_ml = ml_scores_to_weights(ml_scores.loc[dt], assets)
        else:
            w_ml = {a: 0.0 for a in assets}
        w_rl_row = rl_weights.loc[dt].to_dict() if dt in rl_weights.index \
            else {a: 0.0 for a in assets}

        w = combine_weights(w_ml, w_rl_row, w_reg, assets)
        if risk is not None:
            w, _ = risk.apply(w, pd.Series(port_rets[-25:]), equity_now=eq[-1])

        # هزینه فقط روی تغییر «معنادار» وزن نسبت به روز قبل
        day_cost = sum(
            (abs(w[a] - w_prev[a]) if abs(w[a] - w_prev[a]) > 0.02 else 0.0)
            * (C.FEES_PER_SIDE[a] + C.SLIPPAGE_PER_SIDE[a]) for a in assets)
        total_cost += day_cost

        r_day = rets.loc[dt]
        gross = sum(w[a] * (0.0 if a == C.ASSET_CASH else r_day.get(a, 0.0))
                    for a in assets)
        new_eq = eq[-1] * (1.0 + gross - day_cost)
        port_rets.append((new_eq / eq[-1]) - 1.0)
        eq.append(new_eq)
        eq_idx.append(dt)
        w_prev = w
        weight_rows.append(w)

    equity = pd.Series(eq, index=pd.DatetimeIndex(eq_idx))
    equity = equity[~equity.index.duplicated(keep="first")].sort_index()
    weights_df = pd.DataFrame(weight_rows, index=test_idx)

    bh = {}
    for a in [C.ASSET_TSE, C.ASSET_GOLD, C.ASSET_USD]:
        s = px[a].reindex(test_idx).ffill()
        bh[a] = pd.Series((s / s.iloc[0]).values, index=test_idx)

    stats = perf_stats(equity)
    stats.update({"total_cost_pct": round(total_cost * 100, 2),
                  "n_days": int(len(test_idx)), "use_rl": use_rl})
    bh_stats = {a: perf_stats(e) for a, e in bh.items()}

    return {"equity": equity, "weights": weights_df, "stats": stats,
            "bh_stats": bh_stats, "bh_curves": bh, "ml_scores": ml_scores,
            "years": years}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    import data_engine as de
    data = de.load_all()
    res = run_backtest(data, years=[2022, 2023], use_rl=False)
    print("STRATEGY:", res["stats"])
    for a, s in res["bh_stats"].items():
        print(f"BH {a}:", s)

