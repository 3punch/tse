import io
lines = open("src/trading_5m/config_5m.py", encoding="utf-8").read().splitlines(keepends=True)
out = []
for l in lines:
    if "REPO_ROOT = Path(__file__)" in l:
        out.append("REPO_ROOT = Path(r" + chr(34) + "c:/Users/goatt/OneDrive/Desktop/tse_project" + chr(34) + ")" + chr(10))
    elif l.startswith("CS_ZSCORE = True"):
        out.append("CS_ZSCORE = False" + chr(10))
    elif l.startswith("CS_ZSCORE_FEATURES"):
        out.append("CS_ZSCORE_FEATURES = ()" + chr(10))
    elif l.startswith("REGIME_TEMPERATURE = 4.0"):
        out.append("REGIME_TEMPERATURE = None  # Phase 2: no temperature scaling" + chr(10))
    else:
        out.append(l)
open("phase2-audit/src/trading_5m/config_5m.py", "w", encoding="utf-8").writelines(out)
print("written")

