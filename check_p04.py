"""P0.4 post-run verification checks (read-only, no data modification)."""
import sys
sys.stdout.reconfigure(encoding='utf-8')
import pandas as pd
from datetime import date, time, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Asia/Tehran')
BASE = 'c:/Users/goatt/OneDrive/Desktop/tse_project/'

bars = pd.read_parquet(BASE + 'data/interim/bars_5m.parquet')
quar = pd.read_parquet(BASE + 'data/interim/quarantine_bars.parquet')
sd = pd.read_parquet(BASE + 'data/interim/symbol_days.parquet')
sessions = pd.read_parquet(BASE + 'data/interim/sessions.parquet')

# Normalize session_date to date objects for comparison
sd['session_date_d'] = sd.session_date.apply(lambda x: x.date() if hasattr(x, 'date') else x)
bars['session_date_d'] = bars.session_date.apply(lambda x: x.date() if hasattr(x, 'date') else x)
quar['session_date_d'] = quar.session_date.apply(lambda x: x.date() if hasattr(x, 'date') else x) if 'session_date' in quar.columns else None

print('=' * 70)
print('CHECK #1b: Sh-taran 2025-03-08 grid + continuity (re-check detail)')
print('=' * 70)
q = quar[(quar.symbol=='شتران') & (quar.ts_utc.dt.date == pd.Timestamp('2025-03-08').date())].sort_values('ts_utc')
deltas = q.ts_utc.diff().dropna()
print('Unique deltas:', {str(k): v for k, v in deltas.value_counts().items()})
print('All 5-min?', (deltas == pd.Timedelta('5min')).all())
q_tehran = q.copy()
q_tehran['ts_local'] = q_tehran.ts_utc.dt.tz_convert(TZ)
print('Tehran: first=', q_tehran.ts_local.min(), 'last=', q_tehran.ts_local.max())
print('Hour dist:', q_tehran.ts_local.dt.hour.value_counts().sort_index().to_dict())
# Offset from 09:00 Tehran
offsets = (q_tehran.ts_local.dt.hour * 60 + q_tehran.ts_local.dt.minute) - (9*60)
print('Offset from 09:00 Tehran (min):', offsets.value_counts().to_dict())
sd_row = sd[(sd.symbol=='شتران') & (sd.session_date_d == pd.Timestamp('2025-03-08').date())]
print('Sh-taran symbol_days 03-08: n_bars=', sd_row.iloc[0].n_bars, 'tradable=', sd_row.iloc[0].tradable)
print('Prev close (03-05):', sd[(sd.symbol=='شتران') & (sd.session_date_d == pd.Timestamp('2025-03-05').date())].iloc[0].close_last_raw)
print('Next open (03-09):', sd[(sd.symbol=='شتران') & (sd.session_date_d == pd.Timestamp('2025-03-09').date())].iloc[0].open_raw)

print()
print('=' * 70)
print('CHECK #2: Other 4 dates — normal session + lone prints NOT in bars_5m')
print('=' * 70)
for d in ['2025-01-27', '2025-07-01', '2025-07-23', '2025-09-16']:
    d_ts = pd.Timestamp(d).date()
    qd = quar[quar.ts_utc.dt.date == d_ts]
    print(f'\n--- {d} ---')
    print(f'Quarantined rows: {len(qd)}')
    print(qd[['symbol', 'ts_utc', 'open', 'high', 'low', 'close', 'volume', 'value', 'reason']].to_string())
    for sym in qd.symbol.unique():
        srow = sd[(sd.symbol == sym) & (sd.session_date_d == d_ts)]
        if len(srow) > 0:
            row = srow.iloc[0]
            print(f'\n  {sym}: n_bars={row.n_bars}, tradable={row.tradable}, halted={row.halted}, '
                  f'open={row.open_raw}, close={row.close_last_raw}, vwap={row.vwap_day:.2f}')
        sym_bars = bars[(bars.symbol == sym) & (bars.session_date_d == d_ts)]
        if len(sym_bars) > 0:
            for _, qrow in qd[qd.symbol == sym].iterrows():
                lone_ts = qrow.ts_utc
                matches = sym_bars[sym_bars.ts_utc == lone_ts]
                print(f'  Lone print ts={lone_ts}: regular bars on {d}={len(sym_bars)}, bars at lone ts in bars_5m={len(matches)}')

print()
print('=' * 70)
print('CHECK #3: Missing dates + low n_bars symbol-days')
print('=' * 70)
all_dates = pd.date_range('2025-01-01', '2025-12-31', freq='D')
sat_wed = [d.date() for d in all_dates if d.weekday() in (5, 6, 0, 1, 2)]  # as datetime.date
trading_dates = set(sd.session_date_d.unique())
missing = [d for d in sat_wed if d not in trading_dates]
print(f'Sat-Wed calendar dates: {len(sat_wed)}, trading dates in symbol_days: {len(trading_dates)}')
print(f'Sat-Wed dates with NO bars in any symbol: {len(missing)}')
for d in sorted(missing):
    print(f'  {d}')

print()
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