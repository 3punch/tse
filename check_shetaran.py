import pandas as pd

bars = pd.read_parquet('c:/Users/goatt/OneDrive/Desktop/tse_project/data/interim/bars_5m.parquet')

# Check Shetaran 2025-03-08
shetaran_0308 = bars[(bars['symbol'] == 'شتران') & (bars['session_date'] == pd.Timestamp('2025-03-08').date())]
print('=== Shetaran 2025-03-08 bars_5m (regular) ===')
print('First ts:', shetaran_0308['ts_utc'].min())
print('Last ts:', shetaran_0308['ts_utc'].max())
print('First close:', shetaran_0308['close'].iloc[0])
print('Last close:', shetaran_0308['close'].iloc[-1])
print('Total volume:', f\"{shetaran_0308['volume'].sum():.0f}\")
print('Total value:', f\"{shetaran_0308['value'].sum():.0f}\")
print('Number of bars:', len(shetaran_0308))
print()

# Check previous session (2025-03-07) and next session (2025-03-10) - from symbol_days, not bars
# The previous trading day for Shetaran is 2025-03-07 (Friday) or 2025-03-06 (Thursday)
# Actually, market is Sat-Wed, so 2025-03-07 is Friday, market closed.
# Previous trading day = 2025-03-06 (Thursday), next = 2025-03-10 (Monday)
for date_str in ['2025-03-06', '2025-03-10']:
    prev_next = bars[(bars['symbol'] == 'شتران') & (bars['session_date'] == pd.Timestamp(date_str).date())]
    if len(prev_next):
        print(f'=== Shetaran {date_str} (regular) ===')
        print('First ts:', prev_next['ts_utc'].min())
        print('Last ts:', prev_next['ts_utc'].max())
        print('First close:', prev_next['close'].iloc[0])
        print('Last close:', prev_next['close'].iloc[-1])
        print('Total volume:', f"{prev_next['volume'].sum():.0f}")
        print('Total value:', f"{prev_next['value'].sum():.0f}")
        print('Number of bars:', len(prev_next))
        print()

# Also check 2025-03-08's regular session from symbol_days
# The symbol_days shows n_bars=79 for Shetaran 2025-03-08
# This is a mix of regular and evening (quarantined) bars
# Let's check the ts_utc values
print('=== Shetaran 2025-03-08 all ts_utc (sorted) ===')
all_0308 = bars[(bars['symbol'] == 'شتران') & (bars['session_date'] == pd.Timestamp('2025-03-08').date())].sort_values('ts_utc')
print('First 5 ts_utc:', all_0308['ts_utc'].head(5).tolist())
print('Last 5 ts_utc:', all_0308['ts_utc'].tail(5).tolist())
print('Total ts_utc values:', all_0308['ts_utc'].tolist())
print()

# Check the quarantine file
q = pd.read_parquet('c:/Users/goatt/OneDrive/Desktop/tse_project/data/interim/quarantine_bars.parquet')
shetaran_q = q[q['symbol'] == 'شتران'].sort_values('ts_utc')
print('=== Shetaran quarantine bars ===')
for _, row in shetaran_q.iterrows():
    print(' ', row['ts_utc'], 'close=', row['close'], 'price=', row['close'])

# Check gaps between consecutive bars
print()
print('=== Time gaps between consecutive quarantined bars ===')
gaps = shetaran_q['ts_utc'].diff().dropna()
print(gaps.value_counts().sort_index())

# Check if the timestamps form a regular grid
print()
print('=== Regular grid check ===')
# Expected 5-minute grid: 09:00 + 5m = 09:05, 09:10, ...
from datetime import timedelta
base = pd.Timestamp('2025-03-08 09:00', tz='Asia/Tehran')
actual = pd.to_datetime(shetaran_q['ts_utc']).tz_convert('Asia/Tehran')
# Check if all timestamps match base + n*5min
expected = [base + timedelta(minutes=5*i) for i in range(len(shetaran_q))]
actual_list = [pd.Timestamp(t) for t in actual]
print('Expected grid:', expected[0], '...', expected[-1])
print('Actual:', actual_list[0], '...', actual_list[-1])
print('Match:', expected == actual_list)
