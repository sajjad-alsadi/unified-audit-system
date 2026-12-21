#!/bin/sh
# إنشاء دور التطبيق محدود الصلاحيات عند تهيئة قاعدة البيانات الأولى (PRD D4).
# تُنفِّذه صورة postgres الرسمية تلقائياً من /docker-entrypoint-initdb.d/ بأول تشغيل
# لحاوية db، بصفة حساب الإدارة POSTGRES_USER (المالك/SUPERUSER).
#
# حساب الإدارة (POSTGRES_USER): مالك قاعدة البيانات — يُستخدم للترحيلات وpg_dump فقط.
# دور التطبيق (POSTGRES_APP_USER): يشغّله Django وقت التشغيل — بلا SUPERUSER
# وبلا CREATE على المخطط، وصلاحياته DML على جداول التطبيق فقط.
# سحب UPDATE/DELETE على جدول سجل التدقيق يتم لاحقاً بترحيل
# apps/auditlog/migrations/0007_enforce_app_role_restrictions.py لأن الجداول لا وجود لها بعد هنا.
set -eu

APP_USER="${POSTGRES_APP_USER:-}"
APP_PASSWORD="${POSTGRES_APP_PASSWORD:-}"
ADMIN_USER="${POSTGRES_USER:-}"
DB_NAME="${POSTGRES_DB:-}"
if [ -z "$APP_USER" ] || [ -z "$APP_PASSWORD" ]; then
  echo "يجب ضبط POSTGRES_APP_USER و POSTGRES_APP_PASSWORD لإنشاء دور التطبيق محدود الصلاحيات" >&2
  exit 1
fi
if [ -z "$ADMIN_USER" ] || [ -z "$DB_NAME" ]; then
  echo "يجب ضبط POSTGRES_USER و POSTGRES_DB" >&2
  exit 1
fi
case "$APP_USER" in
  ""|*[!A-Za-z0-9_]*|[0-9]*)
    echo "POSTGRES_APP_USER must start with a letter or underscore and contain only letters, digits, and underscores" >&2
    exit 1
    ;;
esac
if [ "$APP_USER" = "$ADMIN_USER" ]; then
  echo "يجب أن يختلف POSTGRES_APP_USER عن حساب الإدارة POSTGRES_USER" >&2
  exit 1
fi

export POSTGRES_APP_PASSWORD="$APP_PASSWORD"
psql -v ON_ERROR_STOP=1 --username "$ADMIN_USER" --dbname "$DB_NAME" \
  -v app_user="$APP_USER" -v db_name="$DB_NAME" -v admin_user="$ADMIN_USER" <<'EOSQL'
SET log_statement = 'none';
\getenv app_password POSTGRES_APP_PASSWORD
CREATE ROLE :"app_user" LOGIN PASSWORD :'app_password' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db_name" TO :"app_user";
GRANT USAGE ON SCHEMA public TO :"app_user";
ALTER DEFAULT PRIVILEGES FOR ROLE :"admin_user" IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_user";
ALTER DEFAULT PRIVILEGES FOR ROLE :"admin_user" IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO :"app_user";
EOSQL
