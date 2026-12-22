#!/usr/bin/env python3
"""Generate the project progress report."""
# Read content from parts
p1 = open('part1_content.txt', 'r', encoding='utf-8').read()
p2 = open('part2_content.txt', 'r', encoding='utf-8').read()
p3 = open('part3_content.txt', 'r', encoding='utf-8').read()

full = p1 + p2 + p3
with open('PROJECT_PROGRESS_REPORT.txt', 'w', encoding='utf-8') as f:
    f.write(full)
print(f"Report written: {len(full)} chars")
