import re
src=open('test_trading_5m.py',encoding='utf-8').read()
print('total tests:', len(re.findall(r'^def test_', src, re.M)))
print('phase3 tests:', [x for x in re.findall(r'^def test_', src, re.M) if 'cs_' in x or 'tem' in x or 'cal' in x])

