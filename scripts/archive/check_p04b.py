"""Focused verification: are quarantined bars excluded from bars_5m?"""
import sys
sys.stdout.reconfigure(encoding='utf-8')
import pandas as pd

BASE = 'c:/Users/goatt/OneDrive/Desktop/tse_project/'
bars = pd.read_parquet(BASE + 'data/interim/bars_5m.parquet')
quar = pd.read_parquet(BASE + 'data/interim/quarantine_bars.parquet')

print('bars_5m shape:', bars.shape)
print('quarantine shape:', quar.shape)
print()

# Check: for each quarantined bar, does (symbol, ts_utc) exist in bars_5m?
dups = 0
for _, qrow in quar.iterrows():
    match = bars[(bars.symbol == qrow.symbol) & (bars.ts_utc == qrow.ts_utc)]
    if len(match) > 0:
        dups += 1
        print(f'DUPLICATE: {qrow.symbol} {qrow.ts_utc} reason={qrow.reason} '
              f'close={qrow.close} vol={qrow.volume}')
        if len(match) > 1:
            print(f'  -> {len(match)} matching rows in bars_5m')
            print(match[['ts_utc', 'open', 'high', 'low', 'close', 'volume', 'session_date']].to_string())

print(f'\nTotal quarantined bars also found in bars_5m: {dups} / {len(quar)}')

# Also check: does bars_5m contain any bars outside session hours?
from zoneinfo import ZoneInfo
TZ = ZoneInfo('Asia/Tehran')
bars_tehran = bars.copy()
bars_tehran['ts_local'] = bars_tehran.ts_utc.dt.tz_convert(TZ)
outside = bars_tehran[(bars_tehran.ts_local.dt.hour < 9) | (bars_tehran.ts_local.dt.hour >= 13)]
print(f'\nBars in bars_5m outside 09:00-13:00 Tehran: {len(outside)}')
if len(outside) > 0:
    print(outside[['symbol', 'ts_utc', 'ts_local', 'close', 'volume']].head(20).to_string())