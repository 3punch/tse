# Append part 2 to the script
content = r"""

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
"""
with open('c:/Users/goatt/OneDrive/Desktop/tse_project/src/models/analyze_nav_arbitrage.py', 'a', encoding='utf-8') as f:
    f.write(content)
print("Part 2 appended successfully")
