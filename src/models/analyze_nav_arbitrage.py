#!/usr/bin/env python3
"""
ETF premium/discount mean-reversion analysis with a cost check.

Question answered: when a gold ETF trades at a discount to its NAV (or to
the gold price), does the discount close by MORE than round-trip costs,
often enough to matter, and does a long-only trade on it beat random timing?

Inputs (CSV, daily):
  --etf  : date, close [, open]          traded ETF price (e.g. Ayar)
  --ref  : date, <ref-col>               TSETMC estimated NAV, or a gold proxy
Run with --synthetic to self-test the pipeline on generated data.

Dates must be parseable by pandas (convert Jalali -> Gregorian first).
"""
import argparse
import numpy as np
import pandas as pd


# ----------------------------------------------------------------- loading
def load_csv(path, date_col, cols):
    df = pd.read_csv(path)
    df[date_col] = pd.to_datetime(df[date_col])
    df = df.sort_values(date_col).drop_duplicates(date_col).set_index(date_col)
    return df[cols].astype(float)


def build_premium(etf, ref, kind, ref_lag, scale_window):
    """etf: columns close[, open]; ref: one column 'ref'. Returns df with premium.

    kind='nav'  : premium = close / nav - 1
    kind='gold' : no exact NAV, so fair value = proxy * trailing-median ratio
                  (shifted 1 day, so no look-ahead). The premium is then the
                  deviation from the recent price/proxy ratio, a weaker measure.
    ref_lag     : trading days of delay before the reference is usable.
                  Use >=1 unless you are sure NAV for day t is known at close t.
    """
    df = etf.join(ref, how="inner")
    df["ref_raw"] = df["ref"]
    df["ref"] = df["ref"].shift(ref_lag)
    if kind == "nav":
        fair = df["ref"]
    else:
        ratio = df["close"] / df["ref"]
        scale = ratio.rolling(scale_window, min_periods=scale_window // 2).median().shift(1)
        fair = df["ref"] * scale
    df["premium"] = df["close"] / fair - 1.0
    return df.dropna(subset=["close", "premium"])


# ------------------------------------------------------------- descriptives
def describe_premium(p, cost):
    dp = p.diff().dropna()
    lag = p.shift(1).dropna()
    lag, dp = lag.align(dp, join="inner")
    slope, _ = np.polyfit(lag.values, dp.values, 1)  # dp = slope * p_{t-1} + c
    phi = 1.0 + slope
    half_life = -np.log(2) / np.log(phi) if 0 < phi < 1 else np.inf
    q = p.quantile([0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99])
    return {
        "n_days": len(p),
        "mean": p.mean(),
        "std": p.std(),
        "q01": q[0.01], "q05": q[0.05], "q50": q[0.5], "q95": q[0.95], "q99": q[0.99],
        "ar1_phi": phi,
        "half_life_days": half_life,
        "share_days_discount_gt_cost": (p < -cost).mean(),
        "share_days_premium_gt_cost": (p > cost).mean(),
    }


def convergence_table(df, thresholds, horizons, cost):
    pv = df["premium"].values
    px = df["close"].values
    ref = df["ref_raw"].values
    n = len(pv)
    rows = []
    for thr in thresholds:
        idx = np.where(pv < -thr)[0]
        for h in horizons:
            events, last = [], -10**9
            for i in idx:
                if i - last > h and i + 1 + h < n:
                    events.append(i)
                    last = i
            if len(events) < 3:
                continue
            gain = np.array([(px[i + 1 + h] / px[i + 1]) / (ref[i + 1 + h] / ref[i + 1]) - 1
                             for i in events])
            se = gain.std(ddof=1) / np.sqrt(len(gain))
            rows.append({
                "entry_discount": thr, "horizon_d": h, "n_events": len(events),
                "mean_gain": gain.mean(), "median_gain": np.median(gain),
                "hit_rate_gt_cost": (gain > cost).mean(),
                "net_after_cost": gain.mean() - cost,
                "t_stat_net": (gain.mean() - cost) / se if se > 0 else np.nan,
            })
    return pd.DataFrame(rows)


def _fill_prices(df):
    return (df["open"] if "open" in df.columns else df["close"]).values


def backtest(df, entry, exit_, max_hold, buy_cost, sell_cost):
    px = _fill_prices(df)
    prem = df["premium"].values
    ref = df["ref_raw"].values
    trades, pos, ei = [], False, None
    for i in range(len(df) - 1):
        if not pos and prem[i] < -entry:
            pos, ei = True, i + 1
        elif pos and (prem[i] >= -exit_ or (i + 1 - ei) >= max_hold):
            xi = i + 1
            gross = px[xi] / px[ei] - 1
            net = px[xi] * (1 - sell_cost) / (px[ei] * (1 + buy_cost)) - 1
            trades.append({
                "entry_date": df.index[ei], "exit_date": df.index[xi],
                "hold_days": xi - ei, "entry_premium": prem[ei],
                "gross": gross, "net": net,
                "ref_move": ref[xi] / ref[ei] - 1,
            })
            pos = False
    t = pd.DataFrame(trades)
    if not t.empty:
        t["convergence_part"] = (1 + t["gross"]) / (1 + t["ref_move"]) - 1
    return t


def random_timing_baseline(df, trades, buy_cost, sell_cost, n_perm=2000, seed=0):
    px = _fill_prices(df)
    rng = np.random.default_rng(seed)
    d = trades["hold_days"].values
    hi = len(px) - d.max() - 1
    means = np.empty(n_perm)
    for k in range(n_perm):
        s = rng.integers(0, hi, size=len(d))
        e = s + d
        r = px[e] * (1 - sell_cost) / (px[s] * (1 + buy_cost)) - 1
        means[k] = r.mean()
    return means


def summarize_trades(t, df, baseline_means):
    if t.empty:
        return {"n_trades": 0}
    comp = float(np.prod(1 + t["net"]) - 1)
    px = _fill_prices(df)
    bh = px[-1] / px[0] - 1
    return {
        "n_trades": len(t),
        "avg_hold_days": t["hold_days"].mean(),
        "time_in_market": t["hold_days"].sum() / len(df),
        "mean_net_per_trade": t["net"].mean(),
        "hit_rate_net": (t["net"] > 0).mean(),
        "mean_gross": t["gross"].mean(),
        "mean_ref_move_part": t["ref_move"].mean(),
        "mean_convergence_part": t["convergence_part"].mean(),
        "compounded_net": comp,
        "buy_and_hold_etf": bh,
        "random_timing_mean_net": baseline_means.mean(),
        "p_value_vs_random": (baseline_means >= t["net"].mean()).mean(),
    }


def entry_sweep(df, entries, exit_, max_hold, buy_cost, sell_cost):
    rows = []
    for e in entries:
        t = backtest(df, e, exit_, max_hold, buy_cost, sell_cost)
        if len(t) < 5:
            continue
        base = random_timing_baseline(df, t, buy_cost, sell_cost, n_perm=500)
        rows.append({"entry_discount": e, "n_trades": len(t),
                     "avg_hold_d": round(t["hold_days"].mean(), 1),
                     "mean_net": t["net"].mean(), "hit_rate": (t["net"] > 0).mean(),
                     "convergence_part": t["convergence_part"].mean(),
                     "p_vs_random": (base >= t["net"].mean()).mean()})
    return pd.DataFrame(rows)


def make_synthetic(n=1500, phi=0.9, sigma=0.008, seed=1):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2019-01-01", periods=n)
    nav = 100 * np.exp(np.cumsum(rng.normal(0.0008, 0.012, n)))
    prem = np.zeros(n)
    for t in range(1, n):
        prem[t] = phi * prem[t - 1] + rng.normal(0, sigma)
    close = nav * (1 + prem)
    opn = close * (1 + rng.normal(0, 0.001, n))
    etf = pd.DataFrame({"close": close, "open": opn}, index=dates)
    ref = pd.DataFrame({"ref": nav}, index=dates)
    return etf, ref


def pct(x):
    return f"{x:.2%}" if isinstance(x, (float, np.floating)) and np.isfinite(x) else str(x)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--etf"); ap.add_argument("--ref")
    ap.add_argument("--ref-kind", choices=["nav", "gold"], default="nav")
    ap.add_argument("--date-col", default="date")
    ap.add_argument("--close-col", default="close")
    ap.add_argument("--open-col", default=None, help="optional; used for next-day fills")
    ap.add_argument("--ref-col", default="nav")
    ap.add_argument("--ref-lag", type=int, default=1, help="days of delay before ref is usable")
    ap.add_argument("--scale-window", type=int, default=120)
    ap.add_argument("--buy-cost", type=float, default=0.0050)
    ap.add_argument("--sell-cost", type=float, default=0.0070)
    ap.add_argument("--entry", type=float, default=0.010)
    ap.add_argument("--exit", type=float, default=0.0)
    ap.add_argument("--max-hold", type=int, default=20)
    ap.add_argument("--outdir", default=".")
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--synthetic-sigma", type=float, default=0.008)
    a = ap.parse_args()

    if a.synthetic:
        etf, ref = make_synthetic(sigma=a.synthetic_sigma)
    else:
        if not (a.etf and a.ref):
            ap.error("--etf and --ref are required unless --synthetic")
        cols = [a.close_col] + ([a.open_col] if a.open_col else [])
        etf = load_csv(a.etf, a.date_col, cols).rename(
            columns={a.close_col: "close", a.open_col: "open"} if a.open_col else {a.close_col: "close"})
        ref = load_csv(a.ref, a.date_col, [a.ref_col]).rename(columns={a.ref_col: "ref"})

    cost = a.buy_cost + a.sell_cost
    df = build_premium(etf, ref, a.ref_kind, a.ref_lag, a.scale_window)
    p = df["premium"]

    print(f"\nRound-trip cost assumed: {cost:.2%}  (ref-lag={a.ref_lag}d, kind={a.ref_kind})")
    print("\n== Premium/discount distribution ==")
    for k, v in describe_premium(p, cost).items():
        print(f"  {k:32s} {v:.4f}" if isinstance(v, (float, np.floating)) else f"  {k:32s} {v}")

    print("\n== Gold-neutral convergence after a discount (tradable prices, non-overlapping events) ==")
    ct = convergence_table(df, [0.005, 0.01, 0.015, 0.02, 0.03], [3, 5, 10, 20], cost)
    if ct.empty:
        print("  not enough events")
    else:
        show = ct.copy()
        for c in ["entry_discount", "mean_gain", "median_gain", "hit_rate_gt_cost", "net_after_cost"]:
            show[c] = show[c].map(pct)
        show["t_stat_net"] = show["t_stat_net"].round(2)
        print(show.to_string(index=False))
    ct.to_csv(f"{a.outdir}/convergence_table.csv", index=False)

    print("\n== Long-only rule backtest (costs included) ==")
    tr = backtest(df, a.entry, a.exit, a.max_hold, a.buy_cost, a.sell_cost)
    if tr.empty:
        print("  no trades")
        return
    base = random_timing_baseline(df, tr, a.buy_cost, a.sell_cost)
    s = summarize_trades(tr, df, base)
    for k, v in s.items():
        if isinstance(v, (float, np.floating)) and k not in ('avg_hold_days', 'p_value_vs_random'):
            print(f"  {k:28s} {round(v, 3)}")
        else:
            print(f"  {k:28s} {v}")
    tr.to_csv(f"{a.outdir}/trades.csv", index=False)

    print("\n== Entry-threshold sweep (same exit rule) ==")
    sw = entry_sweep(df, [0.01, 0.015, 0.02, 0.03], a.exit, a.max_hold, a.buy_cost, a.sell_cost)
    if sw.empty:
        print("  too few trades at these thresholds")
    else:
        for c in ["entry_discount", "mean_net", "hit_rate", "convergence_part"]:
            sw[c] = sw[c].map(pct)
        print(sw.to_string(index=False))
        print("  (you tried several thresholds: treat the best row with suspicion; it is a multiple-testing pick)")

    print("\nHow to read this:")
    print("  - Real structural edge = net_after_cost > 0 with t_stat_net > ~2, in MANY events,")
    print("    and mean_convergence_part > cost, not just mean_ref_move_part (that is just gold drift).")
    print("    The convergence table is gold-neutral (an upper bound); the backtest is the realistic long-only number.")
    print("  - p_value_vs_random should be small (<0.05); otherwise timing adds nothing.")
    print("  - Re-run with --ref-lag 0/1/2 and different date ranges; fragile results are not edges.")


if __name__ == "__main__":
    main()
