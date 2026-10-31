# Fix the duplicated/mangled section (lines 830-867) in
# src/models/phase16_validate.py: replace it with a clean masks + section 8-9.
from pathlib import Path

p = Path('src/models/phase16_validate.py')
lines = p.read_text(encoding='utf-8').splitlines(keepends=True)

# lines are 1-based here; want indices 829..866  (0-based) -> remove them
# but first find the clean insertion point: after line 828 '    L += ['
# and keep the block from 831..865 which is already correct.
# Remove lines 830 (dup L+= [), 866-867 (dup ## 8), keep 831..865.
out = []
skip = {830, 866, 867}
for idx, line in enumerate(lines, start=1):
    if idx in skip:
        continue
    out.append(line)

# Now insert the clean section 8 block right after the existing
# '    L += [' at line 829 (which is now at out index 828)
anchor = '    L += [\n'
# find the FIRST '    L += [' after index 820
pos = None
for i in range(820, len(out)):
    if out[i].strip() == 'L += [' and not out[i].startswith('    L += ['):
        # 8-space indent
        if out[i].startswith('        L += ['):
            pos = i
            break
print('anchor pos', pos)
if pos is not None:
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
    out.insert(pos, block)
    p.write_text(''.join(out), encoding='utf-8')
    print('WRITTEN', len(out))
else:
    print('NO ANCHOR FOUND')
