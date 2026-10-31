# Append part 5 to the script
content = r"""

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
"""
with open('c:/Users/goatt/OneDrive/Desktop/tse_project/src/models/analyze_nav_arbitrage.py', 'a', encoding='utf-8') as f:
    f.write(content)
print("Part 5 appended successfully")
