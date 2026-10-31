# Fix corrupted line 640 in src/models/phase16_validate.py
# Replace the broken concatenation with a clean multi-line block.
from pathlib import Path

p = Path('src/models/phase16_validate.py')
s = p.read_text(encoding='utf-8')

# Reconstruct the corrupted line using its exact surrounding text
i = s.find('printed by this run')
assert i != -1, 'anchor not found'

# The corrupted line spans from the start of the L += ... to the end of the for line
# We replace from the 'L += [(' prefix up to the end of the for statement
start = s.rfind('    L += [', 0, i - 10)
end = s.find(']:', i - 10) + 2  # includes the trailing ']:'
print('start', start, 'end', end)
print('before replace:', repr(s[start:start + 120]))

new_line = ('    L += [("", "## 2. Raw record examples (real bytes, printed by this run")]\n'
            '    for sym, day in [("فملی", "20240312"), ("خودرو", "20220315")]:')
s = s[:start] + new_line + s[end:]
p.write_text(s, encoding='utf-8')
print('WRITTEN')
print(repr(s[start:start + 120]))
