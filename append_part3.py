# Append part 3 to the script
content = r"""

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
"""
with open('c:/Users/goatt/OneDrive/Desktop/tse_project/src/models/analyze_nav_arbitrage.py', 'a', encoding='utf-8') as f:
    f.write(content)
print("Part 3 appended successfully")
