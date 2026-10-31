from pathlib import Path

p = Path('src/models/phase16_validate.py')
s = p.read_text(encoding='utf-8')
i = s.find('## 8. Field semantics')
assert i != -1

block = '''    L += [
        ("", "## 8. Coverage masks (5 masks per cell) + reconstruction spec"),
        ("", "### coverage_masks.json"),
        ("", "| cell | coverage | missing | source_hole | invalid_event | session | stale_sync |"),
        ("", "|---|---|---|---|---|---|---|"),
    ]
    try:
        import json as _json
        _masks = _json.load(open(P16 / "coverage_masks.json", encoding="utf-8"))
        for cell_id in sorted(_masks):
            m = _masks[cell_id]["coverage"]
            L.append(
                (f"| {cell_id} | {m['coverage']} | {m['missing']} | "
                 f"{m['source_hole']} | {m['invalid_event']} | "
                 f"{m['session']} | {m['stale_sync']} |", "")
            )
    except Exception as e:
        L.append(("", f"(no masks file: {e})"))
    L += [
        ("", "### reconstruction_spec.json"),
        ("", "| symbol | day | blocks | rows | events | applied_once | masked_events |"),
        ("", "|---|---|---|---|---|---|---|---|"),
    ]
    for sym in PILOT:
        for day in PILOT_DAYS:
            spec = ctx["reconstruction_spec"]["block_ranges"][
                sym * len(PILOT_DAYS) + PILOT_DAYS.index(day)]
            L.append(
                (f"| {sym} | {day} | {spec['recon_rows']} | {spec['n_events']} | "
                 f"{spec['events_applied_once']} | "
                 f"{spec['masked_invalid_events']} |", "")
            )
    L += [
        ("", ""),
        ("", "## 9. Field semantics (verified against real bytes, not "),
        ("", "inferred from names)"),
'''

s = s[:i] + block + s[i:]
p.write_text(s, encoding='utf-8')
print('inserted block at', i)
