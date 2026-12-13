# مستند فنی کامل سیستم

نسخه: ۲۰۲۶-۱۰-۳۰ · وضعیت: زیرساخت کامل، استراتژی سودده ندارد، اجرا ۲۴/۷ نیست

این سند **دقیقاً** توضیح می دهد سیستم چه می کند. هر عدد و هر مسیر از کد خوانده شده، نه از حافظه.

---

# فهرست

1. نمای کلی و معماری
2. لایهٔ داده — چهار منبع
3. دیتابیس — ۱۳ جدول
4. مهندسی فیچر — ۲۲ فیچر با فرمول دقیق
5. مدل `h3` — آموزش و اعتبارسنجی
6. لایهٔ امتیازدهی
7. بروکر کاغذی
8. موتور تصمیم — چرخه گام به گام
9. لایهٔ خبر و رویداد
10. API و رابط کاربری
11. پیکربندی — همهٔ ثابت ها
12. راهنمای اجرا
13. محدودیت ها و باگ های رفع شده
14. نتایج اندازه گیری شده
15. آنچه ساخته نشده

---

# ۱. نمای کلی

```
┌─────────────────────────────────────────────────────────────────┐
│                        چهار منبع داده                            │
├──────────────────┬──────────────────┬──────────────┬────────────┤
│ cdn.tsetmc.com   │ t.me/s + RSS     │ algotik_tse  │ tgju (طلا) │
│ قیمت زنده        │ خبر              │ رویداد نظارت │ بنچمارک    │
└────────┬─────────┴────────┬─────────┴──────┬───────┴─────┬──────┘
         │                  │                │             │
         ▼                  ▼                ▼             │
   ┌──────────┐      ┌──────────┐     ┌────────────┐      │
   │ quotes   │      │ news_raw │     │symbol_events│     │
   │bars_daily│      │news_seen │     │            │      │
   └────┬─────┘      └────┬─────┘     └─────┬──────┘      │
        │                 │                 │             │
        │                 ▼                 │             │
        │          ┌──────────────┐         │             │
        │          │ events (LLM) │         │             │
        │          │ qwen3.5:4b   │         │             │
        │          └──────────────┘         │             │
        ▼                                   │             │
   ┌─────────────────┐                      │             │
   │ live/features.py│◄─────────────────────┼─────────────┘
   │ ۲۲ فیچر         │                      │
   └────────┬────────┘                      │
            ▼                               │
   ┌─────────────────┐                      │
   │ models/h3.cbm   │                      │
   │ CatBoost        │                      │
   └────────┬────────┘                      │
            ▼                               ▼
   ┌─────────────────┐              ┌───────────────┐
   │ scorer: امتیاز  │              │ گیت توقف نماد │
   └────────┬────────┘              └───────┬───────┘
            └───────────┬───────────────────┘
                        ▼
              ┌──────────────────┐
              │  engine: تصمیم   │
              └────────┬─────────┘
                       ▼
         ┌─────────────────────────────┐
         │ decisions → orders → fills  │
         │        → positions          │
         └────────────┬────────────────┘
                      ▼
              ┌──────────────┐
              │ FastAPI + UI │
              │ :8000        │
              └──────────────┘
```

**نکتهٔ کلیدی:** لایهٔ خبر (`events`) **به موتور تصمیم وصل نیست**. رویداد ها استخراج و ذخیره می شوند، ولی هیچ کدام روی تصمیم معامله اثر نمی گذارند. این عمدی است — تحقیق نشان داد خبر ضرر می زند.

---

# ۲. لایهٔ داده

## ۲.۱ قیمت زنده — `live/sources/tsetmc.py`

**چرا CDN و نه کتابخانه:** اندازه گیری روی ۲۰۲۶-۱۰-۲۴:

| مسیر | موفقیت | میانگین |
|---|---|---|
| مستقیم `cdn.tsetmc.com` | **۳/۳** | **۰.۴ ثانیه** |
| `algotik market_watch` | ۱/۳ | ۳۱ ثانیه |

کتابخانه از `old.tsetmc.com` می رود که کند و ناپایدار است. CDN سرویس جداست.

**سه اندپوینت:**

```
GET /api/Instrument/GetInstrumentSearch/{name}          → insCode
GET /api/ClosingPrice/GetClosingPriceInfo/{insCode}     → سهم کامل
GET /api/ClosingPrice/GetClosingPriceDailyList/{ins}/{n} → n کندل روزانه
```

**نقشهٔ فیلد ها** (`QUOTE_MAP`):

| فیلد CDN | ستون ما | معنا |
|---|---|---|
| `priceFirst` | `open` | اولین قیمت |
| `priceMax` | `high` | سقف |
| `priceMin` | `low` | کف |
| `pClosing` | `close` | **قیمت بستهٔ رسمی** |
| `pDrCotVal` | `last` | **آخرین قیمت معامله** |
| `priceYesterday` | `ref` | قیمت دیروز (مبنای دامنه) |
| `qTotTran5J` | `volume` | حجم |
| `qTotCap` | `value` | ارزش (ریال) |
| `zTotTran` | `trade_count` | تعداد معاملات |

**تلهٔ مهم — دو نوع «قیمت بسته»:**

روی ۸۰ روز-نماد مشترک با پنل تحقیق:

| فیلد | انطباق با پنل |
|---|---|
| `pClosing` | **۲۷.۵٪** |
| `pDrCotVal` | **۱۰۰٪** |

پنل تحقیق از آخرین قیمت معامله ساخته شده. اختلاف تا **۲.۳٪**. اگر `pClosing` انتخاب می شد، همهٔ فیچر ها مخدوش بودند.

**تلهٔ دوم — `last` در اندپوینت روزانه بولین است، نه قیمت.** نقشه کردن `last` → قیمت، ستونی از `True/False` تولید می کرد. برای همین `last_price` صریح از `pDrCotVal` گرفته می شود.

**تلاش مجدد:** ۴ بار با تأخیر ۰.۵، ۱، ۲، ۴ ثانیه. میزبان در «موج» خراب می شود — ۳/۳ موفق در ۰.۴ ثانیه، بعد ۹/۲۰ در همان کد.

**همروندی:** ۸ worker. تأخیر هر درخواست بین ۰.۴ و ۷.۵ ثانیه نوسان دارد؛ حلقهٔ سری، در پنجرهٔ خوب ۸ ثانیه و در بد ۱۵۰ ثانیه طول می کشد — دومی با تلاش مجدد از چرخهٔ ۵ دقیقه ای بیرون می زند. با ۸ worker هزینهٔ چرخه ≈ کندترین درخواست است، نه جمعشان.

**`resolve()`** تطبیق دقیق نام لازم دارد: جست وجوی «فولاد» هم «فولاد مبارکه اصفهان» و چند صندوق را برمی گرداند. ترتیب اولویت: تطبیق دقیق `lVal30`، بعد `lVal18AFC`، بعد اولین ردیفی که با کوئری شروع می شود.

## ۲.۲ خبر — سه مسیر

### `live/sources/telegram_web.py` — تلگرام بدون `api_id`

`my.telegram.org` محدودیت نرخ می دهد («Too many attempts»)، پس Telethon ممکن نیست. ولی کانال عمومی پیش نمایش وب دارد:

```
GET https://t.me/s/{channel}
```

**روش پارس:** HTML روی `tgme_widget_message_wrap` تقسیم می شود تا `data-post`، `<time datetime>` و متن **هم تراز** بمانند. اگر سه الگو جداگانه روی کل صفحه اجرا شوند، از هم جدا می افتند.

**شناسه:** `message_id = "{channel}/{postid}"` تا `INSERT OR IGNORE` در دریافت های بعدی تکراری نسازد.

**کانال ها:**

| گروه | کانال ها |
|---|---|
| بازار | `tsepress`, `twitter_bourse` |
| عمومی | `akhbarefori`, `Mehrnews`, `khabaronline_ir`, `Farsna`, `tasnimnews`, `entekhab_ir` |

**fallback:** اگر پیش نمایش شکست خورد، `rsshub.rssforever.com/telegram/channel/{ch}` که همان کانال را RSS می کند.

**محدودیت:** فقط ~۲۰ پست آخر، بدون صفحه بندی. فقط کانال عمومی. HTML scraping است — با تغییر قالب تلگرام می شکند.

### `live/sources/rss.py` — ۸ فید

| فید | دسته |
|---|---|
| `sena.ir/rss` | **بازار** — خبرگزاری رسمی بورس |
| `donya-e-eqtesad.com/fa/rss` | **بازار** — روزنامهٔ دنیای اقتصاد |
| `mehrnews.com/rss/tp/66` | اقتصاد |
| `khabaronline.ir/rss` | اقتصاد |
| `irna.ir/rss`, `isna.ir/rss`, `mehrnews.com/rss`, `entekhab.ir/fa/rss` | عمومی |

غیرفعال (از این شبکه در دسترس نیست): `farsnews`, `tasnim`.

پارسر تلورانت RSS 2.0 و Atom، namespace ها حذف می شوند. شناسه = `guid` یا `link` یا هش متن.

### `live/sources/symbol_events.py` — رویداد رسمی

```
algotik_tse.core.symbol_events.get_symbol_events(symbol, limit=100)
```

خروجی: `EventID, EventType, GregorianDate, JalaliDate, Title, Description, OldValue, NewValue`

اندازه گیری: **۱٬۵۶۶ رویداد، ۱۸ نماد، ~۳ ثانیه برای هر نماد.**

این تنها منبعی است که جواب می دهد **«آیا این نماد امروز قابل معامله است؟»** — و در بروکر استفاده می شود.

**تله:** `EventID` ممکن است `pandas.NA` باشد. `NA or ""` استثنا می دهد چون `NA` بولین پذیر نیست. با `_s()` که `pd.isna` را چک می کند حل شده.

## ۲.۳ بنچمارک — طلا و دلار

```
data/raw/tgju/mesghal.parquet     مثقال طلا، ۳٬۵۳۶ ردیف، ۲۰۱۳ تا ۲۰۲۶
data/raw/gold_daily.csv           gold_irr روزانه
data/raw/usd_daily.csv            usd_irr روزانه
```

طلا و دلار در بورس معامله نمی شوند؛ به عنوان بنچمارک وارد می شوند.

---

# ۳. دیتابیس

`live/paper.db` — SQLite، WAL، `row_factory = sqlite3.Row`.

## قواعد طراحی

۱. همهٔ جدول ها **append-only** جز `instruments`. هیچ چیز در جا آپدیت نمی شود، پس هر تصمیم قابل بازپخش است.

۲. `quotes` با `(ins_code, d_even, h_even)` یکتا است — تاریخ و ساعت معاملهٔ خود بورس. پس نظرسنجی مجدد همان اسنپ شات **idempotent** است، نه ردیف تکراری.

۳. `decisions` **کل زنجیرهٔ محاسبه** را ذخیره می کند، نه فقط نتیجه.

۴. `rule_hash` در هر تصمیم نوشته می شود. اگر قاعده از ثبت شده منحرف شود، هش بعداً نشانش می دهد.

## ۱۳ جدول

| جدول | کلید | نقش |
|---|---|---|
| `instruments` | `ins_code` | نگاشت نماد ↔ insCode |
| `quotes` | `(ins_code,d_even,h_even)` | اسنپ شات قیمت |
| `bars_daily` | `(ins_code,d_even)` | کندل روزانه |
| `collect_log` | `id` | هر چرخهٔ جمع آوری |
| `decisions` | `id` | **هر ارزیابی، شامل رد شده ها** |
| `account` | `id=1` | نقد و سرمایهٔ شروع |
| `orders` | `id` | سفارش، شامل پرنشده ها |
| `fills` | `id` | پر شدن ها |
| `positions` | `id` | پوزیشن ها، باز و بسته |
| `events` | `id` | رویداد استخراج شده با LLM |
| `symbol_events` | `event_id` | رویداد رسمی نظارت |
| `news_seen` | `(channel,message_id)` | **هر خبر قضاوت شده، شامل رد شده** |
| `news_raw` | `(channel,message_id)` | خبر خام |

**چرا `news_seen` جدا از `events`:** بدون آن، «نامرتبط» هرگز ذخیره نمی شود و هر چرخه همان ۲۲۷ خبر را دوباره برچسب می زند — ۲.۵ دقیقه GPU، برای همی شه.

## ستون های `decisions`

```
id, decided_at, session_date, symbol,
score_raw, score_cal, threshold, expected_excess, cost,
gate_passed, sleeve, action, reason, rule_hash,
llm_event, llm_veto
```

`action` یکی از: `BUY | SELL | OBSERVE | REJECT`

---

# ۴. مهندسی فیچر — `live/features.py`

**اصل طراحی:** فرمول ها **بازنویسی نشده اند**. `daily_from_bars` و ثابت ها از `scripts/phase1_features.py` import می شوند تا فیچر ها دقیقاً یکسان باشند. دادن فیچر با کد متفاوت به مدل، راه کلاسیک تولید آشغال خاموش است.

## اعتبارسنجی

```
session 2026-08-25  symbols 20  →  PASS  all 22 features match (rtol 1e-5, atol 1e-9)
session 2026-09-23  symbols  6  →  PASS  all 22 features match
```

## ۲۲ فیچر

| # | فیچر | فرمول |
|---|---|---|
| ۱ | `ret_1d` | `log(close_t / close_{t-1})` |
| ۲ | `ret_vs_gold` | `ret_1d − gold_ret` |
| ۳ | `ret_vs_usd` | `ret_1d − usd_ret` |
| ۴ | `ret_vs_index` | `ret_1d − mean(ret همهٔ نماد ها)` |
| ۵ | `ret_vs_sector` | `ret_1d − mean(ret بخش)` |
| ۶ | `mom_5d_vs_gold` | `log(close/close₋₅) − log(gold/gold₋₅)` |
| ۷ | `mom_20d_vs_gold` | همان با ۲۰ |
| ۸ | `close_loc` | `(close − low) / (high − low)` |
| ۹ | `body_ratio` | `(close − open) / (high − low)` |
| ۱۰ | `vol_ratio_20d` | `volume / mean20(volume)` |
| ۱۱ | `dist_to_up_limit` | `(سقف مجاز − close) / ref` |
| ۱۲ | `dist_to_dn_limit` | `(close − کف مجاز) / ref` |
| ۱۳ | `is_locked_up` | `low ≥ سقف مجاز` |
| ۱۴ | `is_locked_dn` | `high ≤ کف مجاز` |
| ۱۵ | `gap_open` | `log(open_t / close_{t-1})` |
| ۱۶ | `vol_1d` | `√rv_day` |
| ۱۷ | `vol_1h` | `√rv_last1h` |
| ۱۸ | `vol_ratio_1h_1d` | `vol_1h / vol_1d` |
| ۱۹ | `rv_day` | `Σ logret²` روزانه |
| ۲۰ | `turnover_rial` | `value` |
| ۲۱ | `avg_trade_size` | `value / trade_count` |
| ۲۲ | `weekday` | `dayofweek` |

**دامنهٔ نوسان:** `BAND = 0.05` (۵٪)، مبنای `ref = vwap دیروز` با fallback به `close` دیروز.

**بخش ها** (`SECTOR`): Bimeh، Petrochemic، Khodro، Felez، Bank.

## دادهٔ زنده چطور اضافه می شود

`bars_daily` فقط OHLC روزانه دارد، نه نوسان درون روز. پس:

- **`rv_day`**: تخمین **Garman-Klass** از OHLC روزانه
  `0.5·log(h/l)² − (2log2 − 1)·log(c/o)²`
- **`rv_last1h`**: نسبت تاریخی میانهٔ `rv_last1h/rv_day` همان نماد، ضرب در `rv_day` زنده

این تخمین در کد صریح علامت گذاری شده تا با مقدار واقعی اشتباه نشود.

---

# ۵. مدل `h3`

## چرا مدل وجود نداشت

`scripts/m3_train.py` هر فولد را آموزش می داد ولی **فقط `oos_proba_*.parquet` را ذخیره می کرد، نه `.cbm`**. همین دلیل نداشتن چیزی برای بارگذاری در `scorer.py` بود. وصله: یک refit نهایی روی همهٔ داده + `save_model`.

## برچسب

**سه گانه سدّی (triple barrier)** روی بازده نسبی به طلا:

```
h = 3 جلسه
up = +3.0%
dn = −1.5%
برچسب = 1 اگر سد بالا اول بخورد، 0 اگر سد پایین
```

نرخ حل شدن: **۷۸.۹٪** · نرخ پایه: **۰.۳۴۱**

## اعتبارسنجی

**پنجرهٔ گستردهٔ walk-forward با purge.**

```
MIN_TRAIN = 250 جلسه
TEST_LEN  = 60 جلسه
EMBARGO   = 2 جلسه
purge     = horizon + 2
```

**چرا purge:** برچسب ۳ جلسه به جلو نگاه می کند. بدون purge، برچسب هایی که بعد از باز شدن تست حل می شوند در آموزش می مانند و آینده به گذشته نشت می کند.

**چرا KFold معمولی نه:** همان نشت.

## مدل

```
CatBoostClassifier
loss_function = Logloss
iterations    = 800
task_type     = GPU
random_seed   = 42
learning_rate = 0.1098
depth         = 4
l2_leaf_reg   = 1.8579
random_strength     = 2.9170
bagging_temperature = 0.28696
```

## نتیجه

| | |
|---|---|
| **IC** | **۰.۱۷۴۷** |
| AUC | ۰.۶۰۷ |
| Precision | ۰.۴۷۳ (نرخ پایه ۰.۳۲۹) |
| فولد ها | ۱۶ |
| ردیف آموزش | ۱۸٬۳۴۹ |
| حجم فایل | ۰.۱۶ مگابایت |

**IC به تفکیک سال:**

| ۲۰۲۲ | ۲۰۲۳ | ۲۰۲۴ | ۲۰۲۵ | ۲۰۲۶ |
|---|---|---|---|---|
| ۰.۱۳۳ | ۰.۱۶۰ | ۰.۲۱۲ | ۰.۱۶۳ | ۰.۱۸۴ |

پایدار در پنج سال. شانس یک سال نیست.

## دو مدل: ارزیابی و استقرار

- **فولد ها** برای ارزیابی اند — هر فولد روی پیشوند آموزش و روی دادهٔ ندیده امتیاز می گیرد
- **مدل ارسالی** روی **همهٔ** ردیف های حل شده fit می شود، وگرنه جدیدترین جلسات را دور می ریزد

این استاندارد است: CV برای سنجش، refit کامل برای استقرار.

---

# ۶. لایهٔ امتیازدهی — `live/scorer.py`

## دو امتیازدهنده، یک رابط

```
h3        مدل تحقیق — اگر models/h3.cbm وجود داشته باشد
momentum  بیس لاین شفاف — تا وقتی h3 نیست
```

## `score_h3()`

```python
df = features.build()                    # ۲۲ فیچر برای آخرین جلسه
proba = model.predict_proba(X)[:, 1]
score = proba.rank(pct=True)             # رتبهٔ مقطعی، نه احتمال خام
```

**چرا رتبه و نه احتمال خام:** آستانهٔ ۰.۹۰ در قاعدهٔ منجمد یعنی «بهترین از بیست». اگر احتمال خام با ۰.۹۰ مقایسه شود، دروازه تقریباً هرگز باز نمی شود چون مدل روی نرخ پایهٔ ۰.۳۳ کالیبره است. رتبه، معنای دروازه را یکسان نگه می دارد و دو امتیازدهنده را قابل مقایسه می کند.

## `score_momentum()` — بیس لاین

```python
excess = mom5(symbol) − mean(mom5 همه)
above  = (close > mean5(close))
score  = rank(excess)·0.75 + rank(above)·0.25
```

شفاف و ساده. **مدل معتبر نیست** — و یافتهٔ «هیچ چیز از طلا جلو نزد» را رد نمی کند.

## `threshold()`

`score.quantile(0.90)` روی مقطع همان روز.

## `rule_hash()`

```python
h3        → "h3_triple_barrier_v1"
momentum  → "baseline_momentum_v1"
```

تابع است، نه ثابت — چون هر تصمیم باید بگوید با کدام قاعده ساخته شده.

---

# ۷. بروکر کاغذی — `live/broker.py`

## هزینه

```
COST_RT_MAIN   = 0.0125   (۱.۲۵٪ رفت وبرگشت)
COST_SIDE      = 0.00625  (۰.۶۲۵٪ هر طرف)
```

هر دو طرف شارژ می شود. موتوری که کارمزد را نادیده بگیرد، سودی نشان می دهد که تحقیق ثابت کرده وجود ندارد.

## سرمایه

```
START_CASH = 1,000,000,000 ریال
```

## اندازهٔ پوزیشن

```python
budget = equity × sleeve        # sleeve = 0.30
qty    = int(budget // price)
```

## گیت توقف — مهم ترین بخش

قبل از **هر** پر شدن، `symbol_events` بررسی می شود:

```sql
SELECT gregorian, title FROM symbol_events
WHERE symbol = ? AND (title LIKE '%توقف%' OR title LIKE '%بازگشایی%')
ORDER BY gregorian DESC, event_id DESC LIMIT 2
```

اگر آخرین رویداد «توقف» باشد و بازگشایی بعدش نباشد → **پر نمی شود**.

**چرا:** تحقیق نشان داد ۱۳.۳٪ کندل ها روی دامنه قفل اند و شکاف توقف ۸۰ روزه ورود های خیالی ساخته. توقفی که از کلیدواژه بفهمی، دیر است.

## وضعیت های سفارش

| وضعیت | معنا |
|---|---|
| `FILLED` | پر شد |
| `NO_FILL_HALTED` | نماد متوقف است |
| `NO_FILL_CASH` | نقد کافی نیست |
| `NO_FILL_NO_POSITION` | چیزی برای بستن نیست |
| `NO_FILL_NO_SIZE` | بودجه برای یک سهم کافی نیست |

**هر سفارش ثبت می شود، حتی وقتی پر نمی شود.** رد شدن بی صدا، روشی است که بک تست دروغ می گوید.

## محاسبهٔ سود

```
basis = entry_price × qty × (1 + COST_SIDE)
pnl   = (exit_price × qty × (1 − COST_SIDE)) − basis
```

---

# ۸. موتور تصمیم — `live/engine.py`

هر چرخه، هر ۳۰۰ ثانیه:

## گام ۱ — قیمت

```
tsetmc.snapshot(UNIVERSE, ins_codes=cache)   # ۸ worker، ۲۰ نماد
```
→ `instruments` (upsert)، `quotes` (INSERT OR IGNORE)، `collect_log`

## گام ۲ — امتیاز

```
scores, scorer_name = scorer.score(con)
thr = scorer.threshold(scores, 0.90)
```

## گام ۳ — خروج

برای هر پوزیشن باز:
```
held = تعداد تاریخ های معامله از زمان باز شدن
اگر held >= HORIZON (۳):
    اگر TRADING_ENABLED:  SELL
    وگرنه:                OBSERVE  "would SELL: ..."
```

## گام ۴ — ورود (فقط اگر پوزیشنی نیست)

```
اگر پوزیشن باز هست       → REJECT "already holding"
اگر بهترین امتیاز < آستانه → REJECT "below threshold"
اگر TRADING_ENABLED خاموش → OBSERVE "would BUY: ..."
وگرنه                     → BUY
```

## گام ۵ — خبر

```
news_tick():
  اگر ۶۰۰ ثانیه از قبل نگذشته → رد شو
  telegram_web.fetch(کانال های بازار)
  rss.fetch()
  events.run(limit=80)
```

## لاگ چرخه

```
[2026-10-27 15:53:10] cycle 5 scorer=h3 ok=20/20 entered=0 exited=0
                      rejected=0 news=47/13 (86.0s)
```

---

# ۹. لایهٔ خبر و رویداد — `live/events.py`

## سه بک اند

```
auto      → ollama → gguf → lexicon
ollama    → qwen3.5:4b از طریق HTTP
llm       → GGUF محلی با llama-cpp-python
lexicon   → قاعده محور، بدون مدل
```

## Ollama

```
OLLAMA_URL   = http://127.0.0.1:11434
OLLAMA_MODEL = qwen3.5:4b        (۳.۳۲ گیگ، ۴.۲ میلیارد پارامتر)

payload: stream=False, format="json", think=False
         temperature=0, num_predict=160
```

**`think: false` اختیاری نیست.** Qwen3.5 اول یک رد استدلال (`thinking`) می نویسد؛ با `num_predict` کوچک، رد کل بودجه را می خورد و `content` خالی برمی گشت. این دقیقاً شبیه «مدل خراب» بود.

**سرعت:** ۱.۴ تا ۱.۷ ثانیه برای هر خبر. با batch ۲۰ و schema اجباری: **۰.۶۳ ثانیه**.

## خروجی

```json
{"relevant": true, "event_type": "market_move",
 "symbol": "شپنا", "direction": "positive",
 "confidence": 0.8}
```

## انواع رویداد

`capital_increase, dividend, earnings, halt, price_limit, offering, sanction, war, currency, gold, rate, legal_flow, market_move, other`

## معیار «مرتبط بودن» — اصلاح شده

نسخهٔ اول فقط می گفت «آیا به بازار سرمایه مربوط است»، پس مدل «مرتبط» را با «اقتصادی» برابر گرفت:

| خبر | قضاوت اول |
|---|---|
| «جنگنده های عربستان مدرسه ای در یمن را زدند» | ❌ نامرتبط |
| «پرداخت مطالبات گندمکاران» | ✅ مرتبط |

**برعکس.** نسخهٔ دوم معیار دوطرفه دارد: خبر امنیتی/جغرافیایی **مرتبط است** (ریسک کل بازار و نرخ ارز را جابه جا می کند)، خبر اداری/تشریفاتی **نیست**.

**اثر:** نرخ مرتبط بودن از ۱.۳٪ به **۳۷.۷٪**؛ سبد `war` از ۱۰ به **۴۰**.

## محافظ نماد

`trusted_symbol()`: نماد های مبهم (`فارس, خودرو, پارس, بپاس, مارون, شتران, تاپیکو, وامید`) فقط اگر واژهٔ بازار (`بورس/سهام/نماد/شاخص/کدال/مجمع`) در ۷۰ کاراکتر نزدیک باشد قبول می شوند.

**چرا:** `"شتران": ["تهران"]` باعث شد **هر خبر ایرنا** (که با «تهران - ایرنا» شروع می شود) رویداد شتران شود — ۱۲ از ۱۲ غلط.

## بک اند lexicon

۱۲ نوع رویداد با کلیدواژه. `_has_word()` با مرز حروف فارسی کار می کند:

```python
rf"(?<![\u0600-\u06FF]){term}(?![\u0600-\u06FF])"
```

**بدون این:** `ارز` داخل `ارزیابی` می افتاد و `طلا` داخل `اطلاعات` — خبر **توقف نماد** به رویداد **طلا/مثبت** تبدیل می شد.

---

# ۱۰. API و رابط کاربری

## FastAPI — `live/api.py`

| مسیر | کار |
|---|---|
| `GET /` | `static/index.html` |
| `GET /api/state` | کل وضعیت به صورت JSON |
| `POST /api/cycle` | اجبار یک ارزیابی |
| `WS /ws` | push هر ۵ ثانیه |

موتور به صورت thread daemon در `lifespan` بالا می آید — یک دستور همه چیز را شروع می کند.

## داشبورد — `live/static/index.html`

RTL فارسی، تم روشن، بدون CDN.

**پنج بخش:**

۱. **هدر** — نشان PAPER، وضعیت بازار، امتیازدهنده، حالت (معامله/رصد)، ساعت، شمارهٔ چرخه
۲. **۵ کارت KPI** — ارزش پرتفوی، بازده کل، نقد، ارزش سهام، پوزیشن باز
۳. **پوزیشن ها** — با سود/زیان و بازده
۴. **تصمیم ها** — زمان، نماد، امتیاز، آستانه، اقدام، دلیل، قاعده
۵. **نماد ها و قیمت ها** — ۲۰ ردیف با برچسب «متوقف»
۶. **سفارش ها** — شامل پرنشده ها
۷. **اخبار و سنتیمنت** — کارت هر رویداد با نوع، جهت، نماد، اطمینان

**همهٔ اعداد از API می آیند.** هیچ عددی در HTML هاردکد نیست — نسخهٔ قبلی `reports/dashboard.html` اعدادش در مارک آپ بود و با تغییر داده کهنه می شد.

**WebSocket با fallback به polling** هر ۵ ثانیه.

**رنگ:** سبز = صعود، سرخ = نزول. این آگاهانه از قرارداد چینی پیش فرض تبعیت نمی کند — این پلتفرم بورس تهران است و TSETMC خودش سبز را برای رشد به کار می برد.

---

# ۱۱. پیکربندی — `live/config.py`

```python
UNIVERSE = 20 نماد (بپاس … کگهر)
BENCHMARKS = ["GOLD", "USD"]

COST_RT_MAIN   = 0.0125
COST_RT_STRESS = 0.026
PARTICIPATION  = 0.20
SLIP_BASE      = 5e-4
SLIP_RANGE     = 0.25

QUANTILE   = 0.90
HORIZON    = 3
SLEEVE     = 0.30
DECISION_EVERY = 10

POLL_SECONDS = 300
MARKET_OPEN  = (9, 0)
MARKET_CLOSE = (12, 30)

MODE = "PAPER"
TRADING_ENABLED = False
```

**`TRADING_ENABLED = False`** با دلیل اندازه گیری شده، نه احتیاط:

```
مومنتوم Top-1   −۵.۴٪   CAGR −۱.۰٪   Sharpe ۰.۱۶   maxDD −۷۵.۲٪
طلا            +۲۱۳۶.۹٪ CAGR +۷۶.۶٪  Sharpe ۲.۰۹   maxDD −۲۸.۱٪
```

با `False` موتور همچنان امتیاز می دهد و `decisions` را با `action="OBSERVE"` می نویسد. پس سابقهٔ «چه می کرد» می ماند، بدون P&L جعلی.

---

# ۱۲. راهنمای اجرا

## شروع

```bash
cd "C:/Users/goatt/OneDrive/Desktop/tse_project"
.venvs/tabpfn/Scripts/python.exe -m live.api
# → http://127.0.0.1:8000
```

## اجزای مستقل

```bash
python -m live.db                          # ساخت/مهاجرت اسکیما
python -m live.collector                   # جمع آور مستقل
python -m live.scorer                      # تست امتیازدهی
python -m live.features --verify           # تأیید هم خوانی فیچر
python -m live.engine                      # یک چرخه
python -m live.events --selftest           # تست lexicon
python -m live.events --run --backend ollama
python -m live.sources.tsetmc              # اسنپ شات قیمت
python -m live.sources.rss --check
python -m live.sources.telegram_web --check
python -m live.sources.symbol_events --status
```

## آموزش مدل

```bash
python scripts/m3_train.py --tag h3 --h 3 --up 0.03 --dn -0.015
# ۱۶.۵ دقیقه روی GPU → models/h3.cbm
```

## بک تست

```bash
python scripts/backtest_momentum.py     # بیس لاین
python scripts/backtest_h3.py           # h3 روی OOS
python scripts/gold_switch.py           # طلا + سهم، سهم ثابت
python scripts/edge_sizing.py           # طلا + سهم، وزن بر اساس سود
python scripts/gold_overlay.py          # overlay هفتگی
```

## وابستگی ها

```
python 3.11.5 · numpy 2.2.3 · pandas 2.3.3 · numba 0.61.2
catboost 1.2.10 (GPU) · torch 2.14.1+cu126
fastapi 0.162.0 · uvicorn 0.54.0 · telethon 1.45.0 · algotik_tse 1.8.0
Ollama + qwen3.5:4b (۳.۳۲ گیگ)
```

**نصب از میرور لازم است:**
```bash
pip install -i https://mirror-pypi.runflare.com/simple --trusted-host mirror-pypi.runflare.com <pkg>
```
`pypi.org` مستقیم با `SSLError` می شکند.

---

# ۱۳. محدودیت ها و باگ های رفع شده

## باگ های زبانی (lexicon)

| باگ | اثر |
|---|---|
| `ارز` داخل `ارزیابی` | خبر افزایش سرمایه، رویداد ارز هم شد |
| `طلا` داخل `اطلاعات` | **خبر توقف نماد → رویداد طلا/مثبت** |
| `تومان` به عنوان تریگر | ۱۸ از ۱۸ رویداد ارز مثبت کاذب |
| `مجمع` | دیدار پوتین → رویداد سود نقدی |
| `"شتران": ["تهران"]` | **هر خبر ایرنا → شتران، ۱۲ از ۱۲ غلط** |

## باگ های داده

| باگ | اثر |
|---|---|
| `last` بولین در اندپوینت روزانه | ستون `True/False` به جای قیمت |
| `pClosing` به جای `pDrCotVal` | انطباق ۲۷.۵٪ به جای ۱۰۰٪ |
| `NA` در pandas | `NA or ""` استثنا |

## باگ های LLM

| باگ | اثر |
|---|---|
| `format:"json"` آرایه نداد | ۱ از ۱۰ پارس شد → **JSON schema اجباری** |
| فیلد `thinking` | خروجی خالی |
| `SYS_PROMPT.format()` | `KeyError: '"relevant"'` — پرامپت پر از آکولاد JSON است |
| ترجمهٔ نماد به لاتین | `فولاد` → `FOLAD` |
| معیار مرتبط بودن برعکس | جنگ نامرتبط، گندمکاران مرتبط |

## باگ های زمان و وضعیت

| باگ | اثر |
|---|---|
| `datetime('now')` در SQLite | زمان ها **۳.۵ ساعت عقب** (UTC) |
| تغییر SCHEMA، جدول موجود را مهاجرت نمی دهد | `collect_log` و `decisions` پیش فرض قدیمی داشتند |
| `--months` بی صدا نادیده گرفته شد | ۱ ماه به جای ۶ ماه اجرا شد |

## باگ های تحلیل

| باگ | اثر |
|---|---|
| همبستگی سطح پیام `t=۴.۶۳` | **غلط** — ۴۵ پیام روی یک بازده |
| `verify()` با ۰ نماد | PASS کاذب |
| معیار تقسیم بر میانگین صفر | CHECK کاذب |
| NaN در مسیر ثروت | کل ستون `nan%` |

## محدودیت های فعلی

| محدودیت | اثر |
|---|---|
| **اجرا ۲۴/۷ نیست** | با بسته شدن جلسه همه می میرد. سه روز خاموشی = دادهٔ از دست رفته |
| **صفر فایل تست** | شش باگ با چشم پیدا شد |
| تلگرام فقط ۲۰ پست آخر | بدون صفحه بندی |
| `rv_last1h` تخمینی | بدون دادهٔ درون روز |
| Shadow Account | داده هست، گزارش نیست |
| MCP | ندارد |
| معاملهٔ واقعی | عمداً هیچ مسیری نیست |

---

# ۱۴. نتایج اندازه گیری شده

## استراتژی ها — ۲۰۲۱-۰۴ تا ۲۰۲۶-۰۹، با کارمزد

| | بازده کل | CAGR | Sharpe | maxDD |
|---|---|---|---|---|
| **طلا (مثقال)** | **+۲۱۳۶.۹٪** | **+۷۶.۶٪** | **۲.۰۹** | −۲۸.۱٪ |
| `h3` Top-1 | −۲۰.۹٪ | −۴.۲٪ | ۰.۰۳ | −۸۰.۱٪ |
| مومنتوم Top-1 | −۵.۴٪ | −۱.۰٪ | ۰.۱۶ | −۷۵.۲٪ |
| هم وزن ۲۰ نماد | −۷.۹٪ | −۱.۵٪ | ۰.۰۴ | −۶۳.۰٪ |
| طلا + سهم وزن دار | −۳.۵٪ نسبت به طلا | — | −۰.۲۳ | −۹.۱٪ |

## سود به ازای هر معامله، بر حسب اطمینان مدل

| اطمینان | میانگین سود نسبت به طلا |
|---|---|
| ۰.۰–۰.۴ | **−۰.۹۴٪** |
| ۰.۴–۰.۵ | −۰.۴۳٪ |
| ۰.۵–۰.۶ | +۰.۰۸٪ |
| ۰.۶–۰.۷ | +۰.۵۹٪ |
| **۰.۷–۱.۰** | **+۲.۳۹٪** |

یکنوا و تمیز. مدل اطلاعات دارد — ولی هزینهٔ رفت وبرگشت ۱.۲۵٪ است.

## افق نگهداری

| افق | سود | خالص بعد از کارمزد |
|---|---|---|
| ۳ جلسه | +۲.۳۹٪ | +۱.۱۴٪ |
| **۵ جلسه** | **+۲.۶۸٪** | **+۱.۴۳٪** |
| ۱۰ جلسه | +۲.۶۶٪ | +۱.۴۱٪ |
| ۲۰ جلسه | +۱.۶۴٪ | +۰.۳۹٪ |
| ۳۰ جلسه | +۰.۱۵٪ | −۱.۱۰٪ |

اثر **کوتاه مدت** است.

## سنتیمنت خبر — ۶ ماه، ۹٬۵۹۲ پیام

| سیگنال | همبستگی با آینده | با گذشته |
|---|---|---|
| LLM | +۰.۱۹۶ | **+۰.۵۱۴** |
| `impact` قدیمی | **+۰.۴۸۸** | +۰.۱۵۴ |

**LLM دارد گذشته را می خواند** — مومنتوم است، نه پیش بینی.

## آستانهٔ شانس

با ۵.۲ سال داده، خطای استاندارد شارپ = **۰.۴۴**. بیشینهٔ شارپ از شانس محض:

| تعداد استراتژی | شارپ |
|---|---|
| ۱۰ | ۰.۹۴ |
| **۲۰** | **۱.۰۷** |
| ۱۰۰ | ۱.۳۳ |

**طلا ۲.۰۹ دارد.** هر استراتژی زیر ۱.۰۷ از شانس قابل تفکیک نیست.

---

# ۱۵. آنچه ساخته نشده

| | اولویت |
|---|---|
| **تشخیص رژیم** | ۱ — تنها فرضیهٔ باقی مانده |
| اجرای ۲۴/۷ روی VPS | ۲ |
| تست برای `scorer`، `broker`، `events` | ۳ |
| Shadow Account | ۴ |
| MCP server | ۵ |
| صفحه بندی تلگرام (نیاز به `api_id`) | ۶ |
| روشن کردن `TRADING_ENABLED` | فقط با سیگنال اثبات شده |

---

# پیوست: فایل ها

```
live/
  config.py                 ثابت ها
  db.py                     اسکیما و اتصال
  collector.py              جمع آور مستقل
  features.py               ۲۲ فیچر + تأیید هم خوانی
  scorer.py                 h3 و momentum
  broker.py                 بروکر کاغذی + گیت توقف
  engine.py                 چرخهٔ تصمیم
  events.py                 استخراج رویداد (۳ بک اند)
  api.py                    FastAPI
  static/index.html         داشبورد
  sources/
    tsetmc.py               CDN مستقیم
    rss.py                  ۸ فید
    telegram_web.py         تلگرام بدون api_id
    telegram.py             Telethon (بدون credential)
    symbol_events.py        رویداد رسمی

models/
  h3.cbm                    ۰.۱۶ مگابایت
  h3_features.json          فهرست ۲۲ فیچر

scripts/
  m3_train.py               آموزش + ذخیرهٔ مدل
  phase1_features.py        سازندهٔ فیچر اصلی
  phase4_train.py           بارگذاری داده
  backtest_momentum.py      بک تست بیس لاین
  backtest_h3.py            بک تست h3
  gold_switch.py            طلا + سهم
  edge_sizing.py            وزن دهی بر اساس سود
  gold_overlay.py           overlay هفتگی
  tg_sentiment_month.py     برچسب زنی batch
  tg_corr_6m.py             تحلیل HAC

reports/
  PROJECT_STATUS_2026-10-30.md    وضعیت
  GOLD_SWITCH_VERDICT.md          حکم طلا
  SENTIMENT_6M_VERDICT.md         حکم سنتیمنت
  STRATEGY_SWEEP_PROPOSAL.md      پروتکل چند استراتژی
  EXTERNAL_TOOLS_REVIEW.md        ابزار های بیرونی
  VIBE_TRADING_COMPARISON.md      مقایسه
  SENTIMENT_CORR_MONTH.md         گزارش یک ماهه (باطل شده)
```
