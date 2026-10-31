import io
p = "phase2-audit/src/trading_5m/config_5m.py"
lines = io.open(p, encoding="utf-8").read().splitlines(keepends=True)
# remove dangling Phase-3 CS tuple body (1-based lines 166-173)
del lines[165:173]
io.open(p, "w", encoding="utf-8").write("".join(lines))
print("config tuple cleaned")