#!/usr/bin/env bash
# تشغيل مباشر مرة واحدة (من غير حلقة إعادة تشغيل) — للاستخدام مع systemd / screen / tmux
set -eu
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python}"
if [ -x "venv/bin/python" ]; then PYTHON_BIN="venv/bin/python"; fi
if [ -x ".venv/bin/python" ]; then PYTHON_BIN=".venv/bin/python"; fi

export PYTHONUNBUFFERED=1
exec "$PYTHON_BIN" bot.py
