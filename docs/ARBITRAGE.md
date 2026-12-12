# تشخیص آربیتراژ — ETF/NAV و طلا

این بخش فقط **تشخیص** است. هیچ مسیر سفارش، کارگزاری یا تغییر پرتفوی در آن وجود ندارد.

## ورودی

فایل پیش‌فرض: `runtime_config/arbitrage_input.json`

```json
{
  "as_of": "2026-12-12T11:50:00+03:30",
  "etfs": [
    {
      "symbol": "عیار",
      "name": "صندوق طلای عیار",
      "market_price": 1030000,
      "nav": 1000000,
      "volume_irr": 25000000000,
      "cost_pct": 0.6
    }
  ],
  "gold": {
    "ime_certificate_price": 140000000,
    "free_market_18k": 100000000,
    "ime_volume_irr": 25000000000,
    "fee_pct": 0.5,
    "spread_pct": 2.0,
    "tax_pct": 0.0
  }
}
```

قیمت‌ها و حجم‌ها به **ریال** هستند. `as_of` باید دارای offset باشد؛ دادهٔ قدیمی‌تر از ۵ دقیقه معتبر نیست.

## فرمول‌ها

- ETF: `gap = (market_price - nav) / nav × 100`
- طلا: `fair_995 = free_market_18k × 995 / 750`
- طلا: `gap = (ime_certificate_price - fair_995) / fair_995 × 100`
- طلا: `net = |gap| - (fee_pct + spread_pct + tax_pct)`

## فیلترها

- ETF: `|gap| > 2%` و `volume_irr > 10,000,000,000`
- طلا: `net > 1.5%` و `ime_volume_irr > 10,000,000,000`
- دادهٔ کهنه‌تر از ۵ دقیقه → `STALE_DATA` و `opportunity=false`
- همیشه `PRICE_LIMIT_RISK`؛ در جهت فروش `SHORT_SELLING_LIMITED`
- حجم کم → `LOW_LIQUIDITY`

## اتصال MCPها

فایل ورودی را از سه منبع پر کنید:

- `iran-brokers-mcp` → `br_etfs` برای قیمت بازار، NAV و حجم ETF
- `ime-mcp` → `ime_certificates` برای قیمت و حجم گواهی شمش
- `yfinance-ir` → `GOLD` برای قیمت ۱۸ عیار بازار آزاد و `USD` برای نمایش زمینه

اگر یکی از منابع نبود، همان بخش با `DATA_UNAVAILABLE` علامت می‌خورد؛ عدد جایگزین ساخته نمی‌شود.

## خروجی

`GET /api/arbitrage/scan` آرایه‌ای از ردیف‌های ETF و طلا برمی‌گرداند؛ هر ردیف شامل `gap_percent`، `net_profit_percent`، `risk_flags` و `execution_notes` است.
