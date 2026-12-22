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
این نوت‌بوک **همان پرامپت و schema دقیقاً تولیدی** ما را روی نمونهٔ بزرگ‌شدهٔ خبرهای واقعی (`eval_headlines.json` — ۲۴۰+ تیتر واقعی) اجرا میکند و دقت را با خروجی فعلی (`prod_impacts`)، **بازده واقعی جلسه بعد (`next_ret`)** و **چند خط مبنای ساده (همیشه مثبت، کلاس غالب، لغت‌نامه کلیدواژه)** مقایسه میکند.""")

code("""# ── سلول ۱: بارگذاری داده و تنظیمات ─────────────────────────────
import json, math, os, subprocess, time, requests
from pathlib import Path

DATA = Path('/content')
if not (DATA/'eval_headlines.json').exists():
    DATA = Path('.')

rows  = json.loads((DATA/'eval_headlines.json').read_text(encoding='utf-8'))
cfg   = json.loads((DATA/'config.json').read_text(encoding='utf-8'))
ALLOWED = cfg['allowed']
SCHEMA  = cfg['schema']
n_targets = sum(len(r.get('eval_targets') or r.get('prod_impacts') or []) for r in rows)
print(f'{len(rows)} خبر · {len(ALLOWED)} نماد مجاز · {n_targets} هدف دارای بازده واقعی')""")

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

N = len(rows)  # پیش‌فرض روی تمام تیترهای واقعی موجود برای توان آماری بالاتر
preds = {}
for i, r in enumerate(rows[:N]):
    try:
        preds[r['message_id']] = parse(ask(single_prompt(r['text'], ALLOWED), SCHEMA), set(ALLOWED))
    except Exception as e:
        print('ERR', i, type(e).__name__, str(e)[:120])
    if (i+1) % 10 == 0: print('done', i+1)
print('collected', len(preds))""")

md("""## ارزیابی: مدل در برابر خط‌مبناهای ساده (Always-Positive / Majority / Lexicon) + بازده واقعی""")
code("""def wilson_ci(k, n, z=1.96):
    if n == 0: return 0.0, 0.0
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = (z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)) / denom
    return max(0.0, (center - half) * 100), min(100.0, (center + half) * 100)

def row_targets(r):
    return [x for x in (r.get('eval_targets') or r.get('prod_impacts') or []) if x.get('next_ret') not in (None, 0)]

def score_predictions(pred_map, subset):
    hits = misses = pos_hits = pos_tot = neg_hits = neg_tot = 0
    for r in subset:
        by_sym = {x['symbol']: x for x in row_targets(r)}
        for x in pred_map.get(r['message_id'], []):
            ref = by_sym.get(x['symbol'])
            if not ref: continue
            actual = 'positive' if ref['next_ret'] > 0 else 'negative'
            if actual == 'positive':
                pos_tot += 1
                if x['direction'] == actual: pos_hits += 1
            else:
                neg_tot += 1
                if x['direction'] == actual: neg_hits += 1
            if actual == x['direction']: hits += 1
            else: misses += 1
    tot = hits + misses
    pct = (hits / tot * 100) if tot else 0.0
    lo, hi = wilson_ci(hits, tot)
    return {'hits': hits, 'tot': tot, 'acc': pct, 'ci': (lo, hi),
            'pos_acc': (pos_hits / pos_tot * 100 if pos_tot else 0),
            'neg_acc': (neg_hits / neg_tot * 100 if neg_tot else 0)}

subset = rows[:N]
all_targets = [t for r in subset for t in row_targets(r)]
actual_pos = sum(1 for t in all_targets if t['next_ret'] > 0)
actual_neg = len(all_targets) - actual_pos
majority_dir = 'positive' if actual_pos >= actual_neg else 'negative'

POS_WORDS = ('افزایش', 'رشد', 'صعود', 'سود', 'رکورد', 'صف خرید', 'توافق', 'جهش')
NEG_WORDS = ('کاهش', 'افت', 'ریزش', 'زیان', 'تحریم', 'جنگ', 'قطعی', 'صف فروش', 'تعلیق')

always_pos_map = {r['message_id']: [{'symbol': t['symbol'], 'direction': 'positive'} for t in row_targets(r)] for r in subset}
majority_map   = {r['message_id']: [{'symbol': t['symbol'], 'direction': majority_dir} for t in row_targets(r)] for r in subset}
lexicon_map    = {}
for r in subset:
    txt = str(r.get('text') or '')
    p_sc = sum(1 for w in POS_WORDS if w in txt)
    n_sc = sum(1 for w in NEG_WORDS if w in txt)
    d = 'negative' if n_sc > p_sc else 'positive'
    lexicon_map[r['message_id']] = [{'symbol': t['symbol'], 'direction': d} for t in row_targets(r)]

prod_map = {r['message_id']: r.get('prod_impacts') or [] for r in subset if r.get('prod_impacts')}

for label, m in [
    ('مدل Colab', preds),
    ('تولید فعلی (زیرمجموعه برچسب‌دار)', prod_map),
    ('خط مبنا: همیشه مثبت', always_pos_map),
    (f'خط مبنا: کلاس غالب ({majority_dir})', majority_map),
    ('خط مبنا: لغت‌نامه کلیدواژه', lexicon_map),
]:
    st = score_predictions(m, subset)
    print(f"{label:34s} → دقت: {st['acc']:5.1f}% ({st['hits']}/{st['tot']}) "
          f"[CI95: {st['ci'][0]:.1f}-{st['ci'][1]:.1f}%] | مثبت:{st['pos_acc']:.0f}% منفی:{st['neg_acc']:.0f}%")

base_acc = score_predictions(always_pos_map, subset)['acc']
colab_acc = score_predictions(preds, subset)['acc']
print(f"\\nبرتری Colab نسبت به خط مبنای همیشه مثبت: {colab_acc - base_acc:+.1f} واحد درصد")""")

nb = {"cells": cells,
      "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                   "language_info": {"name": "python"}},
      "nbformat": 4, "nbformat_minor": 5}
Path('colab/news_analysis_eval.ipynb').write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding='utf-8')
print('wrote', len(cells), 'cells')
