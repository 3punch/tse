# تحلیل اثر تک خبر بر تک نماد

`news_symbols` میگوید کدام خبر به کدام نماد مربوط است. `live/news_impact.py`
پاسخ سختتر را مینویسد: **برای هر خبر، اثر بر هر نماد، جهت، شدت و دلیلش**.

## اجرا

```bash
python scripts/analyze_news_impacts.py --status
python scripts/analyze_news_impacts.py --limit 4 --batch-size 4 --verbose
python scripts/analyze_news_impacts.py --force --batch-size 6
```

- بهطور پیشفرض فقط خبرهایی تحلیل میشوند که حداقل یک پیوند نماد دارند.
- `--all` همهٔ خبرها را دربرمیگیرد.
- خبرهای تحلیلشده دوباره پردازش نمیشوند مگر `--force`.
- هر batch تا ۸ خبر و تمام نمادهای مجاز را در یک فراخوانی LLM بررسی میکند.

## جدولها

- `news_impact`: یک ردیف در ازای «خبر × نماد» با اثر غیرخنثی.
- `news_impact_run`: نشان میدهد خبر تحلیل شده، حتی اگر هیچ اثری ثبت نشده باشد.

ستونها: `direction` (`positive`/`negative`)، `magnitude` و `confidence` (۰–۱)،
`reason` (دلیل کوتاه)، `analysis` (مکانیزم اثر، افق و احتیاط) و `model`.

## API

```bash
GET /api/news/impacts?symbol=فولاد&limit=50
GET /api/news/impact-status
```

همچنین خروجی `/api/symbols/{symbol}` در ردیفهای `news` ستونهای
`impact_direction`، `impact_magnitude`، `impact_reason` و `impact_analysis` را
همراه دارد و در کارت «خبرهای مرتبط با نماد» نمایش داده میشود.

## مرز

این متن برداشت مدل است، نه اطلاعیهٔ رسمی و نه توصیهٔ معاملاتی. هیچ مسیر
سفارشی در آن وجود ندارد.


## کنترل از رابط کاربری

- دکمهٔ **«تحلیل خودکار»** در تب اخبار، تحلیل پیوسته را روشن/خاموش میکند.
  حالت پیشفرض **خاموش** است و در `runtime_config/news_impact_auto.json` ذخیره
  میشود؛ یعنی restart نباید یک کار طولانی را مخفیانه دوباره راه بیندازد.
- وقتی روشن باشد، یک worker داخل وب سرور هر ۳۰ ثانیه فقط ۴ خبر تحلیlickنشده
  را بررسی میکند (`GET/POST /api/news/impact-auto`).
- دکمهٔ **«تحلیل خبر»** روی تک تک خبرها فقط همان خبر را با مدل بررسی میکند
  (`POST /api/news/impact-analyze` با `channel` و `message_id`) و نتیجه را همانجا
  نشان میدهد. دکمهٔ «بازتحلیل» تحلیل قبلی را بازنویسی میکند.

## ساختمان دادهٔ بازه (اختیاری)

`live/range_index.py` شامل `SegmentTree` (min/max/sum) و `Fenwick` (prefix sum) است
با تست در `tests/test_range_index.py` و بنچمارک:

```bash
python scripts/range_index_bench.py --n 50000 --queries 2000
```

روی ۵۰ هزار عنصر و ۲ هزار پرسش، پرسش بازه ۱۸–۲۷ برابر سریعتر از `pandas.iloc` است.
با این حال **وارد مسیر scoring نشده**: آنجا کار batch برداری است و pandas برنده است؛
دفتر سفارش هم فقط ۵ سطح دارد. این ساختمانها وقتی مفیداند که دنبالهای مکرر آپدیت
شود و بازههای دلخواه از آن پرسیده شوند.
