# محصول «همراه سرمایه» — نسخهٔ قابل عرضه

## جایگاه محصول

`/` now opens the public product: a calm personal investor assistant for
general users. The research workbench remains available at `/workbench`.

این محصول صادقانه می‌گوید چه هست:

- a monitoring and discipline tool;
- paper-only, no broker connection;
- no buy or sell advice;
- historical results do not promise future outcomes.

این محصول فروشندهٔ سیگنال معاملاتی نیست. شواهد فعلی چنین ادعایی را تأیید نمی‌کنند و عوض کردن برچسب، حقیقت را عوض نمی‌کند.

## کاربر چه چیزی می‌گیرد

0. Live universe: 20 frozen research symbols + 14 expanded watch symbols (32 total).
1. Personal profile: experience, goal, horizon, comfort level.
2. Watchlist: user-selected symbols persisted in
   `runtime_config/product_profile.json`.
3. خلاصهٔ روزانه: market status, symbol count, event count, last decisions,
   cost scenario and selected symbols.
4. Honest messages: paper-only, LLM proposals are only proposals, vetoes are
   part of the process.
5. نسخه‌های محصول: کارت‌های نمایشی demo / Plus / Team. هیچ سامانهٔ پرداخت یا حساب کاربری متصل نیست.

## Routes

| route | purpose |
|---|---|
| `/` | public product |
| `/product` | public product (explicit link) |
| `/workbench` | research workbench |
| `/api/product` | brand, disclaimer, onboarding, plans, profile |
| `/api/product/profile` | save user profile |
| `/api/product/brief` | assembled daily brief |

## استقرار

```bash
docker compose up --build -d
```

`TSE_PRODUCT_PROFILE` points to a bind-mounted file under `runtime_config`,
so a user profile survives container restarts.

## چه چیز‌هایی هنوز وجود ندارند

- حساب کاربری و ورود;
- پرداخت و اشتراک;
- هشدار ایمیل/اس ام اس;
- اپ موبایل;
- همگامسازی پرتفو با کارگزار واقعی.

این‌ها ویژگی‌های تجاریاند، نه ادعا‌های پژوهشی. باید در backlog جداگانه تعریف شوند و نباید برای القای تضمین سود استفاده شوند.

## Boundary

حکم پژوهشی تغییری نکرد: هیچ سیستم تأییدشده‌های از طلا جلو نزد. محصول فقط یک رابط عمومی قابلاستفاده پیرامون رصد صادقانه است، نه ادعای آلفای جدید.
