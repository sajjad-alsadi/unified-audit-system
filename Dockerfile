FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends libpango-1.0-0 libpangocairo-1.0-0 libgdk-pixbuf-2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY . /app

RUN addgroup --system uas && adduser --system --ingroup uas uas \
    && mkdir -p /app/staticfiles /app/media && chown -R uas:uas /app
USER uas

RUN SECRET_KEY=$(python3 -c "import secrets;print(secrets.token_urlsafe(48))") \
    FIELD_ENCRYPTION_KEY=$(python3 -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())") \
    SMTP_HOST=build-only.invalid SMTP_TLS=1 \
    python3 manage.py collectstatic --noinput

EXPOSE 8000

# عدد العمال يُضبط بـ WEB_CONCURRENCY (يقرؤه gunicorn) دون إعادة البناء؛ والمهلة 120 ثانية تكفي استيراد
# الملفات وتوليد PDF بدل 30 ثانية الافتراضية التي تقتل العامل أثناءها (ن-48). مهلة قراءة nginx أطول منها.
ENV WEB_CONCURRENCY=3

CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--timeout", "120", "--graceful-timeout", "30", "--access-logfile", "-", "--error-logfile", "-"]
