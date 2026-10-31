import sys
sys.path.insert(0, "phase2-audit/src")
import data_preprocessing as dp
data = dp.load_all()
cal = dp.build_common_calendar(data["px"])
print("cal bars", len(cal))
print("first", cal[0])
print("last", cal[-1])
print("n_symbols", data["meta"]["n_symbols"])
print("ret nan", data["ret"].isna().sum().sum())
