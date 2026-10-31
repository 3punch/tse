import io
p = "phase2-audit/src/trading_5m/test_trading_5m.py"
lines = io.open(p, encoding="utf-8").read().splitlines(keepends=True)
print("before", len(lines))
del lines[607:702]
io.open(p, "w", encoding="utf-8").write("".join(lines))
print("after", len(lines))