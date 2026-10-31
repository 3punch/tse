"""Check #5: Detected ex-dates per symbol using close_ref / close_last_raw ratio."""
import sys
sys.stdout.reconfigure(encoding='utf-8')
import pandas as pd

BASE = 'c:/Users/goatt/OneDrive/Desktop/tse_project/'
sd = pd.read_parquet(BASE + 'data/interim/symbol_days.parquet')
sd['session_date_d'] = sd.session_date.apply(lambda x: x.date() if hasattr(x, 'date') else x)

# adj_factor per day = close_ref / close_last_raw
sd['adj_factor_day'] = sd['close_ref'] / sd['close_last_raw']

print('=' * 70)
print('CHECK #5: Detected ex-dates per symbol (raw and adjusted return)')
print('=' * 70)
sd_sorted = sd.sort_values(['symbol', 'session_date'])
ex_dates = []
for sym, group in sd_sorted.groupby('symbol'):
    group = group.sort_values('session_date')
    prev_af = None
    prev_close_raw = None
    prev_close_ref = None
    for _, row in group.iterrows():
        af = row['adj_factor_day']
        if prev_af is not None and abs(af - prev_af) > 1e-6:
            raw_ret = (row['close_last_raw'] - prev_close_raw) / prev_close_raw if prev_close_raw else None
            adj_ret = (row['close_ref'] - prev_close_ref) / prev_close_ref if prev_close_ref else None
            ex_dates.append({
                'symbol': sym,
                'session_date': row['session_date_d'],
                'prev_close_raw': prev_close_raw,
                'prev_adj_factor': prev_af,
                'close_raw': row['close_last_raw'],
                'adj_factor': af,
                'raw_return': raw_ret,
                'adjusted_return': adj_ret,
            })
        prev_af = af
        prev_close_raw = row['close_last_raw']
        prev_close_ref = row['close_ref']

ex_df = pd.DataFrame(ex_dates)
print(f'Total ex-dates detected (adj_factor changes): {len(ex_df)}')
for _, r in ex_df.iterrows():
    print(f"  {r.symbol} {r.session_date}: prev_close={r.prev_close_raw:.0f} prev_adj={r.prev_adj_factor:.6f} "
          f"close={r.close_raw:.0f} adj={r.adj_factor:.6f} raw_ret={r.raw_return:+.4%} adj_ret={r.adjusted_return:+.4%}")