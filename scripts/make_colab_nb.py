"""Generate a ready-to-run Colab notebook for news-analysis model testing."""
import json
from pathlib import Path

cells = []


def md(s):
    cells.append({"cell_type": "markdown", "metadata": {}, "source": s.splitlines(keepends=True)})


def code(s):
    cells.append({"cell_type": "code", "execution_count": None, "metadata": {},
                  "outputs": [], "source": s.splitlines(keepends=True)})


md("""# تست مدل تحلیل خبر — همراه سرمایه
این نوت‌بوک **همان پرامپت و schema دقیقاً تولیدی** ما را روی نمونه واقعی خبرهای خودمان اجرا میکند و دقت را با خروجی فعلی (`prod_impacts`) و بازده واقعی جلسه بعد (`next_ret`) مقایسه میکند.

**طرز استفاده (۲ دقیقه):**
1. فایلهای `eval_headlines.json` و `config.json` کنار این نوت‌بوک در Colab آپلود کنید (یا Drive را mount کنید).
2. سلول ۱ را اجرا کنید (نصب Ollama / اتصال به مدل).
3. Run All کنید.

پشتیبانی میکند از: (الف) Ollama محلی در Colab با `qwen3.5:4b`، (ب) هر مدل OpenAI-compatible با آدرس و کلید خودتان.""")

code("""# ── سلول ۱: بارگذاری داده و تنظیمات ─────────────────────────────
import json, os, subprocess, time, requests
from pathlib import Path

DATA = Path('/content')
if not (DATA/'eval_headlines.json').exists():
    DATA = Path('.')

rows  = json.loads((DATA/'eval_headlines.json').read_text(encoding='utf-8'))
cfg   = json.loads((DATA/'config.json').read_text(encoding='utf-8'))
ALLOWED = cfg['allowed']
SCHEMA  = cfg['schema']
print(f'{len(rows)} خبر · {len(ALLOWED)} نماد مجاز · {sum(len(r["prod_impacts"]) for r in rows)} اثر فعلی')""")

md("""## ساخت پرامپت دقیقاً مثل تولید""")
code("""def single_prompt(text, allowed):
    return (
        "یک خبر بورسی را بررسی کن. فقط نمادهایی که خبر مستقیماً بر آن‌ها اثر "
        "اقتصادی روشنی دارد وارد impacts کن، حداکثر ۳ نماد.اگر اثر روشنی نیست "
        "impacts را خالی بگذار. reason یک جملهٔ کوتاه و analysis حداکثر یک "
        "جملهٔ کوتاه باشد. فقط JSON برگردان.\\n"
        "نمادهای مجاز (دقیقاً همانطور برگردان): " + "، ".join(allowed) +
        "\\n\\n" + cfg['link_rules'] +
        "\\n\\nخبر: " + str(text).replace("\\n", " ")[:500]
    )

print(single_prompt(rows[0]['text'], ALLOWED)[:700])""")

md("""## اتصال به مدل
**گزینه A — Ollama در خود Colab (توصیهشده برای تست منصفانه همان مدل):**
سلول زیر Ollama را نصب و سرور را بالا میآورد، سپس مدل را بکشید. Colab CPU است؛ `qwen3.5:4b` حدود ۳٫۳GB و هر خبر ~۲۰–۳۰ ثانیه.

**گزینه B — مدل بزرگتر / API:** تابع `ask()` را با SDK دلخواهتان جایگزین کنید.""")
code("""if not subprocess.run(['bash','-lc','command -v ollama'], capture_output=True).stdout:
    subprocess.run(['bash','-lc','curl -fsSL https://ollama.com/install.sh | sh'], check=True)
subprocess.Popen(['bash','-lc','ollama serve >/tmp/ollama.log 2>&1 &'])
time.sleep(3)

MODEL = 'qwen3.5:4b'   # یا هر مدل دیگری که بکشید
# subprocess.run(['ollama','pull',MODEL], check=True)   # یکبار، بسته به اینترنت

def ask(prompt, schema):
    r = requests.post('http://127.0.0.1:11434/api/chat', json={
        'model': MODEL, 'stream': False, 'format': schema, 'think': False,
        'options': {'temperature': 0, 'num_predict': 900},
        'messages': [{'role':'system','content':prompt}]}, timeout=240)
    r.raise_for_status()
    return json.loads((r.json().get('message') or {}).get('content') or '{}')

print('ollama ready:', requests.get('http://127.0.0.1:11434/api/tags', timeout=10).status_code)""")

md("""## اجرا روی نمونه و استخراج impacts""")
code("""def parse(raw, allowed):
    out = []
    for d in (raw.get('results') or []):
        for x in (d.get('impacts') or []):
            s = x.get('symbol'); dr = x.get('direction')
            if s in allowed and dr in ('positive','negative'):
                out.append({'symbol':s,'direction':dr,
                            'confidence':x.get('confidence'),'reason':x.get('reason','')})
    return out

N = 20  # برای تست سریع؛ 104 را بگذارید تا نتیجه معتبر شود
preds = {}
for i, r in enumerate(rows[:N]):
    try:
        preds[r['message_id']] = parse(ask(single_prompt(r['text'], ALLOWED), SCHEMA), set(ALLOWED))
    except Exception as e:
        print('ERR', i, type(e).__name__, str(e)[:120])
    if (i+1) % 5 == 0: print('done', i+1)
print('collected', len(preds))""")

md("""## ارزیابی: جهت درست در برابر بازده واقعی + توافق با مدل فعلی""")
code("""def hit_rate(pred_map):
    hits = misses = 0
    for r in rows:
        by_sym = {x['symbol']: x for x in r['prod_impacts'] if x.get('next_ret') is not None}
        for x in pred_map.get(r['message_id'], []):
            ref = by_sym.get(x['symbol'])
            if not ref or ref['next_ret'] == 0: continue
            actual = 'positive' if ref['next_ret'] > 0 else 'negative'
            if actual == x['direction']: hits += 1
            else: misses += 1
    return hits, misses, (hits/(hits+misses)*100 if hits+misses else 0)

h, m, pct = hit_rate(preds)
print(f'مدل Colab  → جهت درست: {pct:.1f}%  ({h}/{h+m})')
prod_map = {r['message_id']: r['prod_impacts'] for r in rows}
h2, m2, pct2 = hit_rate(prod_map)
print(f'تولید فعلی → جهت درست: {pct2:.1f}%  ({h2}/{h2+m2})')

same = diff = 0
for r in rows[:N]:
    a = {x['symbol'] for x in r['prod_impacts']}
    b = {x['symbol'] for x in preds.get(r['message_id'], [])}
    same += len(a & b); diff += len(a ^ b)
print(f'توافق نماد: {same}/{same+diff} ({same/max(1,same+diff)*100:.1f}%)')""")

nb = {"cells": cells,
      "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                   "language_info": {"name": "python"}},
      "nbformat": 4, "nbformat_minor": 5}
Path('colab/news_analysis_eval.ipynb').write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding='utf-8')
print('wrote', len(cells), 'cells')
