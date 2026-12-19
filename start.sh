#!/usr/bin/env bash
# تشغيل البوت على Termux / Linux مع إعادة تشغيل تلقائية عند أي كراش.
# الاستخدام: bash start.sh
set -u
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python}"
if [ -x "venv/bin/python" ]; then PYTHON_BIN="venv/bin/python"; fi
if [ -x ".venv/bin/python" ]; then PYTHON_BIN=".venv/bin/python"; fi

if [ -z "${BOT_TOKEN:-}" ] && [ ! -f .env ]; then
  echo "⚠️ مفيش ملف .env ولا متغير BOT_TOKEN."
  echo "انسخ .env.example إلى .env وحط BOT_TOKEN و OWNER_ID الأول."
  exit 2
fi

export PYTHONUNBUFFERED=1
export PYTHONDONTWRITEBYTECODE=1

while true; do
  echo "[start.sh] ▶️ تشغيل البوت $(date '+%Y-%m-%d %H:%M:%S')"
  "$PYTHON_BIN" bot.py
  code=$?
  if [ "$code" -eq 0 ]; then
    echo "[start.sh] ✅ البوت اتقفل بشكل طبيعي."
    exit 0
  fi
  if [ "$code" -eq 2 ] || [ "$code" -eq 3 ]; then
    echo "[start.sh] ❌ خطأ إعدادات/قاعدة بيانات (كود $code) — راجع الرسالة فوق. مش هيعيد المحاولة."
    exit "$code"
  fi
  echo "[start.sh] ⚠️ البوت وقع (كود $code) — إعادة تشغيل بعد 5 ثوانٍ..."
  sleep 5
done
