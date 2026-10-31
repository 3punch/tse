import io
p = "phase2-audit/src/trading_5m/data_preprocessing.py"
s = io.open(p, encoding="utf-8").read()
lines = s.splitlines(keepends=True)
NL = chr(10)
start = next(i for i, l in enumerate(lines) if l.startswith("def build_common_calendar("))
end = next(i for i, l in enumerate(lines) if l.startswith("def reindex_to_calendar("))
L = []
L.append("def build_common_calendar(stock_dfs: Dict[str, pd.DataFrame]) -> pd.DatetimeIndex:")
L.append("    # Phase 2: intersection of all symbols' bar timestamps (~5749 bars)")
L.append("    common = None")
L.append("    for sym, df in stock_dfs.items():")
L.append('        idx = pd.DatetimeIndex(df["DateTime"].dropna().sort_values().unique())')
L.append("        common = idx if common is None else common.intersection(idx)")
L.append("    common = pd.DatetimeIndex(sorted(common)).tz_localize(None)")
L.append('    logger.info("common calendar: %d bars %s to %s", len(common), common.min(), common.max())')
L.append("    return common")
new_fn = NL.join(L) + NL
lines[start:end] = [new_fn]
io.open(p, "w", encoding="utf-8").write("".join(lines))
print("calendar rebuilt; lines", len(lines))
