# Append part 4 to the script
content = r"""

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
"""
with open('c:/Users/goatt/OneDrive/Desktop/tse_project/src/models/analyze_nav_arbitrage.py', 'a', encoding='utf-8') as f:
    f.write(content)
print("Part 4 appended successfully")
