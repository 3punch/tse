"""Does the live momentum baseline actually make money? Vectorised test with costs.

This exists because the paper engine is now trading real money (fake) on a
momentum rule, and nobody had asked whether that rule has any edge on TSE. The
research's answer for every other signal was "nothing beat gold", so the prior
should be that this one does not either.

Method, matching the live engine and the research where they overlap:
  * score      = 5-session relative return rank (75%) + above-mean flag rank (25%)
  * entry      = single best name, only if its score clears the 90th percentile
  * execution  = next session's OPEN, as m5_engine does
  * exit       = after HOLD sessions, at the next open
  * cost       = 1.25% round trip, charged on entry
  * benchmarks = equal-weight universe, and mesghal gold (the thing to beat)

Written with plain pandas on purpose. vectorbt / Qlib / NautilusTrader all exist
and are installable from the mirror, but each pulls numba or a data-format
migration, and none of them knows TSE microstructure. The comparison that
matters here is against gold, not against a framework.

    python scripts/backtest_momentum.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
COST_RT = 0.0125
LOOKBACK = 5
HOLD = 3
QUANTILE = 0.90
TRADING_DAYS = 240


def load_panel() -> tuple[pd.DataFrame, pd.DataFrame]:
    p = pd.read_parquet(ROOT / "data/processed/panel_v2.parquet",
                        columns=["session_date", "symbol", "open", "close"])
    p["session_date"] = pd.to_datetime(p["session_date"])
    close = p.pivot(index="session_date", columns="symbol", values="close").sort_index()
    open_ = p.pivot(index="session_date", columns="symbol", values="open").sort_index()
    return close, open_


def load_gold() -> pd.Series:
    g = pd.read_parquet(ROOT / "data/raw/tgju/mesghal.parquet", columns=["close"])
    g.index = pd.to_datetime(g.index)
    return g["close"].sort_index()


def scores(close: pd.DataFrame) -> pd.DataFrame:
    """Cross-sectional rank of the model's OUT-OF-SAMPLE probability.

    Uses data/processed/oos_proba_h3.parquet: every value there was produced by a
    fold that never trained on that session, so this is a genuine out-of-sample
    test. Recomputing features live and scoring in-sample would be meaningless.
    """
    oos = pd.read_parquet(ROOT / "data/processed/oos_proba_h3.parquet")
    oos["session_date"] = pd.to_datetime(oos["session_date"])
    wide = oos.pivot_table(index="session_date", columns="symbol",
                           values="proba", aggfunc="last")
    wide = wide.reindex(close.index)
    return wide.rank(axis=1, pct=True)


def run(close: pd.DataFrame, open_: pd.DataFrame) -> dict:
    sc = scores(close)
    thr = sc.quantile(QUANTILE, axis=1)
    dates = close.index
    equity, trades = 1.0, []
    pos, held, entry_px = None, 0, None
    curve = []

    for i in range(LOOKBACK + 1, len(dates) - 1):
        d, nd = dates[i], dates[i + 1]

        # exit: at the next open after HOLD sessions
        if pos is not None and held >= HOLD:
            px = open_.at[nd, pos] if pos in open_.columns else np.nan
            if np.isfinite(px) and np.isfinite(entry_px) and entry_px > 0:
                gross = px / entry_px
                equity *= gross * (1 - COST_RT)
                trades.append({"entry": d, "symbol": pos, "ret": gross * (1 - COST_RT) - 1})
            pos, held, entry_px = None, 0, None

        # entry: next open, only when flat and the top score clears the cut
        if pos is None and d in sc.index and d in thr.index:
            row = sc.loc[d].dropna()
            if len(row) and row.max() >= thr.loc[d]:
                cand = row.idxmax()
                px = open_.at[nd, cand] if cand in open_.columns else np.nan
                if np.isfinite(px) and px > 0:
                    pos, entry_px, held = cand, px, 0
        elif pos is not None:
            held += 1

        curve.append((d, equity))

    eq = pd.Series(dict(curve))
    return {"equity": eq, "trades": pd.DataFrame(trades)}


def stats(eq: pd.Series, label: str) -> dict:
    r = eq.pct_change().dropna()
    years = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-9)
    total = eq.iloc[-1] / eq.iloc[0] - 1
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1
    vol = r.std() * np.sqrt(TRADING_DAYS)
    sharpe = (r.mean() * TRADING_DAYS) / vol if vol > 0 else np.nan
    dd = (eq / eq.cummax() - 1).min()
    return {"label": label, "total": total, "cagr": cagr, "vol": vol,
            "sharpe": sharpe, "maxdd": dd, "years": years}


def main() -> None:
    close, open_ = load_panel()
    gold = load_gold()

    res = run(close, open_)
    eq = res["equity"]
    ew = (close.pct_change().mean(axis=1).fillna(0) + 1).cumprod()
    ew = ew.reindex(eq.index).ffill()
    g = gold.reindex(eq.index).ffill()
    g = g / g.iloc[0]

    rows = [stats(eq, "h3 Top-1"),
            stats(ew, "equal-weight universe"),
            stats(g, "gold (mesghal)")]
    print(f"period: {eq.index[0].date()} -> {eq.index[-1].date()}\n")
    print(f"{'strategy':24s}{'total':>12s}{'CAGR':>9s}{'vol':>8s}{'Sharpe':>8s}{'maxDD':>9s}")
    for s in rows:
        print(f"{s['label']:24s}{s['total']:>11.1%}{s['cagr']:>9.1%}"
              f"{s['vol']:>8.1%}{s['sharpe']:>8.2f}{s['maxdd']:>9.1%}")

    tr = res["trades"]
    if len(tr):
        print(f"\ntrades: {len(tr)}  win rate {100 * (tr.ret > 0).mean():.1f}%  "
              f"avg {tr.ret.mean():+.2%}  median {tr.ret.median():+.2%}")
        print(f"best {tr.ret.max():+.1%}  worst {tr.ret.min():+.1%}")
        print(f"trades/year {len(tr) / rows[0]['years']:.1f}")
    else:
        print("\nno trades generated")

    print(f"\nverdict: h3 {'BEATS' if rows[0]['cagr'] > rows[2]['cagr'] else 'LOSES TO'} gold "
          f"({rows[0]['cagr']:+.1%} vs {rows[2]['cagr']:+.1%} CAGR)")


if __name__ == "__main__":
    main()
