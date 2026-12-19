# -*- coding: utf-8 -*-
"""اختبارات وحدة ultra_core + اختبارات استيراد bot.py (بدون أي شبكة أو تيليجرام حقيقي)."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# نهيّئ بيئة اختبار قبل استيراد bot.py (الملف الواحد)
import tempfile as _tempfile  # noqa: E402

_TEST_DATA = Path(_tempfile.mkdtemp(prefix="ultra_test_"))
os.environ["BOT_TOKEN"] = "123456:UNIT-TEST-TOKEN"
os.environ["BOT_DATA_DIR"] = str(_TEST_DATA)
os.environ["OWNER_ID"] = "123456789"
# قيم فاضية موجودة بالفعل = dotenv مش هيحمّل قيم .env الحقيقية أثناء الاختبار
os.environ["PASSWORD_ENCRYPTION_KEY"] = ""
os.environ["PASSWORD_ENCRYPTION_KEY_OLD"] = ""
os.environ["BOT_TOKEN_OLD"] = ""

import bot as ultra_core  # noqa: E402


# ==============================================================================
#  PasswordCipher
# ==============================================================================
def test_fernet_roundtrip_and_key_file(tmp_path):
    cipher = ultra_core.PasswordCipher(tmp_path, bot_token="123:AAA")
    assert cipher.available, cipher.error
    blob = cipher.encrypt("s3cr3t-P@ss")
    assert blob.startswith("fernet:v1:")
    assert cipher.decrypt(blob) == "s3cr3t-P@ss"
    assert (tmp_path / "secret.key").is_file()
    # نفس المفتاح يُستخدم بعد إعادة التهيئة
    cipher2 = ultra_core.PasswordCipher(tmp_path, bot_token="مختلف-تماماً")
    assert cipher2.decrypt(blob) == "s3cr3t-P@ss"


def test_fernet_key_is_independent_of_bot_token(tmp_path):
    env = {"PASSWORD_ENCRYPTION_KEY": "my-own-passphrase"}
    c1 = ultra_core.PasswordCipher(tmp_path, bot_token="token-A", env=env)
    c2 = ultra_core.PasswordCipher(tmp_path, bot_token="token-B", env=env)
    assert c1.available and c2.available
    blob = c1.encrypt("pw")
    assert c2.decrypt(blob) == "pw"


def _legacy_encrypt(password: str, token: str) -> str:
    key = hashlib.sha256(token.encode()).digest()
    raw = password.encode("utf-8")
    return base64.b64encode(bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))).decode()


def test_legacy_xor_decrypt_and_migration(tmp_path):
    token = "759:OLD"
    legacy = _legacy_encrypt("كلمة-سر-123", token)
    cipher = ultra_core.PasswordCipher(tmp_path, bot_token=token)
    assert cipher.is_legacy(legacy)
    assert cipher.decrypt(legacy) == "كلمة-سر-123"
    # الفشل يرجع نص فاضي مش استثناء
    assert cipher.decrypt("not-base64!!!") == ""
    # توكن مختلف من غير مفتاح قديم لا يفك التشفير
    other = ultra_core.PasswordCipher(tmp_path / "other", bot_token="different")
    assert other.decrypt(legacy) == ""


def test_legacy_key_from_old_env(tmp_path):
    old_token = "111:OLD"
    legacy = _legacy_encrypt("pw", old_token)
    cipher = ultra_core.PasswordCipher(
        tmp_path, bot_token="222:NEW", env={"BOT_TOKEN_OLD": old_token}
    )
    assert cipher.decrypt(legacy) == "pw"


def test_pycrypto_fallback_is_byte_compatible_with_cryptography(tmp_path, monkeypatch):
    pytest.importorskip("Crypto")
    pytest.importorskip("cryptography")
    from cryptography.fernet import Fernet

    key = Fernet.generate_key()
    py_backend = ultra_core._PyCryptoFernet(key)
    cr_backend = Fernet(key)
    data = "اختبار توافق Fernet 100%".encode("utf-8")

    token_from_py = py_backend.encrypt(data)
    assert cr_backend.decrypt(token_from_py) == data

    token_from_cr = cr_backend.encrypt(data)
    assert py_backend.decrypt(token_from_cr) == data

    # توكن متلاعب فيه يترفض
    tampered = token_from_cr[:-4] + b"AAAA"
    with pytest.raises(ultra_core._InvalidToken):
        py_backend.decrypt(tampered)


def test_cipher_unavailable_raises_clear_error(tmp_path, monkeypatch):
    monkeypatch.setattr(ultra_core, "_Fernet", None)
    monkeypatch.setattr(ultra_core, "_pycrypto_available", lambda: False)
    cipher = ultra_core.PasswordCipher(tmp_path, bot_token="x")
    assert not cipher.available
    assert "cryptography" in cipher.error or "pycryptodome" in cipher.error
    with pytest.raises(ultra_core.CryptoUnavailableError):
        cipher.encrypt("pw")


# ==============================================================================
#  المسارات والبيئة
# ==============================================================================
def test_resolve_data_dir_prefers_env(tmp_path):
    target = tmp_path / "custom_data"
    resolved = ultra_core.resolve_data_dir(ROOT, env={"BOT_DATA_DIR": str(target)})
    assert resolved == target.resolve()
    assert target.is_dir()


def test_resolve_data_dir_falls_back_to_writable(tmp_path, monkeypatch):
    monkeypatch.setattr(ultra_core, "is_writable_dir", lambda p: False)
    with pytest.raises(RuntimeError):
        ultra_core.resolve_data_dir(tmp_path, env={})


def test_migrate_legacy_database(tmp_path):
    import sqlite3

    base = tmp_path / "code"
    data = tmp_path / "data"
    base.mkdir()
    data.mkdir()
    src = sqlite3.connect(str(base / "database.db"))
    src.execute("CREATE TABLE t (x INTEGER)")
    src.execute("INSERT INTO t VALUES (42)")
    src.commit()
    src.close()

    assert ultra_core.migrate_legacy_database(base, data) is True
    dst = sqlite3.connect(str(data / "database.db"))
    assert dst.execute("SELECT x FROM t").fetchone()[0] == 42
    dst.close()
    # مش هيعيد النسخ فوق الموجود
    assert ultra_core.migrate_legacy_database(base, data) is False


def test_env_helpers_and_redact_proxy():
    env = {"A": "true", "B": "0", "C": "17", "D": "bad"}
    assert ultra_core.env_bool("A", env=env) is True
    assert ultra_core.env_bool("B", True, env=env) is False
    assert ultra_core.env_bool("MISSING", True, env=env) is True
    assert ultra_core.env_int("C", env=env) == 17
    assert ultra_core.env_int("D", 5, env=env) == 5
    assert ultra_core.env_int("MISSING", 9, env=env) == 9
    red = ultra_core.redact_proxy("http://user:secret@1.2.3.4:8080")
    assert "secret" not in red and "1.2.3.4" in red and "8080" in red
    assert ultra_core.redact_proxy("") == "-"


def test_backoff_delay_bounds():
    for attempt in range(6):
        delay = ultra_core.backoff_delay(attempt, base=0.8, cap=5.0)
        raw = min(5.0, 0.8 * (2 ** attempt))
        assert raw * 0.75 <= delay <= raw * 1.25


def test_extract_form_action_variants():
    base = "https://web.vodafone.com.eg/auth"
    assert (
        ultra_core.extract_form_action('<form action="/login?a=1&amp;b=2">', base)
        == "https://web.vodafone.com.eg/login?a=1&b=2"
    )
    assert (
        ultra_core.extract_form_action("<form method='post' action='https://x.test/f'>", base)
        == "https://x.test/f"
    )
    assert ultra_core.extract_form_action("<form action=relative/path>", base).endswith("/relative/path")
    assert ultra_core.extract_form_action("<div>no form</div>", base) == ""


# ==============================================================================
#  اختبار استيراد bot.py الحقيقي في عملية منفصلة (بدون شبكة)
# ==============================================================================
_BOT_PROBE = textwrap.dedent(
    r"""
    import json, os, sys
    sys.path.insert(0, os.environ["BOT_CODE_DIR"])
    import bot

    out = {}

    # 1) التشفير الجديد
    blob = bot.encrypt_password("Test-Pass-123")
    out["encrypt_prefix"] = blob.startswith("fernet:v1:")
    out["decrypt_ok"] = bot.decrypt_password(blob) == "Test-Pass-123"
    out["cipher_available"] = bot.PASSWORD_CIPHER.available

    # 2) فك الصيغة القديمة (XOR بمفتاح BOT_TOKEN)
    import base64, hashlib
    token = os.environ["BOT_TOKEN"]
    key = hashlib.sha256(token.encode()).digest()
    raw = b"LegacyPass!"
    legacy = base64.b64encode(bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))).decode()
    out["legacy_decrypt"] = bot.decrypt_password(legacy) == "LegacyPass!"

    # 3) حفظ/قراءة كلمة المرور في القاعدة
    bot.save_password(111, "01000000000", "Saved-Pass")
    out["saved_password"] = bot.get_saved_password(111, "01000000000") == "Saved-Pass"

    # 4) تصنيف أخطاء الدخول
    from bot import (
        _classify_keycloak_failure, _InvalidCredentialsError,
        _LoginProtocolError, _MobileLoginForbidden, _TransientLoginError,
    )
    e1 = _classify_keycloak_failure(401, {"error": "invalid_grant", "error_description": "Invalid user credentials"}, "")
    out["c_invalid_grant"] = type(e1).__name__
    e2 = _classify_keycloak_failure(401, None, "<html>blocked</html>")
    out["c_401_no_json"] = type(e2).__name__
    e3 = _classify_keycloak_failure(403, None, "Forbidden")
    out["c_403"] = type(e3).__name__
    e4 = _classify_keycloak_failure(401, {"error": "invalid_grant", "error_description": "Account disabled"}, "")
    out["c_disabled"] = type(e4).__name__
    e5 = _classify_keycloak_failure(503, None, "unavailable")
    out["c_503"] = type(e5).__name__
    e6 = _classify_keycloak_failure(401, {"error": "invalid_grant", "error_description": "Account is not fully set up"}, "")
    out["c_not_setup"] = type(e6).__name__
    e7 = _classify_keycloak_failure(429, None, "Too Many Requests")
    out["c_429"] = type(e7).__name__

    # 5) الجلسات per-thread
    s1 = bot.get_thread_session("api")
    s2 = bot.get_thread_session("api")
    out["session_cached"] = s1 is s2
    out["trust_env_false"] = s1.trust_env is False

    out["db_path"] = str(bot.DB_PATH)
    out["cwd"] = os.getcwd()
    print("PROBE_RESULT=" + json.dumps(out, ensure_ascii=False))
    """
)


_APP_FILES = ("bot.py",)


def _copy_app(dst: Path) -> Path:
    dst.mkdir(parents=True, exist_ok=True)
    for name in _APP_FILES:
        (dst / name).write_bytes((ROOT / name).read_bytes())
    return dst


def test_bot_imports_and_core_behaviour(tmp_path):
    app_dir = _copy_app(tmp_path / "app")
    env = os.environ.copy()
    env.update(
        {
            "BOT_TOKEN": "123456:TEST-TOKEN-NOT-REAL",
            "OWNER_ID": "123456789",
            "BOT_DATA_DIR": str(tmp_path / "data"),
            "BOT_CODE_DIR": str(app_dir),
            "PYTHONIOENCODING": "utf-8",
        }
    )
    proc = subprocess.run(
        [sys.executable, "-c", _BOT_PROBE],
        env=env,
        cwd=str(tmp_path),  # مهم: نتأكد إن البوت مش بيكتب في مجلد الكود
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("PROBE_RESULT=")]
    assert line, proc.stdout + proc.stderr
    res = json.loads(line[-1].split("=", 1)[1])

    assert res["encrypt_prefix"] is True
    assert res["decrypt_ok"] is True
    assert res["cipher_available"] is True
    assert res["legacy_decrypt"] is True
    assert res["saved_password"] is True
    assert res["c_invalid_grant"] == "_InvalidCredentialsError"
    assert res["c_401_no_json"] == "_LoginProtocolError"
    assert res["c_403"] == "_MobileLoginForbidden"
    assert res["c_disabled"] == "_LoginProtocolError"
    assert res["c_503"] == "_TransientLoginError"
    assert res["c_not_setup"] == "_LoginProtocolError"
    assert res["c_429"] == "ValueError"
    assert res["session_cached"] is True
    assert res["trust_env_false"] is True

    data_dir = tmp_path / "data"
    assert Path(res["db_path"]).parent == data_dir.resolve()
    assert (data_dir / "database.db").is_file()
    assert (data_dir / "secret.key").is_file()
    # مفيش أي ملفات بيانات اتكتبت جوه مجلد الكود
    assert not (app_dir / "database.db").exists()
    assert not (app_dir / "ultimate_bot.log").exists()


def test_bot_requires_bot_token(tmp_path):
    app_dir = _copy_app(tmp_path / "app")
    env = os.environ.copy()
    env.pop("BOT_TOKEN", None)
    env["BOT_DATA_DIR"] = str(tmp_path / "data")
    env["PYTHONPATH"] = str(app_dir)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, "-c", "import bot"],
        env=env,
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert proc.returncode != 0
    assert "BOT_TOKEN" in proc.stderr


def test_legacy_database_schema_migrates_added_at_and_tokens(tmp_path):
    """قاعدة قديمة ناقصة أعمدة added_at / current_number / refresh_token لازم تترقّى تلقائياً."""
    import sqlite3

    app_dir = _copy_app(tmp_path / "app")
    legacy = sqlite3.connect(str(app_dir / "database.db"))
    legacy.execute(
        "CREATE TABLE users (telegram_id INTEGER PRIMARY KEY, phone TEXT, access_token TEXT, token_expiry TEXT)"
    )
    legacy.execute(
        "CREATE TABLE saved_numbers (telegram_id INTEGER, number TEXT, account_name TEXT, PRIMARY KEY (telegram_id, number))"
    )
    legacy.execute(
        "INSERT INTO saved_numbers(telegram_id, number, account_name) VALUES (1444139300, '01000000000', 'Legacy')"
    )
    legacy.execute(
        "CREATE TABLE saved_tokens (user_id INTEGER, number TEXT, token TEXT, expiry TEXT, PRIMARY KEY (user_id, number))"
    )
    legacy.commit()
    legacy.close()

    probe = textwrap.dedent(
        """
        import json, sys, os
        sys.path.insert(0, os.environ["BOT_CODE_DIR"])
        import bot
        out = {"before": bot.get_saved_numbers(1444139300)}
        bot.save_number(1444139300, "01011111111", "New")
        out["after"] = bot.get_saved_numbers(1444139300)
        bot.save_user(
            1444139300, "01011111111", "token-1",
            bot.now_cairo() + bot.timedelta(hours=1), "New",
            refresh_token="refresh-1", source="mobile",
        )
        out["refresh"] = bot.get_saved_refresh_token(1444139300, "01011111111")
        out["user"] = bot.get_user(1444139300)
        print("LEGACY_PROBE=" + json.dumps(out, ensure_ascii=False, default=str))
        """
    )
    env = os.environ.copy()
    env.update(
        {
            "BOT_TOKEN": "123456:LEGACY-TEST-TOKEN",
            "OWNER_ID": "123456789",
            "BOT_DATA_DIR": str(tmp_path / "data"),
            "BOT_CODE_DIR": str(app_dir),
            "PYTHONIOENCODING": "utf-8",
        }
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        env=env,
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("LEGACY_PROBE=")]
    assert line, proc.stdout + proc.stderr
    res = json.loads(line[-1].split("=", 1)[1])
    assert res["before"] == ["01000000000"]
    assert res["after"] == ["01000000000", "01011111111"]
    assert res["refresh"]["refresh_token"] == "refresh-1"
    assert res["user"]["phone"] == "01011111111"
    assert res["user"]["account_name"] == "New"


def test_docker_entrypoint_and_railway_config(tmp_path, monkeypatch):
    """نقطة دخول Docker/Railway تشتغل صح، وإعدادات Railway والنشر متطابقة."""
    import importlib.util
    import tomllib

    script = ROOT / "docker-entrypoint.py"
    spec = importlib.util.spec_from_file_location("docker_entrypoint", script)
    assert spec and spec.loader
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)

    # لما البوت شغال أصلاً بمستخدم غير root مفيش أي محاولة chown
    def _fail_chown(*args, **kwargs):
        raise AssertionError("chown should not be called as non-root")

    monkeypatch.setattr(entry.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(entry.os, "chown", _fail_chown)
    entry.ensure_volume_writable(tmp_path / "data")

    called = {}
    monkeypatch.setattr(entry.sys, "argv", ["docker-entrypoint.py", "python", "bot.py"])
    monkeypatch.setattr(entry.os, "execvp", lambda file, args: called.update(file=file, args=args))
    monkeypatch.setenv("BOT_DATA_DIR", str(tmp_path / "data"))
    entry.main()
    assert called == {"file": "python", "args": ["python", "bot.py"]}

    cfg = tomllib.loads((ROOT / "railway.toml").read_text(encoding="utf-8"))
    assert cfg["build"]["builder"] == "DOCKERFILE"
    assert cfg["build"]["dockerfilePath"] == "Dockerfile"
    assert cfg["deploy"]["numReplicas"] == 1
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "docker-entrypoint.py" in dockerfile
    assert "BOT_DATA_DIR=/data" in dockerfile
