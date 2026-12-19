FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Africa/Cairo

WORKDIR /app

# تثبيت المكتبات الأول (يتخزن في الكاش لو requirements ما اتغيرش)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot.py docker-entrypoint.py ./

# البوت بيحفظ القاعدة واللوج ومفتاح التشفير في /data (Persistent Disk / Volume)
RUN mkdir -p /data && useradd --create-home --uid 1000 botuser && chown -R botuser:botuser /data /app
ENV BOT_DATA_DIR=/data
VOLUME ["/data"]

# نقطة الدخول تبدأ كـ root لتصلح ملكية الـ volume (مهم على Railway) ثم تنزل لـ botuser
# متغيرات البيئة (BOT_TOKEN / OWNER_ID ...) تتضبط من لوحة الاستضافة أو docker-compose
ENTRYPOINT ["python", "docker-entrypoint.py"]
CMD ["python", "bot.py"]
