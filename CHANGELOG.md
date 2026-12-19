# 📋 سجل التعديلات — ULTIMATE VODAFONE BOT v7.2.0-ULTRA-PRO

> **v7.2.0:** دمج النواة الآمنة مع كود `bot.py` اللي اتصلح فيه الدخول والأزرار والحسابات (القسم الجديد تحت).

**الأساس:** `نسخه_جباره_ULTRA.py` (المرفق من الديسكتوب — 16,583 سطر)
**المجلد:** `BOT-ULTRA-VODFOEN/`

---

## 0) تجهيز Railway (تحديث النشر السحابي)

| # | التعديل | التفاصيل |
|---|---------|----------|
| R1 | `railway.toml` | Railway يبني بالـ `Dockerfile` مباشرة، `numReplicas = 1` (منع `409 Conflict` وتزامن SQLite)، وإعادة تشغيل تلقائية `ON_FAILURE` حتى 10 محاولات |
| R2 | `docker-entrypoint.py` | يبدأ كـ root لحظة قصيرة، يصلّح ملكية `/data` وكل الملفات اللي جواه (قاعدة/لوج/`secret.key`) لـ `botuser`، ثم ينزل الصلاحيات ويعمل `exec` لـ `python bot.py` — يحل مشكلة `Permission denied` على Railway Volumes ويحافظ على إشارات `SIGTERM` |
| R3 | `Dockerfile` | يستخدم `docker-entrypoint.py` مع `ENV BOT_DATA_DIR=/data` و volume لـ `/data`، والبوت نفسه يفضل شغال بمستخدم غير root `botuser` |
| R4 | التوثيق | قسم **Railway** كامل في README: Variables المطلوبة (`BOT_TOKEN` / `OWNER_ID` / `PASSWORD_ENCRYPTION_KEY` / `VODAFONE_PROXY`)، إضافة Volume على `/data`، نسخة واحدة، ومشاكل 403 من فودافون على سيرفرات خارج مصر |
| R5 | الاختبارات | اختبار جديد لنقطة الدخول وإعدادات Railway — الإجمالي 16 اختبار |

---

## 1) إصلاحات الدخول والجلسات (سبب مشكلة Pydroid3 / الموبايل / الاستضافة)

| # | التعديل | قبل | بعد |
|---|---------|-----|-----|
| 1 | تشخيص سبب الرفض بدقة | أي `status == 401` أو `invalid_grant` → «❌ الرقم أو كلمة المرور غلط» | `_classify_keycloak_failure` يفصل: بيانات عميل غلط / 403 حماية / حساب مقفول / حساب محتاج تفعيل / OTP/2FA / شبكة أو سيرفر مشغول / 429 / وأخيراً فقط `invalid_grant + Invalid user credentials` = باسورد غلط |
| 2 | 401 بدون JSON | كان يُعرض «الباسورد غلط» | يُعرض رسالة «رفض 401 بدون رسالة واضحة — غالباً حماية الشبكة/الجهاز» + أول 120 حرف من رد السيرفر في اللوج `[LOGIN] token rejected` |
| 3 | ترميز الفورم | `data=payload` (requests يرمّز latin-1) | `urlencode(payload).encode("utf-8")` — نفس البايتات على كل الأنظمة واللغات |
| 4 | إعادة المحاولة | طلب واحد بلا retry | `_async_request_with_retry`: 3 محاولات + backoff أسّي مع jitter على أخطاء الشبكة/5xx/429 فقط (بدون retry على 401/403) |
| 5 | مسار الويب البديل | `import curl_cffi` مباشر → `ImportError` يوقف الدالة | استيراد محمي + رسالة واضحة لو المكتبة مش متاحة على Pydroid3 + دعم `VODAFONE_PROXY` + استخراج `action` من الفورم بـ regex يدعم كل أشكال التنصيص و `allow_redirects` + كشف OTP (428) |
| 6 | تجديد الجلسة | كان يكرر المحاولة بالباسورد المحفوظ حتى لو مرفوض | `_InvalidCredentialsError` → يمسح الباسورد المحفوظ فوراً ويمنع قفل الحساب من المحاولات المتكررة |

## 2) الأمان والتشفير

| # | التعديل | التفاصيل |
|---|---------|----------|
| 7 | إزالة التوكن والمالك المكتوبين في الكود | `BOT_TOKEN` و `OWNER_ID` من `.env`/البيئة فقط — البوت يرفض الإقلاع برسالة واضحة لو `BOT_TOKEN` ناقص |
| 8 | تشفير كلمات المرور | من XOR + Base64 بمفتاح مشتق من `BOT_TOKEN` → **Fernet** (AES-128-CBC + HMAC-SHA256) بمفتاح مستقل `PASSWORD_ENCRYPTION_KEY` أو `secret.key` بصلاحيات 600 |
| 9 | ترحيل تلقائي | فك تشفير صيغة XOR القديمة (بمفتاح `BOT_TOKEN` الحالي + `BOT_TOKEN_OLD` + `PASSWORD_ENCRYPTION_KEY_OLD`) ثم إعادة تشفيرها Fernet تلقائياً عند الإقلاع (`migrate_legacy_passwords`) |
| 10 | بديل تشفير لـ Pydroid3 | `_PyCryptoFernet` متوافق بايت-ببايت مع Fernet باستخدام PyCryptodome لو `cryptography` مش متاحة |
| 11 | `SSL_VERIFY` | من `verify=False` الثابت → `SSL_VERIFY` من البيئة (الافتراضي `true`) في `requests` و `aiohttp` |
| 12 | بروكسي نظيف | `trust_env=False` افتراضياً + `TRUST_ENV_PROXY` اختياري + `VODAFONE_PROXY` فقط + تجاهل SOCKS لو PySocks مش متثبتة برسالة تحذير |
| 13 | بيانات عملاء فودافون | قابلة للتعديل من `VODAFONE_CLIENT_ID_MAIN/SECRET` و `..._DISCOUNT` |

## 3) الاستقرار على Pydroid3 / Termux / VPS / Docker

| # | التعديل | التفاصيل |
|---|---------|----------|
| 14 | مجلد بيانات قابل للكتابة | `resolve_data_dir`: `BOT_DATA_DIR` ← (لو فيه `database.db` جنب `bot.py` بيكمل عليه) ← `/data` ← Pydroid الخاص `/data/user/0/ru.iiec.pydroid3/files/ultimate_vodafone_bot` ← `~/.local/share/ultimate_vodafone_bot` ← `<code>/data` ← `<code>` ← temp |
| 15 | ترحيل القاعدة القديمة | `migrate_legacy_database`: لو `database.db` موجودة جوار `bot.py` تُنسخ تلقائياً بـ SQLite Backup API لمجلد البيانات الجديد (مرة واحدة) |
| 16 | اللوج | بدل `FileHandler` وقت الاستيراد بدون حماية → `setup_logging` يهيّئ stdout/stderr UTF-8 بـ `errors="replace"` + fallback للكونسول لو الملف غير قابل للكتابة + `logging.raiseExceptions=False` |
| 17 | قاعدة البيانات | `init_db()` محمي بـ try/except مع رسالة واضحة + `PRAGMA journal_mode=WAL` مرة واحدة في الإقلاع بدل كل اتصال + `busy_timeout=30000` + `synchronous=NORMAL` |
| 18 | تسريب الاتصالات | 7 مواضع كانت `with get_db_connection()` بدون إغلاق → `with _DBSession()` تغلق الاتصال فعلياً (commit/rollback/close) |
| 19 | الجلسات لكل Thread | إزالة `HTTP_SESSION`/`WEB_HTTP_SESSION` العامّة → `get_thread_session("api"|"web")` جلسة لكل Thread مع pool 100 اتصال و Retry للـ GET/HEAD/OPTIONS |
| 20 | المنطقة الزمنية | `datetime.now(timezone.utc)` بدل `utcnow()` المهجورة + `tzdata` في requirements لكل الأنظمة |
| 21 | الإيقاف الرشيق | `_run_application` يستمع لـ SIGTERM/SIGINT/SIGBREAK ويقفل الـ updater و `app` و `aiohttp` بشكل نظيف (systemd/Docker/Termux) |
| 22 | رسالة خطأ الإقلاع | `SystemExit(2)` لو `BOT_TOKEN` ناقص، `SystemExit(3)` لو قاعدة البيانات فشلت — `start.sh`/`run.bat` ما يعيدوش المحاولة على أخطاء الإعدادات |

## 4) ملفات جديدة

- `bot.py` — **الملف الواحد**: البوت + النواة المدمجة (env، مسارات، لوج، تشفير Fernet + بديل PyCryptodome، ترحيل القديم، backoff، form parser، ووضع `--doctor`)
- `requirements.txt` — مع `cryptography` و `pycryptodome` و `python-dotenv` و `tzdata` و `certifi`
- `.env.example` + `.env` (جاهز بالتوكن والمفتاح — **لا ترفعه على أي مكان عام**)
- `Dockerfile` + `docker-entrypoint.py` + `docker-compose.yml` (مستخدم غير root + إصلاح صلاحيات `/data` ثم النزول لـ `botuser` + volume)
- `railway.toml` — إعدادات Railway (Dockerfile، نسخة واحدة، إعادة تشغيل تلقائية عند الفشل) ودليل نشر Railway كامل في README
- `deploy/vodafone-bot.service` — systemd مع `Restart=always` و `SIGTERM`
- `start.sh` (تشغيل + إعادة تشغيل تلقائية لـ Termux/Linux) / `run.sh` / `run.bat`
- `tests/test_ultra_core.py` — 16 اختبار (تشفير، ترحيل قديم، ترقية الجداول الناقصة، مسارات، refresh_token، backoff، regex، استيراد bot.py وتصنيف الأخطاء، نقطة دخول Docker وإعداد Railway)

## 5) ملاحظات أمنية

- ⚠️ **دوّر `BOT_TOKEN` من @BotFather فوراً** — التوكن القديم كان مكتوب داخل الكود المرفق وهو مكشوف لأي شخص حصل على الملف.
- ⚠️ بعد تدوير التوكن الجديد، حدّثه في `.env` على كل الأجهزة (الكمبيوتر + الموبايل + الاستضافة).
- كلمات المرور القديمة في قاعدة موجودة هتتفك تلقائياً بالتوكن القديم — لو غيّرت التوكن قبل أول تشغيل للنسخة الجديدة، حط التوكن القديم في `BOT_TOKEN_OLD` عشان الترحيل ينجح.
- وحدات الـ OTP الجماعي والـ anti-ban لم يتم تطويرها ولم تُعدّل (خارج النطاق).

## 6) الدمج في ملف واحد + تجهيز للنشر على GitHub

- **دمج `ultra_core.py` و `doctor.py` داخل `bot.py`** — البوت بقى ملف واحد (`bot.py` فقط) ووضع الفحص بقى `python bot.py --doctor`.
- إضافة `SECURITY.md` و `.gitattributes` وتوسيع `.gitignore` (يمنع رفع `.env` وأي `*.key` وقواعد البيانات واللوجات والحزم).
- إضافة GitHub Actions workflow (`.github/workflows/ci.yml`) لتشغيل الاختبارات تلقائياً على Python 3.11 و 3.12.
- إعادة كتابة `README.md` بجدول محتويات، شرح المعمارية، جدول استكشاف أخطاء، وخطوات الرفع الآمن على GitHub.
- التحقق: لا يوجد أي `BOT_TOKEN` أو سلسلة شبيهة بالتوكن داخل أي ملف مسموح برفعه؛ `.env` الحقيقي محلي فقط.

## 7) غير مغطّى (يحتاج معلومات إضافية)

- **OTP/2FA التفاعلي:** لو رد فودافون فعلاً طلب تحقق (428 أو `not fully set up`) البوت يوضّح ذلك برسالة واضحة، لكن إدخال الكود جوه البوت نفسه يحتاج نقاط نهاية OTP من فودافون (غير متاحة في الكود الأصلي).
- **refresh_token:** تمت إضافته بالفعل وحفظه في `saved_tokens` مع `source`، ويُستخدم الأول في تجديد الجلسة قبل الباسورد.


---

# 🚀 تحديث v7.2.0-ULTRA-PRO — إصلاح شامل للبوت التشغيلي

## 1) إصلاحات قاعدة البيانات (سبب أخطاء `no such column`)

| # | المشكلة | الحل |
|---|---------|------|
| 1 | `sqlite3.OperationalError: no such column: added_at` عند `/start` | ترقية تلقائية لكل الجداول القديمة قبل أي استعلام: `_ensure_column` يضيف `saved_numbers.added_at` وأي أعمدة ناقصة في `users` / `saved_tokens` / `saved_passwords` وغيرها |
| 2 | قواعد قديمة بدون PRIMARY KEY/UNIQUE على `(telegram_id, number)` | تنظيف التكرارات + إنشاء UNIQUE INDEX تلقائياً عشان `ON CONFLICT` يشتغل صح |
| 3 | صفوف قديمة بدون `added_at` | تعبئتها تلقائياً بوقت الإقلاع |
| 4 | `refresh_token` و `source` ناقصين | إضافتهم في `saved_tokens` مع حفظهم في `save_user` / `save_token` وترحيلهم تلقائياً |

## 2) إصلاح تسجيل الدخول والجلسات

- محرك دخول جديد: تطبيع أرقام الموبايل (مسافات / `+20` / `0020` / أرقام عربية)، محاولات متعددة لمسار التطبيق، ومسار ويب بديل (Authorization Code) عبر `curl_cffi` مع fallback لـ `requests`.
- تصنيف دقيق لأخطاء فودافون: باسورد غلط فعلاً / 401 بدون JSON / حساب مقفول / حساب محتاج تفعيل / OTP / 403 حماية / 429 / أعطال شبكة — بدل ما كل الأخطاء تظهر «الباسورد غلط».
- حفظ الجلسة أولاً قبل جلب اسم العميل؛ لو جلب الاسم فشل أو اتأخر الجلسة ما بتضيعش.
- تجديد تلقائي عبر `refresh_token` الأول، ثم الباسورد المحفوظ كبديل، مع قفل لكل `(مستخدم، رقم)` ومنع تسجيل دخول متكرر.
- الباسورد الغلط في شاشة طلب الباسورد ما بيمسحش الباسورد القديم المحفوظ.
- مسح الباسورد المحفوظ تلقائياً لو فودافون رفضته فعلاً (`invalid_credentials`) لمنع قفل الحساب.

## 3) إدارة الحسابات والأزرار

- `get_user` يحترم `current_number` النشط ويحمّل توكن واسم نفس الحساب فقط — ممنوع تسريب توكن حساب لحساب تاني.
- `set_current_number` تبديل ذري (توكن + صلاحية + اسم) أو تفريغ التوكن لو مفيش جلسة.
- قائمة الحسابات: ✅ للحساب الحالي، 🔑 لجلسة جاهزة، وأزرار حذف وتبديل وإضافة.
- حذف الحساب النشط بيبدّل تلقائياً لأول حساب تاني فيه جلسة صالحة، أو يفتح شاشة الدخول.
- استقبال رقم الموبايل مباشرة في الشات يبدأ إضافة/دخول حساب.
- تسجيل الخروج يمسح الجلسة الحالية بس ويحتفظ بالحسابات المحفوظة.
- إصلاح `answer_callback` ليرسل الإجابة مرة واحدة فقط مع إظهار Alert صح.
- استرجاع قسم «تحويل النظام» (`sys_normal14` / `sys_slow14` / `sys_debt21000`) وإصلاح `action_ora`.
- `UI_ITEMS` محدّث و `safe_truncate` يحسب وحدات UTF-16 وفحص طول الرسالة قبل الإرسال.

## 4) الأداء والتحمّل

- SQLite: `busy_timeout=30000` قبل أي قفل، WAL يُفعّل مرة واحدة، `synchronous=NORMAL`، `foreign_keys=ON`، وإغلاق فعلي لكل اتصال.
- `aiohttp` pool أكبر (limit 200 / per-host 60) و PTB `connection_pool_size=48` و `get_updates_read_timeout=40` لو مدعومة.
- جلسات `requests` منفصلة لكل Thread (pool 100) مع إعادة المحاولة للأعطال المؤقتة.
- تشغيل نظيف مع إيقاف رشيق عند `SIGTERM/SIGINT` (Docker / Railway / systemd / Termux).

## 5) الأمان والنشر

- `bot.py` بقى يقرأ `BOT_TOKEN` و `OWNER_ID` من `.env` أو متغيرات البيئة فقط — مفيش توكن مكتوب في الكود.
- تشفير كلمات المرور Fernet (مع بديل PyCryptodome) وترحيل تلقائي من XOR القديم.
- `BOT_DATA_DIR` و `resolve_data_dir` و `migrate_legacy_database` لتشغيل موحّد على Pydroid / Termux / VPS / Docker / Railway.
- كل ملفات النشر (`Dockerfile` / `docker-compose.yml` / `start.sh` / `run.sh` / `run.bat` / `deploy/vodafone-bot.service` / CI) متوافقة مع `bot.py` الجديد.
