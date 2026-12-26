# سند تحویل — همراه سرمایه

**تاریخ تحویل:** ۱۴۰۵/۱۰/۰۵  
**نسخه:** 2026-12-26-mvp98  
**دامنه:** ابزار رصد و انضباط تصمیم بورس تهران، ده تب، بدون سفارش واقعی

---

## ۱. آنچه تحویل می شود

| قابلیت | وضعیت |
|---|---|
| ورود تککاربره (پیشفرض) و حالت چندکاربره با ایزولهسازی کامل (`TSE_MULTI_USER=1`) | فعال |
| تب نمودارها — قیمت، اندیکاتورها، عملکرد نسبی و پروفایل نماد | فعال |
| تب فیچر و بازه — نمودار چندتایمفریمی، فیلتر تاریخچهای | فعال |
| تب بازار — جریان پول، دفتر سفارش، سهامداران، نمای ۵ محوری نماد، بنیادی کدال + مقایسه صنعت، مقایسه بین دارایی (بورس/طلا/دلار/حباب سکه)، آربیتراژ | فعال |
| تب خبرم کن — هشدار ساده + استودیو هوشمند چندشرطی فارسی (`AND`/`OR`، کدال، ژورنال) + زیرتب آزمایشگاه | فعال |
| تب ژورنال تصمیم — ثبت با تگ انضباط، MAE/MFE، دماسنج Tiltmeter، شبیهساز What-If، آزمون شانس Coin-Flip، بازپخش تصمیم روی نمودار، پرسش از ژورنال | فعال |
| تب تحلیل من — تنظیمات بصری + فهرست خنثی نمادها | فعال |
| تب یادداشتها، اخبار (استخراج با Ollama)، تقویم بازار و نبض بازار | فعال |
| خروجی CSV، چاپ/PDF و PWA | فعال |
| امتیازدهی/رتبهبندی سیگنال خرید و فروش یا ثبت سفارش واقعی | **غیرفعال (هرگز فعال نیست)** |

---

## ۲. رمز ورود و چندکاربره

در حالت تککاربره، رمز در فایل `.env` قرار دارد و با ویرایش آن تغییر میکند:

```bash
TSE_WEB_USER=karbar
TSE_WEB_PASSWORD=<رمز-جدید>
```

رمز عبور باید حداقل ۱۲ کاراکتر باشد؛ مقادیر کوتاه‌تر یا پیش‌فرض در استارتاپ رد می‌شوند.

برای فعالسازی چندکاربره با دیتابیس مجزای `runtime_config/users.db` (مستندات کامل در `docs/MULTI_USER.md`):

```bash
TSE_AUTH_ENABLED=1
TSE_MULTI_USER=1
TSE_ALLOW_REGISTER=1
```

---

## ۳. اجرا و توقف

```bash
docker compose up -d          # شروع
docker compose restart web    # راهاندازی مجدد وب
docker compose down           # توقف (دادهها میمانند)
docker compose logs -f web    # مشاهدهٔ لاگ
```

چهار سرویس بالا می‌آید: `web`، `collector` (جمع‌آوری قیمت جدا از وب)،
`ollama` و `sandbox`. چک‌لیست سلامت سامانه در دکمهٔ «سامانه»ی داشبورد است و
بکاپ کل وضعیت کاربر با `make backup` گرفته می‌شود.

برای اجرای Ollama روی GPU (فقط NVIDIA):

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --force-recreate ollama
```

آدرس: `http://localhost:8000`

---

## ۴. ایمنی و مرزها

```bash
curl http://localhost:8000/api/health
python - <<'PY'
import sqlite3
con = sqlite3.connect('file:runtime_db/paper.db?mode=ro', uri=True)
for t in ('orders', 'fills', 'positions'):
    print(t, con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0])
print('integrity', con.execute('PRAGMA integrity_check').fetchone()[0])
PY
```

نتیجهٔ مورد انتظار: `health 200`، سه صفر، `integrity ok`.

هیچ مسیری در رابط یا API سفارش واقعی ثبت نمی کند.

---

## ۵. محدودیتهایی که باید به کارفرما گفته شوند

1. ابزار **رصد و انضباط تصمیم** است، نه سرویس سیگنال و نه مشاور سرمایهگذاری.
2. پوشش فعلی ۳۳ نماد اصلی + طلا و دلار است.
3. استخراج خبر و Q&A هوشمند در صورت نبود Ollama محلی به لایهٔ قطعی جایگزین تکیه میکند.
4. دادهها از منابع عمومی (TSETMC / کدال / TGJU) خوانده می شوند و ممکن است تأخیر یا پرش شبکه داشته باشند.
5. تمام محاسبات کاغذی و برای پیگیری تصمیمهای خود کاربر در برابر طلا (`عیار`) هستند.

---

## ۶. شمارهٔ نسخه و ماژولهای فرانتاند

استامپ assetها (`?v=...` و نام cache در `sw.js`) از هش محتوای JS+CSS توسط
`scripts/build_frontend.py` ساخته می شود و دستی bump نمی شود؛ `--check` آن در CI است.
کد فرانتاند به ۷ ماژول در `live/static/modules/` تفکیک شده و با دستور زیر به `live/static/app.js` باندل می شود:

```bash
python scripts/build_frontend.py
python scripts/build_frontend.py --check
```

---

## ۷. تستها

آخرین اجرای کامل (شامل تستهای چندکاربره، قرارداد UI و تست اجرایی Node DOM): **بیش از ۱۳۹۰ تست پاس‌شده** با `pytest`.
پوشههای `reports/`، `docs/`، `scripts/` و فایلهای آزمایشی قدیمی جزو بستهٔ تحویل کارفرما نیستند.

---

## ۸. اتصال ربات بله و تلگرام (Polling)

برای فعالسازی پیامرسان ها در تب **خبرم کن**، مقادیر زیر را در `.env` بگذارید و `docker compose restart web` بزنید:

- **بله:** `BALE_BOT_TOKEN` و `BALE_BOT_USERNAME`
- **تلگرام:** `TELEGRAM_BOT_TOKEN`، `TELEGRAM_BOT_USERNAME` و در صورت نیاز `TELEGRAM_PROXY` (مثلاً `socks5h://127.0.0.1:1080` یا HTTP proxy) یا `TELEGRAM_API_BASE` (پیشفرض `https://api.telegram.org`)

## Arbitrage detector

`live/arbitrage.py` reads `runtime_config/arbitrage_input.json` and exposes
`GET /api/arbitrage/scan`. See `docs/ARBITRAGE.md` for the snapshot schema.
It is read-only and has no order path.
