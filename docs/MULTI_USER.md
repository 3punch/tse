# پشتیبانی چندکاربره (گام ۲ — Multi-User Isolation)

معماری چندکاربره در `live/user_store.py` و `live/auth.py` پیاده‌سازی شده و از پایگاه دادهٔ بازار/کاغذی (`paper.db`) کاملاً جداست.

## پیکربندی محیطی

| متغیر | پیش‌فرض | توضیح |
|---|---|---|
| `TSE_AUTH_ENABLED` | `0` | فعال‌سازی لاگین (`1` در استقرار) |
| `TSE_MULTI_USER` | `0` | فعال‌سازی ثبت‌نام و جداسازی دادهٔ هر کاربر |
| `TSE_ALLOW_REGISTER` | `1` در صورت `TSE_MULTI_USER=1` | نمایش دکمهٔ ثبت‌نام در `/login` و فعال‌سازی `POST /api/auth/register` |
| `TSE_USERS_DB_PATH` | `runtime_config/users.db` | مسیر پایگاه دادهٔ کاربران و داده‌های شخصی |
| `TSE_SESSION_SECRET_PATH` | `runtime_config/session_secret` | کلید امضای کوکی نشست |

## مدیر سرور

تنظیمات و کارهایی که روی همهٔ کاربران اثر دارند فقط برای مدیر باز است: `PUT /api/config`، `PUT /api/config/trading`، روشن و خاموش کردن تحلیل خودکار خبر، `/api/cycle`، `/api/forward/tick`، `/api/history/refresh`، `/api/corporate/sync` و `/api/advisor/core/save`. کاربر عادی پاسخ ۴۰۳ می‌گیرد.

هیچ کاربری خودکار مدیر نمی‌شود. روی سرور اجرا کنید:

```bash
python -m live.set_role USERNAME admin
# با Docker:
docker compose exec web python -m live.set_role USERNAME admin
```

در حالت تک‌کاربره، همان کاربر `TSE_WEB_USER` مدیر است.

## امنیت و جداسازی داده

- رمز عبور با `hashlib.scrypt` (`n=16384, r=8, p=1`) و نمک تصادفی ۱۶ بایتی هش و با `hmac.compare_digest` بررسی می‌شود.
- کوکی `tse_session` امضاشده (`HMAC-SHA256`)، `HttpOnly` و `SameSite=Lax` است و `user_id` و `username` را حمل می‌کند.
- داده‌های شخصی هر کاربر ثبت‌نام‌شده (`journal`, `notes`, `alert_studio`, `alert_rules`, `alert_log`, `watchlist`, `profile`, `product_profile`) به صورت مجزا در جدول `user_blobs(user_id, kind)` ذخیره می‌شوند.
- اسکریپت‌ها و سیاههٔ اجرای هر کاربر جداست: `configs/user_artifacts/users/<user_id>/`. فایل‌های قدیمی که مستقیم در `configs/user_artifacts/` هستند فقط برای کاربر `local` دیده می‌شوند.
- در حالت تک‌کاربره (`TSE_MULTI_USER=0`) رفتار قبلی (`user_id="local"` و فایل‌های JSON در `runtime_config/`) بدون هیچ تغییری حفظ شده است.
