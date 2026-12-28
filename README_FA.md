# Nixo v5.05 — Trading Modes + Advanced Analytics + Dual-Language Themes

این بسته برای ادامه توسعه Nixo و دریافت سیگنال متنی از کانال‌های تلگرام ساخته شده است. پل Python فقط پیام را می‌خواند و به صف مشترک MT5 می‌نویسد؛ **خود اکسپرت تصمیم می‌گیرد پیام را در Paper Lab آزمایش کند یا پس از فعال‌سازی صریح کاربر، سفارش واقعی بفرستد.**

## چه چیزهایی فعال شده‌اند؟

- خواندن پیام‌های متنی کانال‌های تلگرام با حساب تلگرامی خودت (Telethon).
- افزودن، ویرایش، روشن/خاموش و حذف چند منبع از طریق Source Manager.
- تشخیص سیگنال‌های متنی متداول BUY/SELL، نماد، Market/Limit/Stop، محدوده Entry، حدضرر و تا سه هدف.
- تشخیص پیام‌های اصلاح SL/TP، انتقال SL به BE، CLOSE و CANCEL.
- چهار مدل آزمایشی A/B/C/D برای مقایسه مدل پایه، رولت تعداد اردر، رولت حجم و هر دو با هم.
- مدل پیش‌فرض Live برابر `D_COMBINED` است؛ یعنی **هر دو رولت تعداد اردر و حجم** برای کپی واقعی انتخاب شده‌اند.
- وضعیت رولت هر کانال جداگانه ذخیره می‌شود؛ سقف پوزیشن‌ها و سقف ریسک، محدودیت مشترک حساب هستند.
- حدضرر روی سرور بروکر می‌ماند؛ TPها به‌صورت مرحله‌ای توسط اکسپرت اجرا می‌شوند تا TP3 کل حجم را ناخواسته نبندد.
- بعد از TP3، در صورت امکان تقسیم حجم، ۱۲٫۵٪ باقی‌مانده Runner می‌شود و با ATR Trailing مدیریت می‌شود.
- پنل از زبان انگلیسی/فارسی و تم خودکار/روز/شب پشتیبانی می‌کند؛ زبان و تم از خود پنل قابل تغییرند.

## Nixo Control Center — نسخه اولیه

برای راه‌اندازی از ریشه پروژه:

1. یک‌بار `setup_bridge.bat` را اجرا کن تا محیط Python مخصوص Bridge ساخته و Telethon نصب شود.
2. فایل `bridge/.env.local` را باز کن و `TELEGRAM_API_ID` و `TELEGRAM_API_HASH` را وارد کن. اگر از قبل این فایل را داری، آن را جایگزین نکن.
3. سپس `run_control_center.bat` را اجرا کن.

این دو فایل از همان محیط Python استفاده می‌کنند؛ اجرای Control Center با Python دیگری ممکن است باعث شود Bridge کتابخانه Telethon را پیدا نکند.

این نسخه وضعیت EA و Bridge را از `MT5\Common\Files\NixoBridge` می‌خواند و افزودن، ویرایش، روشن/خاموش و حذف منبع‌های تلگرام را فراهم می‌کند. در اولین اجرا فرمان `OFF` ثبت می‌شود. برای روشن‌کردن سیستم باید EA جدید روی Demo فعال باشد و heartbeat تازه بفرستد؛ سپس برنامه Bridge را اجرا و فرمان `EXTERNAL` را ثبت می‌کند. مسیر Common Files از `MT5_COMMON_FILES`، تنظیمات Bridge یا مسیر پیش‌فرض MT5 گرفته می‌شود.

`OFF` ورودی سیگنال جدید را می‌بندد و صف سیگنال‌های ورودی را کنار می‌گذارد؛ پوزیشن‌های باز، Pending Orderها، SL/TP و مدیریت قبلی EA را تغییر نمی‌دهد. اگر حساب Demo تأیید نشود یا heartbeat EA کهنه باشد، Bridge دریافت را متوقف می‌کند. اطلاعات ورود و Session تلگرام همچنان محلی می‌مانند.

برای استفاده، سورس MQ5 به‌روزشده را در MetaEditor کامپایل و EA را دوباره روی چارت بارگذاری کنید. نصب/به‌روزرسانی خودکار EA، ورود اولیه تلگرام از داخل فرم گرافیکی و بسته‌بندی EXE هنوز در این نسخه پیاده نشده‌اند؛ ورود اولیه Telethon ممکن است پنجره کنسول نشان دهد.

## ۱) پیش‌نیازها

- ویندوز و MetaTrader 5 دسکتاپ.
- Python 3.10 یا جدیدتر؛ بسته Telethon در زمان ساخت از شاخه 1.45 استفاده می‌کند.
- حساب MT5 از نوع **Hedging** برای کپی زنده و خروج‌های جزئی. در حساب Netting، این موتور کپی زنده را رد می‌کند؛ بستن جزئی با `PositionClosePartial` در MT5 برای حالت Hedging مستند شده است.
- اکسپرت باید روی نمودار همان نماد نصب شود که سیگنال قرار است روی آن اجرا شود؛ برای نمونه XAUUSD یا نماد طلای بروکر با پسوند.

## ۲) دریافت API ID و API HASH تلگرام

1. با حساب تلگرام خودت وارد [my.telegram.org](https://my.telegram.org) شو.
2. به بخش **API development tools** برو و یک Application ثبت کن.
3. مقدارهای `api_id` و `api_hash` را دریافت کن.
4. در پوشه `bridge` فایل `.env.local.example` را به `.env.local` کپی کن.
5. `TELEGRAM_API_ID` و `TELEGRAM_API_HASH` را در `.env.local` قرار بده.

این حساب باید از قبل عضو کانال خصوصی موردنظر باشد یا به کانال عمومی دسترسی داشته باشد. Source Manager نام کاربری کانال عمومی یا شناسه عددی کانال خصوصی را می‌پذیرد. لینک دعوت خصوصی به‌تنهایی resolve نمی‌شود؛ ابتدا با همان حساب وارد کانال شو و سپس شناسه عددی آن را وارد کن.

**هشدار امنیتی:** کد ورود تلگرام، رمز دومرحله‌ای، API HASH یا فایل `nixo_telegram.session` را برای هیچ‌کس ارسال نکن. فایل Session حاوی کلید مجوز ورود است و هرکس به آن دسترسی داشته باشد می‌تواند به حساب تلگرام وارد شود. این اطلاعات فقط روی کامپیوتر خودت بمانند.

## ۳) افزودن کانال تلگرام

1. وارد پوشه `bridge` شو.
2. فایل `manage_sources.bat` را اجرا کن.
3. گزینه `2) Add` و سپس `1) Telegram channel` را انتخاب کن.
4. نام نمایشی دلخواه و username کانال را (با یا بدون `@`) یا شناسه عددی کانال خصوصی را وارد کن. برای کانال خصوصی، ابتدا با همان حساب تلگرام عضو کانال شو.
5. Allowed symbols را مثلاً `XAUUSD` بگذار.
6. اگر کانال نماد را در متن پیام نمی‌نویسد، فقط در صورتی `Assume this source's only symbol if ticker is omitted` را Yes کن که کانال واقعاً فقط همان نماد را ارسال می‌کند.
7. برای `Enable this source now?` پاسخ Yes بده.
8. برای هر کانال دیگر همین مراحل را تکرار کن. هر منبع باید Source ID مستقل داشته باشد.

فایل تنظیم منبع‌ها `config/sources.json` است. بسته با فهرست خالی شروع می‌شود تا هیچ کانال نمونه‌ای به‌طور ناخواسته فعال نباشد.

## ۴) راه‌اندازی پل تلگرام

1. در پوشه `bridge`، فایل `start_bridge.bat` را اجرا کن.
2. فایل BAT به‌صورت خودکار یک محیط Python محلی می‌سازد و وابستگی‌های `requirements.txt` را نصب می‌کند.
3. در اولین اجرا Telethon از تو شماره تلفن را در پنجره Command Prompt می‌پرسد؛ شماره را با کد کشور وارد کن.
4. کد ورود ارسال‌شده از سمت تلگرام و در صورت نیاز رمز دومرحله‌ای را همان‌جا وارد کن.
5. پس از ورود موفق باید پیام `Listening Telegram` برای کانال‌های روشن‌شده را ببینی.
6. این پنجره باید هنگام دریافت سیگنال باز بماند. برای کار مداوم می‌توانی از VPS ویندوزی استفاده کنی.

هر پیام معتبر به پوشه مشترک متاتریدر در `Common\Files\NixoBridge\inbox` فرستاده می‌شود. اگر MT5 چند نصب دارد و Common Files خودکار اشتباه تشخیص داده شد، مسیر درست را در `MT5_COMMON_FILES` داخل `.env.local` بنویس.

برای تست Parser بدون ورود تلگرام، در پوشه `bridge` اجرا کن:

```bat
py -3 signal_bridge.py --self-test
```

## ۵) نصب اکسپرت در MT5

1. فایل `mt5/Nixo_v5.05_Merged_TradingModes_Theme_FA_EN.mq5` را در پوشه `MQL5/Experts` متاتریدر کپی کن.
2. در MetaEditor فایل را باز و با F7 کامپایل کن.
3. اکسپرت را روی نمودار نماد موردنظر قرار بده.
4. مطمئن شو `InpSignalLabEnabled = true` باشد.
5. مدل پیش‌فرض سیگنال `SIGNAL_MODEL_C_VOLUME` است؛ Order Roulette خاموش می‌ماند و فقط رولت حجم پس از فعال‌شدن ریسک‌روتلت حساب کار می‌کند.
6. بدون Control Center، رفتار نسخه قبلی حفظ می‌شود: اگر `InpSignalLiveAllowed = true` باشد، حالت `EXTERNAL SIGNALS` کپی زنده را مسلح می‌کند. پس از ساخت `control.json`، EA فقط با فرمان ON معتبر و حساب Demo ورودی خارجی می‌پذیرد؛ OFF ورودی جدید را می‌بندد. برای تست بدون سفارش، `InpSignalLiveAllowed = false` بگذار.
7. دکمه Algo Trading متاتریدر باید روشن باشد تا آزمایش‌های Paper و بعداً سفارش واقعی طبق تنظیمات اجرا شوند.

در اولین اجرای این نسخه، حالت ذخیره‌شده‌ی قدیمی یک‌بار به `EXTERNAL SIGNALS` مهاجرت می‌کند؛ بعد از آن انتخاب mode توسط کاربر حفظ خواهد شد. حساب باید از نوع Hedging باشد تا کپی زنده کار کند.

## ۶) منطق دو رولت

### رولت تعداد اردر (Order Roulette)

- شروع پیش‌فرض: ۱ سفارش برای هر سیگنال.
- بعد از بسته‌شدن کل سبد با سود خالص: تعداد پله‌ای دو برابر می‌شود؛ نمونه ۱ ← ۲ ← ۴ ← ۸.
- بعد از بسته‌شدن کل سبد با زیان خالص: یک واحد از تعداد کم می‌شود؛ حداقل ۱.
- سقف پیش‌فرض: `InpSignalMaxOrderCount = 8`.

### رولت حجم (Volume Roulette)

- شروع پیش‌فرض: پله ۱.
- بعد از سبد سودده: یک پله افزایش؛ بعد از سبد زیان‌ده: یک پله کاهش؛ حداقل پله ۱.
- سقف پیش‌فرض: `InpSignalMaxVolumeStep = 5`.
- با `InpSignalVolumeStepFactor = 1.0` ضریب حجم پله‌ها ۱x، ۲x، ۳x، ۴x و ۵x است.
- پله‌های رولت حجم Live تا وقتی ریسک‌روتلت اصلی حساب پس از رشد Equity به `InpRouletteTrigger = 3.00%` فعال نشده، افزایش یا کاهش نمی‌یابند.

### اثر گزینه Split Risk Across Orders

- `false` (پیش‌فرض): حجم هر سفارش بر اساس پله رولت حجم باقی می‌ماند و با زیادشدن تعداد سفارش‌ها، حجم کل سبد هم بیشتر می‌شود. این حالت اثر هر دو رولت را هم‌زمان نشان می‌دهد.
- `true`: حجم کل سبد بین تعداد سفارش‌ها تقسیم می‌شود تا با افزایش تعداد سفارش، ریسک/حجم کل تقریباً ثابت بماند.

هر کانال پله‌های مستقل دارد؛ ولی `InpSignalMaxLivePositions` و `InpSignalMaxLiveRiskPct` سقف مشترک حساب هستند. پیش‌فرض سقف ریسک باز سیگنال‌ها ۰٫۵٪ Equity است. افزایش تعداد/حجم، احتمال برد را بیشتر نمی‌کند؛ فقط میزان مواجهه مالی را تغییر می‌دهد.

## ۷) حدضرر، TPها و Runner

- SL واقعی روی سرور بروکر قرار می‌گیرد.
- TP1، TP2 و TP3 توسط EA مدیریت می‌شوند؛ بروکر برای کل پوزیشن TP نهایی جداگانه نمی‌گیرد، چون آن کار می‌توانست باقی حجم را پیش از فعال‌شدن Runner ببندد.
- در هر مرحله، درصد خروج از **حجم باقی‌مانده همان لحظه** حساب می‌شود: TP1=۵۰٪، TP2=۵۰٪، TP3=۵۰٪. در حالت ایده‌آل، ۵۰٪ + ۲۵٪ + ۱۲٫۵٪ از حجم اولیه بسته شده و ۱۲٫۵٪ باقی‌مانده Runner است.
- حداقل حجم و گام حجم بروکر ممکن است Partial Close را غیرممکن کند. اگر TP1/TP2 قابل تقسیم نباشد، EA حجم را نگه می‌دارد و سطح حفاظتی SL را جلو می‌آورد؛ اگر در TP3 امکان باقی‌گذاشتن Runner معتبر وجود نداشته باشد، باقی حجم در TP3 بسته می‌شود.
- برای باقی‌ماندن دقیق ۱۲٫۵٪، حجم اولیه باید با حداقل/گام حجم بروکر قابل تقسیم به هشت قسمت معتبر باشد. برای نمونه، با گام ۰٫۰۱ لات، حجم کل ۰٫۰۸ لات نمونه‌ای است که ۰٫۰۴، ۰٫۰۲، ۰٫۰۱ و Runner برابر ۰٫۰۱ می‌دهد.
- پس از TP1 استاپ ریسک اولیه را کاهش می‌دهد؛ پس از TP2 به نقطه ورود نزدیک/منتقل می‌شود و Runner با ATR Trailing پیش می‌رود.
- چون هدف‌های مرحله‌ای و تریلینگ مجازی/مدیریت‌شده توسط EA هستند، MT5 یا VPS باید هنگام رسیدن قیمت به آن‌ها روشن و متصل باشد. اگر ترمینال بسته شود، SL محافظتی سرور همچنان باقی می‌ماند، اما TP جزئی و تریلینگ تا زمان اجرای مجدد EA فعال نمی‌شوند.

## ۸) چه زمانی کپی واقعی را روشن کنم؟

پیش‌فرض این نسخه کپی Live را با انتخاب `EXTERNAL SIGNALS` خودکار مسلح می‌کند؛ بنابراین پیش از استفاده روی حساب واقعی، ابتدا آن را روی Demo از نوع Hedging آزمایش کن. ریسک‌روتلت پس از +۳٪ رشد Equity فعال می‌شود و Order Roulette تعداد سفارش‌ها خاموش است.

وقتی آماده شدی:

1. در پنل `EXTERNAL SIGNALS` را انتخاب کن؛ EA سیگنال Live را به‌صورت خودکار مسلح می‌کند.
2. `SIGNAL_MODEL_C_VOLUME` را برای اعمال فقط رولت حجم نگه دار؛ Order Roulette تعداد را زیاد نمی‌کند.
3. ریسک پایه‌ی سیگنال `InpSignalBaseRiskPct = 0.10%` است؛ پله‌های حجم پس از فعال‌شدن ریسک‌روتلت حساب در رشد +۳٪ شروع به تغییر می‌کنند.
4. این گردش را ابتدا روی حساب Demo از نوع Hedging تست کن. پل تلگرام (`start_bridge.bat`) باید جداگانه روشن و متصل بماند.

با انتخاب حالت دیگری غیر از External، Live برای سیگنال‌های جدید disarm می‌شود؛ پوزیشن‌های موجود دست‌نخورده می‌مانند.

## ۹) قالب پیام‌های پشتیبانی‌شده

نمونه Market:

```text
BUY XAUUSD NOW
SL: 4040
TP1: 4060
TP2: 4070
TP3: 4080
```

نمونه Limit با محدوده ورود:

```text
SELL GOLD LIMIT
ENTRY: 4050-4052
SL: 4060
TP1: 4045
TP2: 4040
TP3: 4035
```

نمونه اصلاح و بستن:

```text
SL: 4052
TP1: 4070
TP2: 4080
```

```text
SL TO BE
```

```text
CLOSE TRADE
```

پیام باید جهت، نماد (مگر اینکه تک‌نماد بودن منبع را آگاهانه فعال کرده باشی)، SL و حداقل یک TP روشن داشته باشد. سیگنال‌های مبهم، سیگنال‌هایی با BUY و SELL هم‌زمان، پیام‌های بدون SL/TP و سیگنال‌های جدیدتر از `InpSignalMaxAgeSeconds` رد می‌شوند. عکس یا اسکرین‌شات فقط برای بازبینی دستی ذخیره می‌شود؛ در نسخه فعلی از روی تصویر با OCR سفارش ساخته نمی‌شود.

## ۱۰) ارتقا از نسخه قبلی و نکات مهم

- قبل از جایگزینی، اگر از v5.02 معاملات Signal Copy باز داری، آن‌ها را ببند یا جداگانه تعیین تکلیف کن. v5.03 از Magic و Comment namespace جدید `NX503` و Global Variable prefix جدید `NXS503` استفاده می‌کند و عمداً پوزیشن‌های قدیمی را به موتور جدید واگذار نمی‌کند.
- منطق پله‌های رولت نسخه 5.03 از ابتدا و به‌صورت مستقل برای هر منبع آغاز می‌شود.
- این بسته شامل فایل `.session` یا `.env.local` واقعی نیست؛ پس از راه‌اندازی خودت آن‌ها را ایجاد کن و در اختیار کسی نگذار.
- پل Python و ورود واقعی به تلگرام هنوز با حساب و کانال تو آزمایش نشده‌اند؛ تا زمانی که حساب خودت احراز و لاگ `Listening Telegram` را ندیده‌ای، اتصال واقعی تأییدشده نیست.
- سورس MQL5 در این محیط به MetaEditor دسترسی نداشته و **کامپایل واقعی نشده است**. قبل از Live، F7، Strategy Tester و حساب Demo الزامی‌اند.

## گزارش بررسی همین بسته

- `signal_bridge.py` و `manage_sources.py` با `py_compile` بررسی شدند.
- تست خودکار Parser برای قالب‌های BUY/SELL، XAUUSD/GOLD، ویرایش SL/TP، BE، CLOSE، CANCEL و RSS-to-signal اجرا شد و PASS داد.
- یک مرور ساختاری ایستا روی سورس MQL5 انجام شده است؛ این جایگزین کامپایل MetaEditor، تستر استراتژی یا آزمایش اجرای واقعی روی بروکر نیست.


## ۱۰) امکانات v5.04

## اتصال TradingView و X

Bridge از نسخهٔ فعلی برای TradingView webhook و X API v2 adapter دارد. هر دو منبع در Source Manager با حالت خاموش ساخته می‌شوند و فقط پیام‌های متنی که parser بتواند نماد مجاز، جهت، SL و حداقل یک TP را از آن استخراج کند به صف MT5 می‌روند. شروع اولیهٔ X فقط پست‌های موجود را baseline می‌کند و آن‌ها را backfill نمی‌کند.

### TradingView

1. در `bridge/.env.local.example` مقادیر لازم را ببین، آن را به `bridge/.env.local` کپی کن و `NIXO_TV_WEBHOOK_SECRET` را با رشتهٔ تصادفی طولانی (حداقل ۲۴ کاراکتر) پر کن. فایل `.env.local` را commit یا برای کسی ارسال نکن.
2. در `manage_sources.bat` گزینهٔ افزودن منبع و سپس `4) TradingView webhook` را انتخاب کن؛ source ID، نمادهای مجاز و در صورت لزوم فرض تک‌نمادی را وارد کن. منبع را فقط وقتی آمادهٔ تست شدی روشن کن.
3. Bridge روی `127.0.0.1:8765` و مسیر `/tradingview` گوش می‌دهد. TradingView نمی‌تواند این آدرس محلی را ببیند؛ یک endpoint عمومی HTTPS با reverse proxy یا tunnel امن لازم است که فقط همین مسیر را به پورت محلی بفرستد. پورت 8765 را مستقیم و بدون TLS/محافظت به اینترنت باز نکن.
4. در TradingView Alert گزینهٔ Webhook URL را با آدرس HTTPS خودت تنظیم کن. در Message یک JSON بفرست؛ secret باید در Alert body باشد و با مقدار محلی یکی باشد:

```json
{"secret":"REPLACE_WITH_RANDOM_SECRET","source_id":"tv_xau","alert_id":"{{ticker}}-{{time}}","message":"BUY XAUUSD NOW\nSL: 4040\nTP1: 4060\nTP2: 4070"}
```

`message` باید مقادیر SL و TP واقعی استراتژی/Alert را تولید کند؛ اعداد بالا فقط نمونه‌اند. از secret یکتا استفاده کن و دسترسی تنظیمات Alert را محدود نگه دار. ارسال تکراری همان `alert_id` در هر منبع دوباره صف نمی‌شود.

### X API

1. در X Developer Portal دسترسی API خواندن پست‌ها و Bearer Token را از مسیر رسمی تهیه کن؛ شرایط دسترسی و نرخ درخواست به سطح دسترسی حساب X بستگی دارد.
2. Bearer Token را فقط در `bridge/.env.local` در `X_BEARER_TOKEN` بگذار. این فایل در ignore است؛ Token را در config، اسکریپت Pine، Alert، چت یا مخزن قرار نده.
3. در Source Manager گزینهٔ `3) X API` را بزن و **شناسهٔ عددی حساب** را وارد کن. Adapter عمداً handle را resolve یا حساب‌های دیگر را جست‌وجو نمی‌کند؛ هر منبع دقیقاً به همان author ID محدود است.
4. نمادهای مجاز را محدود کن، منبع را ابتدا خاموش نگه دار و بعد از بررسی حساب Demo روشن کن. Bridge پست‌های جدید را با فاصلهٔ پیش‌فرض ۶۰ ثانیه می‌خواند؛ در صورت مجاز بودن API می‌توان آن را با `NIXO_X_POLL_SECONDS` تغییر داد.

در هر دو روش، ابتدا `InpSignalLiveAllowed = false` نگه دار و رفتار پیام‌ها را در Paper Lab/Journal تأیید کن. این adapterها صرفاً سیگنال را به inbox مشترک `NIXO_SIG_V1` می‌فرستند؛ تضمینی برای اجرای معامله یا سود وجود ندارد.

- Trading Mode سه‌حالته: MANUAL / EXTERNAL SIGNALS / STRATEGY.
- تغییر Mode فقط ورودی‌های جدید را از مسیرهای غیرانتخابی مسدود می‌کند؛ پوزیشن‌ها، سفارش‌های معلق و SL/TP موجود دست‌نخورده باقی می‌مانند. سفارش معلق ممکن است پس از تغییر Mode اجرا شود.
- `CLOSE NIXO POSITIONS ONLY` پوزیشن‌های Nixo را می‌بندد و Pending Orderها را حفظ می‌کند. Pending Order حفظ‌شده می‌تواند بعداً اجرا شود.
- ثبت snapshot مدیریتی به ازای پوزیشن برای TP1/TP2/Runner/BE.
- سقف `InpMaxOpenRiskPct` به کنترل مشترک Manual/Strategy/External ارتقا یافته است.
- دکمه `ADVANCED REPORT` خروجی CSV از تاریخچه و پوزیشن‌های باز می‌سازد؛ داشبورد HTML آفلاین با `reporting/generate_report.bat` ساخته می‌شود.
- منابع Telegram، RSS/Atom، X API و TradingView webhook با enable مستقل به صف مشترک `NIXO_SIG_V1` متصل می‌شوند.

جزئیات و محدودیت‌های تست در `CHANGELOG_FA_v5.04.md` آمده است.


## ۱۰) امکانات v5.04

- Trading Mode سه‌حالته: MANUAL / EXTERNAL SIGNALS / STRATEGY.
- تغییر Mode فقط ورودی‌های جدید را از مسیرهای غیرانتخابی مسدود می‌کند؛ پوزیشن‌ها، سفارش‌های معلق و SL/TP موجود دست‌نخورده باقی می‌مانند. سفارش معلق ممکن است پس از تغییر Mode اجرا شود.
- `CLOSE NIXO POSITIONS ONLY` پوزیشن‌های Nixo را می‌بندد و Pending Orderها را حفظ می‌کند. Pending Order حفظ‌شده می‌تواند بعداً اجرا شود.
- ثبت snapshot مدیریتی به ازای پوزیشن برای TP1/TP2/Runner/BE.
- سقف `InpMaxOpenRiskPct` به کنترل مشترک Manual/Strategy/External ارتقا یافته است.
- دکمه `ADVANCED REPORT` خروجی CSV از تاریخچه و پوزیشن‌های باز می‌سازد؛ داشبورد HTML آفلاین با `reporting/generate_report.bat` ساخته می‌شود.
- منابع Telegram، RSS/Atom، X API و TradingView webhook با enable مستقل به صف مشترک `NIXO_SIG_V1` متصل می‌شوند.

جزئیات و محدودیت‌های تست در `CHANGELOG_FA_v5.04.md` آمده است.


## ۱۰) امکانات v5.04

- Trading Mode سه‌حالته: MANUAL / EXTERNAL SIGNALS / STRATEGY.
- تغییر Mode فقط ورودی‌های جدید را از مسیرهای غیرانتخابی مسدود می‌کند؛ پوزیشن‌ها، سفارش‌های معلق و SL/TP موجود دست‌نخورده باقی می‌مانند. سفارش معلق ممکن است پس از تغییر Mode اجرا شود.
- `CLOSE NIXO POSITIONS ONLY` پوزیشن‌های Nixo را می‌بندد و Pending Orderها را حفظ می‌کند. Pending Order حفظ‌شده می‌تواند بعداً اجرا شود.
- ثبت snapshot مدیریتی به ازای پوزیشن برای TP1/TP2/Runner/BE.
- سقف `InpMaxOpenRiskPct` به کنترل مشترک Manual/Strategy/External ارتقا یافته است.
- دکمه `ADVANCED REPORT` خروجی CSV از تاریخچه و پوزیشن‌های باز می‌سازد؛ داشبورد HTML آفلاین با `reporting/generate_report.bat` ساخته می‌شود.
- منابع Telegram، RSS/Atom، X API و TradingView webhook با enable مستقل به صف مشترک `NIXO_SIG_V1` متصل می‌شوند.

جزئیات و محدودیت‌های تست در `CHANGELOG_FA_v5.04.md` آمده است.


## ۱۰) امکانات v5.04

- Trading Mode سه‌حالته: MANUAL / EXTERNAL SIGNALS / STRATEGY.
- تغییر Mode فقط ورودی‌های جدید را از مسیرهای غیرانتخابی مسدود می‌کند؛ پوزیشن‌ها، سفارش‌های معلق و SL/TP موجود دست‌نخورده باقی می‌مانند. سفارش معلق ممکن است پس از تغییر Mode اجرا شود.
- `CLOSE NIXO POSITIONS ONLY` پوزیشن‌های Nixo را می‌بندد و Pending Orderها را حفظ می‌کند. Pending Order حفظ‌شده می‌تواند بعداً اجرا شود.
- ثبت snapshot مدیریتی به ازای پوزیشن برای TP1/TP2/Runner/BE.
- سقف `InpMaxOpenRiskPct` به کنترل مشترک Manual/Strategy/External ارتقا یافته است.
- دکمه `ADVANCED REPORT` خروجی CSV از تاریخچه و پوزیشن‌های باز می‌سازد؛ داشبورد HTML آفلاین با `reporting/generate_report.bat` ساخته می‌شود.
- منابع Telegram، RSS/Atom، X API و TradingView webhook با enable مستقل به صف مشترک `NIXO_SIG_V1` متصل می‌شوند.

جزئیات و محدودیت‌های تست در `CHANGELOG_FA_v5.04.md` آمده است.


## ۱۰) امکانات v5.04

- Trading Mode سه‌حالته: MANUAL / EXTERNAL SIGNALS / STRATEGY.
- تغییر Mode فقط ورودی‌های جدید را از مسیرهای غیرانتخابی مسدود می‌کند؛ پوزیشن‌ها، سفارش‌های معلق و SL/TP موجود دست‌نخورده باقی می‌مانند. سفارش معلق ممکن است پس از تغییر Mode اجرا شود.
- `CLOSE NIXO POSITIONS ONLY` پوزیشن‌های Nixo را می‌بندد و Pending Orderها را حفظ می‌کند. Pending Order حفظ‌شده می‌تواند بعداً اجرا شود.
- ثبت snapshot مدیریتی به ازای پوزیشن برای TP1/TP2/Runner/BE.
- سقف `InpMaxOpenRiskPct` به کنترل مشترک Manual/Strategy/External ارتقا یافته است.
- دکمه `ADVANCED REPORT` خروجی CSV از تاریخچه و پوزیشن‌های باز می‌سازد؛ داشبورد HTML آفلاین با `reporting/generate_report.bat` ساخته می‌شود.
- منابع Telegram، RSS/Atom، X API و TradingView webhook با enable مستقل به صف مشترک `NIXO_SIG_V1` متصل می‌شوند.

جزئیات و محدودیت‌های تست در `CHANGELOG_FA_v5.04.md` آمده است.


## ۱۰) امکانات v5.04

- Trading Mode سه‌حالته: MANUAL / EXTERNAL SIGNALS / STRATEGY.
- تغییر Mode فقط ورودی‌های جدید را از مسیرهای غیرانتخابی مسدود می‌کند؛ پوزیشن‌ها، سفارش‌های معلق و SL/TP موجود دست‌نخورده باقی می‌مانند. سفارش معلق ممکن است پس از تغییر Mode اجرا شود.
- `CLOSE NIXO POSITIONS ONLY` پوزیشن‌های Nixo را می‌بندد و Pending Orderها را حفظ می‌کند. Pending Order حفظ‌شده می‌تواند بعداً اجرا شود.
- ثبت snapshot مدیریتی به ازای پوزیشن برای TP1/TP2/Runner/BE.
- سقف `InpMaxOpenRiskPct` به کنترل مشترک Manual/Strategy/External ارتقا یافته است.
- دکمه `ADVANCED REPORT` خروجی CSV از تاریخچه و پوزیشن‌های باز می‌سازد؛ داشبورد HTML آفلاین با `reporting/generate_report.bat` ساخته می‌شود.
- منابع Telegram، RSS/Atom، X API و TradingView webhook با enable مستقل به صف مشترک `NIXO_SIG_V1` متصل می‌شوند.

جزئیات و محدودیت‌های تست در `CHANGELOG_FA_v5.04.md` آمده است.


## ۱۰) امکانات v5.04

- Trading Mode سه‌حالته: MANUAL / EXTERNAL SIGNALS / STRATEGY.
- تغییر Mode فقط ورودی‌های جدید را از مسیرهای غیرانتخابی مسدود می‌کند؛ پوزیشن‌ها، سفارش‌های معلق و SL/TP موجود دست‌نخورده باقی می‌مانند. سفارش معلق ممکن است پس از تغییر Mode اجرا شود.
- `CLOSE NIXO POSITIONS ONLY` پوزیشن‌های Nixo را می‌بندد و Pending Orderها را حفظ می‌کند. Pending Order حفظ‌شده می‌تواند بعداً اجرا شود.
- ثبت snapshot مدیریتی به ازای پوزیشن برای TP1/TP2/Runner/BE.
- سقف `InpMaxOpenRiskPct` به کنترل مشترک Manual/Strategy/External ارتقا یافته است.
- دکمه `ADVANCED REPORT` خروجی CSV از تاریخچه و پوزیشن‌های باز می‌سازد؛ داشبورد HTML آفلاین با `reporting/generate_report.bat` ساخته می‌شود.
- منابع Telegram، RSS/Atom، X API و TradingView webhook با enable مستقل به صف مشترک `NIXO_SIG_V1` متصل می‌شوند.

جزئیات و محدودیت‌های تست در `CHANGELOG_FA_v5.04.md` آمده است.


## ۱۰) امکانات v5.04

- Trading Mode سه‌حالته: MANUAL / EXTERNAL SIGNALS / STRATEGY.
- تغییر Mode فقط ورودی‌های جدید را از مسیرهای غیرانتخابی مسدود می‌کند؛ پوزیشن‌ها، سفارش‌های معلق و SL/TP موجود دست‌نخورده باقی می‌مانند. سفارش معلق ممکن است پس از تغییر Mode اجرا شود.
- `CLOSE NIXO POSITIONS ONLY` پوزیشن‌های Nixo را می‌بندد و Pending Orderها را حفظ می‌کند. Pending Order حفظ‌شده می‌تواند بعداً اجرا شود.
- ثبت snapshot مدیریتی به ازای پوزیشن برای TP1/TP2/Runner/BE.
- سقف `InpMaxOpenRiskPct` به کنترل مشترک Manual/Strategy/External ارتقا یافته است.
- دکمه `ADVANCED REPORT` خروجی CSV از تاریخچه و پوزیشن‌های باز می‌سازد؛ داشبورد HTML آفلاین با `reporting/generate_report.bat` ساخته می‌شود.
- منابع Telegram، RSS/Atom، X API و TradingView webhook با enable مستقل به صف مشترک `NIXO_SIG_V1` متصل می‌شوند.

جزئیات و محدودیت‌های تست در `CHANGELOG_FA_v5.04.md` آمده است.


## ۱۰) امکانات v5.04

- Trading Mode سه‌حالته: MANUAL / EXTERNAL SIGNALS / STRATEGY.
- تغییر Mode فقط ورودی‌های جدید را از مسیرهای غیرانتخابی مسدود می‌کند؛ پوزیشن‌ها، سفارش‌های معلق و SL/TP موجود دست‌نخورده باقی می‌مانند. سفارش معلق ممکن است پس از تغییر Mode اجرا شود.
- `CLOSE NIXO POSITIONS ONLY` پوزیشن‌های Nixo را می‌بندد و Pending Orderها را حفظ می‌کند. Pending Order حفظ‌شده می‌تواند بعداً اجرا شود.
- ثبت snapshot مدیریتی به ازای پوزیشن برای TP1/TP2/Runner/BE.
- سقف `InpMaxOpenRiskPct` به کنترل مشترک Manual/Strategy/External ارتقا یافته است.
- دکمه `ADVANCED REPORT` خروجی CSV از تاریخچه و پوزیشن‌های باز می‌سازد؛ داشبورد HTML آفلاین با `reporting/generate_report.bat` ساخته می‌شود.
- منابع Telegram، RSS/Atom، X API و TradingView webhook با enable مستقل به صف مشترک `NIXO_SIG_V1` متصل می‌شوند.

جزئیات و محدودیت‌های تست در `CHANGELOG_FA_v5.04.md` آمده است.


## ۱۰) امکانات v5.04

- Trading Mode سه‌حالته: MANUAL / EXTERNAL SIGNALS / STRATEGY.
- تغییر Mode فقط ورودی‌های جدید را از مسیرهای غیرانتخابی مسدود می‌کند؛ پوزیشن‌ها، سفارش‌های معلق و SL/TP موجود دست‌نخورده باقی می‌مانند. سفارش معلق ممکن است پس از تغییر Mode اجرا شود.
- `CLOSE NIXO POSITIONS ONLY` پوزیشن‌های Nixo را می‌بندد و Pending Orderها را حفظ می‌کند. Pending Order حفظ‌شده می‌تواند بعداً اجرا شود.
- ثبت snapshot مدیریتی به ازای پوزیشن برای TP1/TP2/Runner/BE.
- سقف `InpMaxOpenRiskPct` به کنترل مشترک Manual/Strategy/External ارتقا یافته است.
- دکمه `ADVANCED REPORT` خروجی CSV از تاریخچه و پوزیشن‌های باز می‌سازد؛ داشبورد HTML آفلاین با `reporting/generate_report.bat` ساخته می‌شود.
- منابع Telegram، RSS/Atom، X API و TradingView webhook با enable مستقل به صف مشترک `NIXO_SIG_V1` متصل می‌شوند.

جزئیات و محدودیت‌های تست در `CHANGELOG_FA_v5.04.md` آمده است.


## ۱۰) امکانات v5.04

- Trading Mode سه‌حالته: MANUAL / EXTERNAL SIGNALS / STRATEGY.
- تغییر Mode فقط ورودی‌های جدید را از مسیرهای غیرانتخابی مسدود می‌کند؛ پوزیشن‌ها، سفارش‌های معلق و SL/TP موجود دست‌نخورده باقی می‌مانند. سفارش معلق ممکن است پس از تغییر Mode اجرا شود.
- `CLOSE NIXO POSITIONS ONLY` پوزیشن‌های Nixo را می‌بندد و Pending Orderها را حفظ می‌کند. Pending Order حفظ‌شده می‌تواند بعداً اجرا شود.
- ثبت snapshot مدیریتی به ازای پوزیشن برای TP1/TP2/Runner/BE.
- سقف `InpMaxOpenRiskPct` به کنترل مشترک Manual/Strategy/External ارتقا یافته است.
- دکمه `ADVANCED REPORT` خروجی CSV از تاریخچه و پوزیشن‌های باز می‌سازد؛ داشبورد HTML آفلاین با `reporting/generate_report.bat` ساخته می‌شود.
- منابع Telegram، RSS/Atom، X API و TradingView webhook با enable مستقل به صف مشترک `NIXO_SIG_V1` متصل می‌شوند.

جزئیات و محدودیت‌های تست در `CHANGELOG_FA_v5.04.md` آمده است.

---

## حمایت از پروژه

این پروژه رایگان است. اگر برایتان مفید بوده، می‌توانید با اهدای USDT روی شبکه ترون (TRC20) از آن حمایت کنید:

- **USDT (TRC20):** `TUnJwizjDDfsFZcsjfHXedQDoVnhrJyHWU`

> ⚠️ به این آدرس فقط USDT روی شبکه TRON (TRC20) ارسال کنید؛ ارسال توکن یا شبکه دیگر ممکن است باعث از دست رفتن دارایی شود.

- **USDT (BEP20):** `0xfaD4c5F7751e404B395C92221305Df1CF794D370` (فقط روی شبکه BNB Smart Chain)

ارتباط و ابزارهای بیشتر: https://t.me/Nixo_Autotrade

نسخه تجاری با پشتیبانی (**TG Vision MT5 Pro**) از طریق https://t.me/Nixo_Autotrade در دسترس است.

## Support this project

This project is free. If it helped you, you can support it by donating USDT on TRON (TRC20):

- **USDT (TRC20):** `TUnJwizjDDfsFZcsjfHXedQDoVnhrJyHWU`

> ⚠️ Send only USDT-TRC20 on the TRON network to this address. Sending other tokens or using another network may result in permanent loss of funds.

- **USDT (BEP20):** `0xfaD4c5F7751e404B395C92221305Df1CF794D370` (BNB Smart Chain only)

Contact / more tools: https://t.me/Nixo_Autotrade

A commercial, supported edition (**TG Vision MT5 Pro**) is available via https://t.me/Nixo_Autotrade.
