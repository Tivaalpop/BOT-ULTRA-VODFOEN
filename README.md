# ⚡ ULTIMATE VODAFONE BOT — v7.2.0-ULTRA-PRO

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20Android%20%7C%20Docker%20%7C%20Railway-informational)
![Tests](https://img.shields.io/badge/tests-16%20passed-brightgreen)

بوت تيليجرام لخدمات فودافون، مبني على `نسخه_جباره_ULTRA.py` ومُصلَّح جذرياً ليعمل بنفس السلوك على **Windows / Linux / macOS / Android (Pydroid3 & Termux) / VPS / Docker / Railway**.

> 📄 التقرير التشخيصي الكامل: [`../ULTRA_LOGIN_DIAGNOSIS.md`](../ULTRA_LOGIN_DIAGNOSIS.md) — وسجل التعديلات: [`CHANGELOG.md`](CHANGELOG.md)

---

> ## ⚠️ تحذير أمني مهم
> - **`bot.py` لا يحتوي على أي توكن** — التوكن يُقرأ من `.env` أو من متغيرات بيئة الاستضافة فقط.
> - **لا ترفع ملف `.env` على GitHub أبداً** — فيه `BOT_TOKEN` الحقيقي. ملف `.gitignore` مستثنيه بالفعل.
> - التوكن القديم كان مكتوباً داخل الكود الأصلي ومكشوفاً — **دوّره من [@BotFather](https://t.me/BotFather) فوراً** (`/revoke` ثم `/token`).
> - شغّل **نسخة واحدة فقط** بنفس التوكن (كمبيوتر + استضافة معاً = `409 Conflict` من تيليجرام).

---

## 📑 المحتويات

- [المميزات](#-المميزات)
- [هيكل المشروع](#-هيكل-المشروع)
- [التشغيل السريع](#-التشغيل-السريع)
  - [Pydroid3 (أندرويد)](#-pydroid3-أندرويد)
  - [Termux](#-termux)
  - [VPS — Ubuntu/Debian (systemd)](#️-vps--ubuntudebian-systemd)
  - [Railway](#-railway)
  - [Docker](#-docker)
  - [Windows](#-windows)
- [الإعدادات (.env)](#️-الإعدادات-env)
- [طريقة عمل تسجيل الدخول](#-طريقة-عمل-تسجيل-الدخول)
- [الأمان والتشفير](#-الأمان-والتشفير)
- [استكشاف الأخطاء](#-استكشاف-الأخطاء)
- [الاختبارات](#-الاختبارات)
- [الرفع على GitHub بأمان](#-الرفع-على-github-بأمان)

---

## ✨ المميزات

- **ملف واحد للبوت** (`bot.py`) — كل النواة المساعدة (env، مسارات، لوج، تشفير، backoff) مدمجة جواه.
- **دخول ذكي مع تشخيص دقيق:** يفصل بين الباسورد الغلط فعلاً، ورفض الحماية 403، والحساب المقفول، وOTP/التحقق، وأخطاء الشبكة، و429.
- **إعادة محاولة تلقائية** مع backoff أسّي + jitter لأخطاء الشبكة/5xx/429 فقط (بدون retry على 401/403).
- **مسار ويب بديل** عند رفض مسار التطبيق بـ 403 (عبر `curl_cffi` إن وُجدت، مع رسالة واضحة لو مش متاحة على الموبايل).
- **تشفير Fernet** (AES-128-CBC + HMAC-SHA256) بمفتاح مستقل عن `BOT_TOKEN` + بديل متوافق بـ `pycryptodome` + ترحيل تلقائي لكلمات المرور القديمة (XOR).
- **مسارات بيانات قابلة للكتابة تلقائياً** على Pydroid3 / Termux / Docker / VPS.
- **لوج آمن UTF-8** لا ينهار بسبب الترميز أو الصلاحيات + وضع فحص `python bot.py --doctor`.
- **SQLite محسّن:** WAL يُفعّل مرة واحدة في الإقلاع، `busy_timeout`، وبدون تسريب اتصالات.
- **إيقاف رشيق** عند `SIGTERM/SIGINT` + تشغيل تلقائي مع إعادة تشغيل بعد الكراش (`start.sh` / `run.bat` / systemd / Docker / Railway).
- **جاهز للاستضافة على Railway:** `railway.toml` + `Dockerfile` + `docker-entrypoint.py` (يصلح صلاحيات الـ volume تلقائياً ثم يشغّل البوت بمستخدم غير root) + دليل نشر خطوة بخطوة تحت.
- **جلسات لكل Thread** + كاش + rate limiting + إدارة حسابات متعددة بدون إعادة تشغيل.
- **ترقية تلقائية لقواعد البيانات القديمة:** إضافة أي أعمدة ناقصة (`added_at` / `current_number` / `refresh_token` / `source`...) قبل أي استعلام — حل جذري لأخطاء `no such column` على القواعد القديمة.
- **جلسات بدون تسجيل خروج:** حفظ `refresh_token` وتجديد الجلسة بيه الأول قبل الباسورد، مع أقفال لكل رقم ومنع تسريب توكن حساب لحساب تاني.
- **إدارة حسابات متعددة بسهولة:** تبديل فوري بين الحسابات، إضافة رقم مباشرة من الشات، حذف الحساب النشط مع تبديل تلقائي لحساب فيه جلسة صالحة، وقائمة حسابات موضّحة (✅ الحالي / 🔑 جلسة جاهزة).
- **أزرار Inline موثوقة:** `answer_callback` مرة واحدة فقط مع إظهار التنبيهات (Alert) بشكل صحيح.
- **قسم تحويل النظام:** 14 قرش / نظام عادي / حذف المديونية من القائمة.
- **16 اختبار تلقائي** + GitHub Actions CI.

---

## 📁 هيكل المشروع

| الملف | الوظيفة | مطلوب للتشغيل؟ |
|---|---|---|
| `bot.py` | **البوت الكامل في ملف واحد** (الكود الأصلي + الإصلاحات + النواة) | ✅ |
| `.env` | التوكن والمالك ومفتاح التشفير وباقي الإعدادات — **سري، غير مرفوع على Git** | ✅ |
| `.env.example` | نموذج المتغيرات للنشر | للنشر |
| `requirements.txt` | المكتبات المطلوبة | عند التثبيت |
| `start.sh` | تشغيل + إعادة تشغيل تلقائية (Termux / Linux) | اختياري |
| `run.sh` / `run.bat` | تشغيل مباشر (Linux / Windows) | اختياري |
| `Dockerfile` + `docker-compose.yml` + `docker-entrypoint.py` | نشر Docker بمستخدم غير root و volume لـ `/data` (صلاحيات الـ volume تتصلح تلقائياً) | للـ Docker / Railway |
| `railway.toml` | إعدادات Railway (Dockerfile + نسخة واحدة + إعادة تشغيل تلقائية) | لـ Railway |
| `deploy/vodafone-bot.service` | خدمة systemd مع `Restart=always` و `SIGTERM` | للـ VPS |
| `tests/test_ultra_core.py` | الاختبارات التلقائية | للتطوير |
| `.github/workflows/ci.yml` | تشغيل الاختبارات تلقائياً على GitHub | GitHub |
| `README.md` / `CHANGELOG.md` / `SECURITY.md` | التوثيق | — |

> **على Pydroid3 محتاج فعلياً ملفين بس في فولدر واحد:** `bot.py` + `.env`.

---

## 🚀 التشغيل السريع

### 📱 Pydroid3 (أندرويد)

1. انسخ `bot.py` و `.env` إلى فولدر واحد على الموبايل (مثلاً `Download/BOT-ULTRA-VODFOEN`).
2. Pydroid3 → **Pip** → ثبّت:
   ```
   python-telegram-bot>=21.6,<22.0
   requests
   urllib3
   aiohttp
   python-dotenv
   pycryptodome
   tzdata
   certifi
   ```
   - `cryptography` اختيارية — لو فشل تثبيتها البوت يستخدم `pycryptodome` كبديل متوافق 100% لتشفير Fernet.
   - `curl-cffi` اختيارية — مطلوبة فقط لو فودافون رفضت مسار التطبيق بـ 403. من غيرها يظهر للمستخدم رسالة واضحة. **المسار الأساسي مش محتاجها.**
3. من Terminal جوه Pydroid3:
   ```bash
   cd /sdcard/Download/BOT-ULTRA-VODFOEN
   python bot.py --doctor   # فحص سريع للبيئة والمكتبات
   python bot.py            # تشغيل البوت
   ```
4. عشان يفضل شغال: Pydroid3 → **Run in background** + **Disable battery optimization** لـ Pydroid3 من إعدادات الأندرويد.

### 💻 Termux

```bash
pkg update && pkg upgrade -y
pkg install -y python clang rust binutils libffi openssl
cd ~/BOT-ULTRA-VODFOEN
python -m venv venv && source venv/bin/activate
pip install --upgrade pip wheel
pip install -r requirements.txt      # لو curl-cffi فشلت: ثبّت باقي الحزم بدونها
python bot.py --doctor
bash start.sh                        # تشغيل + إعادة تشغيل تلقائية
```

تشغيل دائم في الخلفية:
```bash
termux-wake-lock
nohup bash start.sh >> run.log 2>&1 &
```

### ☁️ VPS — Ubuntu/Debian (systemd)

```bash
sudo apt update && sudo apt install -y python3 python3-venv python3-pip tzdata
sudo mkdir -p /opt/vodafone-bot && sudo cp -r BOT-ULTRA-VODFOEN/* /opt/vodafone-bot/
cd /opt/vodafone-bot
sudo python3 -m venv venv
sudo venv/bin/pip install --upgrade pip && sudo venv/bin/pip install -r requirements.txt
sudo useradd --system --home /opt/vodafone-bot --shell /usr/sbin/nologin botuser || true
sudo mkdir -p /opt/vodafone-bot/data
sudo chown -R botuser:botuser /opt/vodafone-bot
sudo cp deploy/vodafone-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now vodafone-bot
sudo systemctl status vodafone-bot
sudo journalctl -u vodafone-bot -f
```

- **مهم:** فودافون بترفض غالباً IPs الداتاسنتر/خارج مصر بـ 403. لو الاستضافة خارج مصر ضع بروكسي مصري في `.env`:
  `VODAFONE_PROXY=http://user:pass@ip:port` (يُستخدم تلقائياً في مساري التطبيق والويب).

### 🚂 Railway

المستودع جاهز للنشر على Railway مباشرة (`railway.toml` + `Dockerfile` + `docker-entrypoint.py`).

1. من [Railway](https://railway.com) → **New Project** → **Deploy from GitHub repo** → اختار `Tivaalpop/BOT-ULTRA-VODFOEN` (فرع `main`).
2. Railway هيكتشف الـ `Dockerfile` تلقائياً من `railway.toml` — **متغيّرش Start Command**.
3. من تبويب **Variables** ضيف:
   - `BOT_TOKEN` = توكن البوت من @BotFather
   - `OWNER_ID` = آي دي حسابك في تيليجرام
   - `PASSWORD_ENCRYPTION_KEY` = مفتاح Fernet (مستحسن جداً — لو سيبته فاضي هيتولّد في `/data/secret.key`، وبالتالي مربوط بالـ volume)
   - `VODAFONE_PROXY` = بروكسي مصري (مستحسن جداً — سيرفرات Railway خارج مصر وفودافون غالباً بترد 403)
   - `SSL_VERIFY=true` و `TRUST_ENV_PROXY=false` (القيم الافتراضية)
   - ⚠️ **ما تحطش `BOT_DATA_DIR`** — الـ Dockerfile ظابطها `/data` بالفعل، ولو غيّرتها لازم تحط الـ Volume على نفس المسار.
4. من **Settings → Volumes** (أو زر **+ Volume** في الخدمة) اضغط **Add Volume** وحدد **Mount path = `/data`**.
   - ده مهم جداً: القاعدة `database.db` واللوج و`secret.key` لازم يكونوا على الـ volume عشان يفضلوا بعد أي Redeploy.
   - `docker-entrypoint.py` بيشتغل أول مرة كـ root عشان يصلّح ملكية الـ volume لـ `botuser`، وبعدين يشغّل `bot.py` بمستخدم غير root — فمفيش مشكلة `Permission denied` على `/data`.
5. **Settings → Deploy:** خلي عدد النسخ (**Replicas**) = **1** (نسختين بنفس التوكن = `409 Conflict`، وSQLite مش بيحب التزامن). **مش محتاج** تعمل Public Domain أو Port — البوت Worker شغال بـ Long Polling.
6. اضغط **Deploy** واتابع **Deployments → View Logs** (أول سطر هتلاقي `[entrypoint]` لو محتاج صلاحيات، وبعدها لوج البوت). تقدر تتأكد إن `/data` شغال من اللوج أو من `BOT_DATA_DIR`.

- **اختبر قبل النشر (اختياري):** من Railway CLI أو Shell: `python bot.py --doctor`.
- **لو ظهر 403 من فودافون:** ضيف `VODAFONE_PROXY` مصري في Variables وأعد النشر — غالباً ده السبب لأن IPs Railway خارج مصر.
- **لو البيانات بتضيع بعد كل نشر:** اتأكد إن الـ Volume متضاف على `/data` بالظبط، وإن `numReplicas = 1`.
- **أمان:** متحطش `.env` في GitHub — كل الأسرار تتحط في Railway Variables بس.

### 🐳 Docker

```bash
# ضع BOT_TOKEN و OWNER_ID و PASSWORD_ENCRYPTION_KEY في .env
docker compose up -d --build
docker compose logs -f
docker compose down            # إيقاف رشيق (SIGTERM ثم 20 ثانية)
```

- البيانات (قاعدة + لوج + `secret.key`) محفوظة في volume `bot_data` على `/data`.
- الحاوية تبدأ بـ `docker-entrypoint.py` (كـ root لحظة قصيرة) يصلّح ملكية `/data` ثم يشغّل البوت بمستخدم غير root `botuser` — نفس الفكرة مطلوبة على Railway.

### 🪟 Windows

```bat
pip install -r requirements.txt
python bot.py --doctor
run.bat
```
أو مباشرة `python bot.py`.

---

## ⚙️ الإعدادات (.env)

| المتغير | الوصف |
|---|---|
| `BOT_TOKEN` | توكن البوت من BotFather (**مطلوب**) |
| `OWNER_ID` | آي دي المالك في تيليجرام (**مطلوب**) |
| `PASSWORD_ENCRYPTION_KEY` | مفتاح Fernet لتشفير كلمات المرور (لو فاضي يتولّد في `<DATA_DIR>/secret.key`) |
| `BOT_TOKEN_OLD` / `PASSWORD_ENCRYPTION_KEY_OLD` | مفاتيح قديمة لفك تشفير كلمات المرور القديمة أثناء الترحيل فقط |
| `BOT_DATA_DIR` | مجلد البيانات (اختياري — ولو موجود `database.db` جنب `bot.py` بيكمل عليه تلقائياً) |
| `SSL_VERIFY` | `true` افتراضياً — لا تخليها `false` إلا لضرورة |
| `TRUST_ENV_PROXY` | `false` افتراضياً (يفضل كده على السيرفرات) |
| `VODAFONE_PROXY` | بروكسي فودافون (يفضل مصري) |
| `VODAFONE_CLIENT_SECRET_MAIN` / `..._DISCOUNT` | بيانات عملاء فودافون (اختياري) |

**أولوية قراءة التوكن:** متغيرات بيئة الاستضافة ← ملف `.env` اللي جنب `bot.py` ← رفض الإقلاع برسالة واضحة (`SystemExit 2`).

---

## 🔄 طريقة عمل تسجيل الدخول

```
طلب تسجيل الدخول (رقم + باسورد)
        │
        ▼
POST mobile.vodafone.com.eg (password grant — AnaVF)
        │
        ├── 200 ✅ ─────────────────► حفظ التوكن + الجلسة
        │
        ├── 403 🚫 ──────────────────► مسار الويب البديل (Authorization Code + curl_cffi)
        │                                  ├── 200 ✅ ─► حفظ الجلسة
        │                                  └── غيره ──► رسالة واضحة (curl_cffi ناقصة / IP محجوب / OTP)
        │
        ├── 401 + invalid_grant ────► «❌ الرقم أو كلمة المرور غلط» (بس لو Invalid user credentials)
        ├── 401 بدون JSON ──────────► «رفض 401 بدون رسالة واضحة — غالباً حماية الشبكة/الجهاز»
        ├── مقفول / محتاج تفعيل / OTP ► رسالة مخصصة لكل حالة
        └── 0 / 5xx / 429 ──────────► إعادة محاولة تلقائية (3 مرات + backoff) ← ثم رسالة الشبكة
```

- سطر تشخيص آمن لكل رفض في اللوج: `[LOGIN] token rejected phone=... status=... error=... desc=... raw=...` (بدون باسورد أو توكن).
- لو الباسورد المحفوظ رجع مرفوض (`invalid_grant`)، يُمحى فوراً لمنع قفل الحساب من المحاولات المتكررة.

---

## 🔐 الأمان والتشفير

- **Fernet** (AES-128-CBC + HMAC-SHA256) عبر `cryptography`، وبديل متوافق بايت-ببايت `_PyCryptoFernet` عبر `pycryptodome` لو `cryptography` مش متاحة (مثلاً Pydroid3).
- المفتاح مستقل تماماً عن `BOT_TOKEN`: من `PASSWORD_ENCRYPTION_KEY` أو `<DATA_DIR>/secret.key` بصلاحيات `600`.
- الصيغة القديمة (Base64 + XOR بمفتاح مشتق من التوكن) تُفك للترحيل فقط ثم يُعاد تشفيرها Fernet تلقائياً عند الإقلاع (`migrate_legacy_passwords`).
- `SSL_VERIFY=true` افتراضياً في `requests` و `aiohttp` (بدون `verify=False` ثابت).
- بروكسي نظيف: `trust_env=False` افتراضياً + `VODAFONE_PROXY` فقط + تجاهل SOCKS لو PySocks مش متثبتة بتحذير.
- لا تُطبع التوكنات أو كلمات المرور في اللوج أبداً.

---

## 🩺 استكشاف الأخطاء

### لو ظهرت رسالة «❌ الرقم أو كلمة المرور غلط» على Pydroid3

النسخة القديمة كانت بتحوّل **أي 401** (حتى لو جاي من WAF/حماية الشبكة بدون JSON) لرسالة «الباسورد غلط». النسخة الجديدة:

- ما بتقولش «الباسورد غلط» إلا لو فودافون فعلاً ردت `{"error":"invalid_grant","error_description":"Invalid user credentials"}`.
- بتسجّل في `ultimate_bot.log` سطر `[LOGIN] token rejected ...` (بدون باسورد أو توكن) — ابعت السطر ده لو المشكلة استمرت.
- بتعيد المحاولة تلقائياً 3 مرات على أخطاء الشبكة مع انتظار متزايد.

نصايح سريعة لو لسه بترفض:
- جرّب على **بيانات الموبايل (شبكة مصرية)** مش Wi-Fi/VPN، واقفل أي VPN.
- سجّل دخول مرة من **تطبيق فودافون الرسمي** على نفس الجهاز، وبعدين جرّب فوراً من البوت.
- تأكد إن `.env` مش فيه `HTTP_PROXY` قديم ولا `VODAFONE_PROXY` غلط.

### جدول الأخطاء الشائعة

| الأعراض | السبب المحتمل | الحل |
|---|---|---|
| `BOT_TOKEN غير موجود` | `.env` مش جنب `bot.py` أو متغير البيئة مش مضبوط | انسخ `.env.example` إلى `.env` وحط التوكن |
| `Crypto: مش متاح ❌` | لا `cryptography` ولا `pycryptodome` | ثبّت `pycryptodome` (يكفي) |
| `Timezone: مش متاح ❌` | حزمة `tzdata` مش مثبتة | `pip install tzdata` |
| `Conflict` / البوت يقطع | نسختين شغالين بنفس التوكن | اقفل النسخة التانية |
| `403` من فودافون | IP استضافة أجنبي / حماية | `VODAFONE_PROXY` مصري أو شبكة موبايل مصرية |
| `database is locked` | ضغط عالي على القاعدة | النسخة تستخدم WAL مرة واحدة + `busy_timeout` 30 ثانية |
| البيانات بتضيع بعد Redeploy على Railway | مفيش Volume على `/data` أو أكتر من Replica | Settings → Volumes → Mount path `/data` + `numReplicas = 1` |
| `Permission denied` على `/data` | الـ volume ملك root | الـ `docker-entrypoint.py` يصلحها تلقائياً — تأكد إنك مش مستخدم Entrypoint تاني |
| `curl_cffi unavailable` | مش متاحة على Pydroid3 | مش مطلوبة للمسار الأساسي؛ تُثبت على VPS/Termux/Railway |

### فحص البيئة

```bash
python bot.py --doctor
```
يطبع نسخة بايثون، حالة `.env`، `DATA_DIR`، التشفير، المنطقة الزمنية، حالة كل مكتبة، البروكسي، وآخر 10 أسطر من اللوج — **بدون طباعة أي أسرار**.

---

## 🧪 الاختبارات

```bash
pip install pytest
python -m pytest tests -q
```

تغطي: تشفير Fernet وفك التشفير، توافق البديل PyCryptodome مع `cryptography`، فك صيغة XOR القديمة، مسارات البيانات، ترحيل القاعدة القديمة وترقية الجداول الناقصة (`added_at` / `refresh_token`)، حفظ وتجديد `refresh_token`، backoff، regex الفورم، استيراد `bot.py` فعلياً وكتابة القاعدة في مجلد البيانات (مش مجلد الكود)، تصنيف كل ردود فودافون، ومنع الإقلاع بدون توكن.

- ملف اختبار رفع GitHub: `.github/workflows/ci.yml` يشغّل الاختبارات تلقائياً على Python 3.11 و 3.12.

---

## 📤 الرفع على GitHub بأمان

**الملفات المسموح رفعها:**

```
bot.py  .env.example  requirements.txt  README.md  CHANGELOG.md  SECURITY.md
Dockerfile  docker-entrypoint.py  docker-compose.yml  railway.toml
start.sh  run.sh  run.bat  .gitignore  .gitattributes
deploy/vodafone-bot.service
tests/test_ultra_core.py
.github/workflows/ci.yml
```

**ممنوع رفعها نهائياً** (موجودة في `.gitignore`):

```
.env            ← فيه التوكن الحقيقي والمفتاح
secret.key      ← مفتاح التشفير
database.db*    ← قاعدة بيانات المستخدمين
*.log           ← اللوج
data/           ← مجلد البيانات
```

خطوات سريعة:
1. أنشئ Repository جديد على GitHub (Public أو Private).
2. **Upload files** واسحب الملفات المسموحة أعلاه فقط — أو استخدم GitHub Desktop.
3. بعد الرفع، افتح `.env.example` وتأكد إنه لا يحتوي أي قيم سرية.
4. ⚠️ لو رفعت `.env` بالغلط: احذفه فوراً من الريبو، **ودوّر التوكن من BotFather فوراً** (الحذف من Git مش بيمسحه من التاريخ).

---

## 📝 ملاحظات

- **النطاق:** تم التركيز على الدخول والجلسات والتشفير والمسارات واللوج والشبكة والأداء والنشر. وحدات إرسال OTP الجماعي للغير (`SPAM_SERVICES`) والـ anti-ban لم يتم تطويرها أو تحسينها.
- **OTP التفاعلي:** البوت يكتشف طلب OTP ويعرض رسالة واضحة، لكن إدخال الكود داخل البوت يحتاج نقاط نهاية إضافية من فودافون غير موجودة في الكود الأصلي.
- **الحساب الواحد:** التوكن/الجلسة لكل مستخدم تيليجرام تُحفظ في `saved_tokens` و `saved_passwords` (مشفرة 72 ساعة) والتبديل بين الأرقام شغال بدون إعادة تشغيل.
