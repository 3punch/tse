# گسترش نمادها — research frozen, live expanded

از این نسخه، پروژه دو universe جدا دارد:

| universe | تعداد | کار |
|---|---:|---|
| `RESEARCH_UNIVERSE` | ۲۰ | همان پنل ۲۰سهمی که تمام حکمهای پژوهشی روی آن ثبت شدهاند |
| `NEW_SYMBOLS` | ۱۲ | نمادهای تازه برای رصد و تصمیم کاغذی زنده |
| `UNIVERSE` | ۳۲ | ترکیب این دو، فقط برای موتور زنده و محصول |

نمادهای تازه:

```text
دجابر، وبصادر، وتجارت، وزمین، وپارس،
خساپا، فخوز، کاوه، شبصیر، شمس،
زنگان، لوتوس
```

## چرا research جدا ماند؟

حکم نهایی پروژه بر اساس همان ۲۰ سهم و `data/processed/panel_v2.parquet` گرفته شد.

اگر نمادهای تازه وارد benchmark شوند:

- تمام اعداد «طلا در برابر سیستم» عوض میشوند؛
- حکم freezing معنا ندارد؛
- بدون pre-registration جدید، data snooping رخ میدهد.

پس:

> benchmark و trial registry روی ۲۰ نماد frozen باقی میمانند.  
> نمادهای جدید فقط live watch/dataset و صفحهٔ محصول را گسترش میدهند.

## دادهٔ ۵ دقیقهای

اسکریپت:

```bash
python scripts/expand_universe.py --workers 8
```

معمولاً output:

```text
data/raw/expanded_5min/<symbol>/<year>.parquet
final_5min/<symbol>.parquet
data/raw/expanded_5min/manifest.json
```

اسکریپت:

- سالهای ۱۴۰۰ تا ۱۴۰۵ را با `algotik_tse` میگیرد؛
- سالهای موجود را رد میکند (قابلِادامه)；
- DateTime را نرمال میکند؛
- timestampهای تکراری را حذف میکند؛
- yearlyها را به `final_5min/<symbol>.parquet` merge میکند.

`algotik_tse` فقط درhost برای آمادهسازی داده نصب میشود، نه در web image.

## بارگذاری در دیتابیس

موقع startup:

```python
history.backfill()        # 20-name research panel — frozen
history.backfill_watch()  # expanded symbols — live only
```

هر دو از `INSERT OR IGNORE` استفاده میکنند تا ردیف live.collector overwrite نشود.

## شناسههای instrument

تمام insCodeها از CDN رسمی TSETMC در ۲۰۲۶-۱۱-۲۴ resolve شدند و در
`live/config.py::INS_CODES` ثبتاند. هیچ کد syntheticای وجود ندارد.

## تستها

`tests/test_universe_expansion.py`:

- research universe دقیقاً ۲۰ است؛
- UNIVERSE دقیقاً ۳۲ بدون تکرار است؛
- تمام نمادها insCode و sector دارند؛
- نمادهای new وارد research panel نشدهاند.

## هش قانون زنده

چون نمادهای تازه وارد محاسبهٔ cross-sectional و رتبهبندی زنده میشوند،
هش قانون زنده هم عوض شد:

```text
h3_triple_barrier_v1__expanded32_UNVALIDATED
baseline_momentum_v1__expanded32_UNVALIDATED
```

یعنی حتی اگر همان فایل مدل `h3.cbm` بارگذاری شود، تصمیم زنده **همان قانون
frozen ۲۰سهمی نیست**. حکم benchmark و verdict پژوهشی بدون تغییر میمانند.

## وضعیت فعلی

بعد از اتمام download:

- موتور زنده ۳۲ نماد را poll میکند؛
- محصول ۳۲ نماد را نشان میدهد؛
- h3/model scores برای نمادهایی که دادهٔ ۵ دقیقهای کافی دارند در دسترساند؛
- حکم benchmark بدون تغییر باقی میماند.
- `وزمین` فقط ۲۸۵ کندل ۵دقیقهای دارد و چون کمتر از ۲۰ جلسهٔ معاملهای دارد، وارد محاسبات h3 نمیشود؛ ولی در رصد زنده هست.
