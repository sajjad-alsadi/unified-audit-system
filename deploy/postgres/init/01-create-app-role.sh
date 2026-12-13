#!/bin/sh
# إنشاء دور التطبيق محدود الصلاحيات عند تهيئة قاعدة البيانات الأولى (PRD D4).
# تُنفِّذه صورة postgres الرسمية تلقائياً من /docker-entrypoint-initdb.d/ بأول تشغيل
# لحاوية db، بصفة حساب الإدارة POSTGRES_USER (المالك/SUPERUSER).
#
# حساب الإدارة (POSTGRES_USER): مالك قاعدة البيانات — يُستخدم للترحيلات وpg_dump فقط.
# دور التطبيق (POSTGRES_APP_USER): يشغّله Django وقت التشغيل — بلا SUPERUSER
# وبلا CREATE على المخطط، وصلاحياته DML على جداول التطبيق فقط.
# سحب UPDATE/DELETE على جدول سجل التدقيق يتم لاحقاً بترحيل
# apps/auditlog/migrations/0006_restrict_app_role.py لأن الجداول لا وجود لها بعد هنا.
set -eu

APP_USER="${POSTGRES_APP_USER:-}"
APP_PASSWORD="${POSTGRES_APP_PASSWORD:-}"
if [ -z "$APP_USER" ] || [ -z "$APP_PASSWORD" ]; then
  echo "يجب ضبط POSTGRES_APP_USER و POSTGRES_APP_PASSWORD لإنشاء دور التطبيق محدود الصلاحيات" >&2
  exit 1
fi
if [ "$APP_USER" = "$POSTGRES_USER" ]; then
  echo "يجب أن يختلف POSTGRES_APP_USER عن حساب الإدارة POSTGRES_USER" >&2
  exit 1
fi

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<EOSQL
SET log_statement = 'none';
CREATE ROLE "$APP_USER" LOGIN PASSWORD '$APP_PASSWORD' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE "$POSTGRES_DB" TO "$APP_USER";
GRANT USAGE ON SCHEMA public TO "$APP_USER";
ALTER DEFAULT PRIVILEGES FOR ROLE "$POSTGRES_USER" IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "$APP_USER";
ALTER DEFAULT PRIVILEGES FOR ROLE "$POSTGRES_USER" IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO "$APP_USER";
EOSQL
