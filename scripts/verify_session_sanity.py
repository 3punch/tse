"""Ad-hoc G13 verification for the bars timezone decision (P0.4 step 1 follow-up).

Owner decision: raw `ts` in merged_stock_news_5m.parquet is Asia/Tehran.
Before running `make data` we must confirm:

  (a) bars with volume > 0 fall only on Sat-Wed;
  (b) rows outside [pre-open 08:45, TAL end 13:00] Tehran, split into
      volume > 0 (=> STOP and ask the human) and zero volume (droppable
      with a logged count in the audit).

The 13:00 bound follows BLUEPRINT.md section 6 (TAL 12:45-13:00).
"""

from __future__ import annotations

from datetime import time
from zoneinfo import ZoneInfo

import pandas as pd

TZ = ZoneInfo("Asia/Tehran")
PREOPEN = time(8, 45)
CLOSE = time(12, 30)
TALEND = time(13, 0)

df = pd.read_parquet("merged_stock_news_5m.parquet",
                     columns=["ts", "symbol", "Volume"])
ts_local = df["ts"].dt.tz_localize(TZ)
weekday = ts_local.dt.weekday  # Mon=0 .. Thu=3, Fri=4, Sat=5, Sun=6
vol = df["Volume"] > 0
tod = ts_local.dt.time

print("=== (a) volume>0 bars by Tehran weekday ===")
by_wd = df[vol].groupby(weekday[vol]).size()
names = {0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri", 5: "Sat", 6: "Sun"}
print({names[int(k)]: int(v) for k, v in by_wd.items()})
thufri = vol & weekday.isin([3, 4])
n_thufri = int(thufri.sum())
print(f"volume>0 on Thu/Fri: {n_thufri}")
if n_thufri:
    print(df[thufri].assign(ts_local=ts_local[thufri]).head(10).to_string())

print("\n=== (b) rows outside [08:45, 13:00] Tehran ===")
before = tod < PREOPEN
after = tod > TALEND
tal_band = (tod > CLOSE) & ~after  # (12:30, 13:00] presumed TAL prints
rows = [
    ("before preopen (<08:45)", before),
    ("after TAL end (>13:00)", after),
    ("TAL band (12:30,13:00]", tal_band),
]
stop = False
for label, mask in rows:
    n = int(mask.sum())
    nv = int((mask & vol).sum())
    print(f"{label}: rows={n:,}  volume>0={nv:,}  zero_volume={n - nv:,}")
    if label != "TAL band (12:30,13:00]" and nv > 0:
        stop = True

if stop:
    bad = df[(vol & (before | after)) | thufri]
    print("\nEXAMPLES of volume>0 violations:")
    print(bad.assign(ts_local=ts_local[bad.index])
          [["ts_local", "symbol", "Volume"]].head(20).to_string())
    print("\nRESULT: STOP - volume>0 rows outside the session; ask the human.")
else:
    droppable = int(((before | after) & ~vol).sum())
    print(f"\nzero-volume rows outside the envelope (droppable): {droppable:,}")
    print("RESULT: CLEAN - safe to proceed with `make data`.")
