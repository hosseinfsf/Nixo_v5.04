# چک‌لیست Nixo v7.1

تاریخ به‌روزرسانی: 2026-11-19

## انجام‌شده

- [x] رفع `AttributeError` در ذخیره زیرسفارش‌ها (`o.sub_index` به `o.index`) در `engine/trading/position_manager.py`
- [x] قبول حساب Contest به‌عنوان دمو در `engine/adapters/execution/mt5.py`
- [x] پیش‌فرض موتور روی اتصال و اجرا: mode=real، دریافت سیگنال روشن، تلگرام روشن، ارسال سفارش دمو و واقعی روشن
- [x] رولت پیش‌فرض فعال (مدل combined، بدون انتظار برای تریگر سود حساب)
- [x] گیت intake دیگر فقط به حساب Demo محدود نیست (Demo / Contest / Real)
- [x] ارسال سفارش MT5 دیگر فقط Demo را رد نمی‌کند
- [x] شماره نسخه همان فایل EA موجود (`mt5/Nixo_v5.04_TradingModes_AdvancedAnalytics.mq5`) به 7.1 تغییر کرد؛ فایل جدید ساخته نشد

## هنوز انجام نشده

- [ ] کامپایل EA نسخه 7.1 داخل MetaEditor (F7) و جایگزینی `.ex5`
- [ ] تست زنده اتصال تلگرام با session معتبر و کانال‌های `config/sources.json`
- [ ] تست زنده اتصال ترمینال MetaTrader 5 و ارسال سفارش روی حساب واقعی
- [ ] هم‌تراز کردن ورودی‌های رولت داخل خود EA با پیش‌فرض موتور پایتون
- [ ] نصب وابستگی‌های موتور (`fastapi`, `jsonschema`, `keyring`, `pytest-asyncio`) در محیط اجرای Control Center
- [ ] اجرای کامل pytest خارج از محدودیت دسترسی پوشه Temp ویندوز
- [ ] آداپتر واقعی X API و TradingView Webhook
