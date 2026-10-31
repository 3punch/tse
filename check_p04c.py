"""Checks #3 and #5: Missing dates + low n_bars + ex-dates."""
import sys
sys.stdout.reconfigure(encoding='utf-8')
import pandas as pd
from datetime import date

BASE = 'c:/Users/goatt/OneDrive/Desktop/tse_project/'
sd = pd.read_parquet(BASE + 'data/interim/symbol_days.parquet')
sd['session_date_d'] = sd.session_date.apply(lambda x: x.date() if hasattr(x, 'date') else x)

print('=' * 70)
print('CHECK #3a: Missing Sat-Wed dates (calendar vs symbol_days)')
print('=' * 70)
all_dates = pd.date_range('2025-01-01', '2025-12-31', freq='D')
sat_wed = set(d.date() for d in all_dates if d.weekday() in (5, 6, 0, 1, 2))
trading_dates = set(sd.session_date_d.unique())
missing = sorted(sat_wed - trading_dates)
print(f'Sat-Wed calendar dates: {len(sat_wed)}, trading dates in symbol_days: {len(trading_dates)}')
print(f'Sat-Wed dates with NO bars: {len(missing)}')
for d in missing:
    print(f'  {d}')

print()
print('=' * 70)
print('CHECK #3b: Low n_bars symbol-days (< 50% of day expected)')
print('=' * 70)
day_expected = sd.groupby('session_date_d')['n_bars'].max()
low_bars = []
for _, row in sd.iterrows():
    exp = day_expected.get(row.session_date_d, 0)
    if exp > 0 and row.n_bars < 0.5 * exp:
        low_bars.append((row.symbol, row.session_date_d, row.n_bars, exp))
print(f'Symbol-days with n_bars < 50% of day expected: {len(low_bars)}')
for sym, d, nb, exp in sorted(low_bars, key=lambda x: (x[1], x[0])):
    print(f'  {sym} {d}: n_bars={nb}, expected~{exp}')

print()
print('=' * 70)
print('CHECK #5: Detected ex-dates per symbol (raw and adjusted return)')
print('=' * 70)
sd_sorted = sd.sort_values(['symbol', 'session_date'])
ex_dates = []
for sym, group in sd_sorted.groupby('symbol'):
    group = group.sort_values('session_date')
    prev_adj = None
    prev_close = None
    for _, row in group.iterrows():
        af = row['adj_factor']
        if prev_adj is not None and af != prev_adj:
            raw_ret = (row['close_last_raw'] - prev_close) / prev_close if prev_close else None
            adj_ret = (row['close_last_raw'] * af - prev_close * prev_adj) / (prev_close * prev_adj) if prev_close else None
            ex_dates.append({
                'symbol': sym,
                'session_date': row['session_date_d'],
                'prev_close_raw': prev_close,
                'prev_adj_factor': prev_adj,
                'close_raw': row['close_last_raw'],
                'adj_factor': af,
                'raw_return': raw_ret,
                'adjusted_return': adj_ret,
            })
        prev_adj = af
        prev_close = row['close_last_raw']
ex_df = pd.DataFrame(ex_dates)
print(f'Total ex-dates detected: {len(ex_df)}')
for _, r in ex_df.iterrows():
    print(f"  {r.symbol} {r.session_date}: prev_close={r.prev_close_raw:.0f} prev_adj={r.prev_adj_factor:.6f} "
          f"close={r.close_raw:.0f} adj={r.adj_factor:.6f} raw_ret={r.raw_return:+.4%} adj_ret={r.adjusted_return:+.4%}")