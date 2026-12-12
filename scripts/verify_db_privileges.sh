#!/usr/bin/env sh
# إثبات فعلي أن حساب التطبيق لا يستطيع تعديل أو حذف أحداث سجل التدقيق (PRD D4).
# يُنفَّذ على خادم الإنتاج بعد النشر وبعد كل استعادة من نسخة احتياطية:
#   POSTGRES_USER=audit_admin POSTGRES_APP_USER=audit_app scripts/verify_db_privileges.sh
# المتغيرات:
#   COMPOSE_FILE       مسار docker-compose (افتراضي /srv/unified-audit-system/docker-compose.yml)
#   POSTGRES_USER      حساب إدارة قاعدة البيانات (المالك — يقرأ الصلاحيات الفعلية)
#   POSTGRES_APP_USER  دور التطبيق المحدود (يُجرَّب عليه UPDATE وDELETE فعلياً)
#   POSTGRES_DB        اسم قاعدة البيانات (افتراضي audit_system)
set -eu

COMPOSE_FILE="${COMPOSE_FILE:-/srv/unified-audit-system/docker-compose.yml}"
ADMIN_USER="${POSTGRES_USER:-audit_admin}"
APP_USER="${POSTGRES_APP_USER:-audit_app}"
DB_NAME="${POSTGRES_DB:-audit_system}"
DC="docker compose -f $COMPOSE_FILE"

fail() { echo "فشل التحقق من حصانة سجل التدقيق: $1" >&2; exit 1; }

SUPER="$( $DC exec -T db psql -U "$ADMIN_USER" -d "$DB_NAME" -tA -c \
  "SELECT coalesce((SELECT rolsuper FROM pg_roles WHERE rolname = '$APP_USER'), NULL);")"
if [ -z "$SUPER" ]; then
  fail "دور التطبيق $APP_USER غير موجود في قاعدة البيانات"
fi
[ "$SUPER" = "f" ] || fail "دور التطبيق $APP_USER Superuser"

OWNER="$( $DC exec -T db psql -U "$ADMIN_USER" -d "$DB_NAME" -tA -c \
  "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = 'auditlog_auditevent'::regclass;")"
[ "$OWNER" != "$APP_USER" ] || fail "دور التطبيق $APP_USER مالك جدول سجل التدقيق"

PRIVS="$( $DC exec -T db psql -U "$ADMIN_USER" -d "$DB_NAME" -tA -c \
  "SELECT has_table_privilege('$APP_USER', 'auditlog_auditevent', 'INSERT') || ',' || \
          has_table_privilege('$APP_USER', 'auditlog_auditevent', 'UPDATE') || ',' || \
          has_table_privilege('$APP_USER', 'auditlog_auditevent', 'DELETE');")"
[ "$PRIVS" = "t,f,f" ] || fail "صلاحيات دور التطبيق على سجل التدقيق ليست (INSERT فقط): $PRIVS"

TRIGGER="$( $DC exec -T db psql -U "$ADMIN_USER" -d "$DB_NAME" -tA -c \
  "SELECT count(*) FROM pg_trigger WHERE tgrelid = 'auditlog_auditevent'::regclass AND tgname = 'audit_event_append_only';")"
[ "$TRIGGER" = "1" ] || fail "مُحفِِّز append-only غير موجود على جدول سجل التدقيق"

if $DC exec -T db psql -U "$APP_USER" -d "$DB_NAME" -c \
  "UPDATE auditlog_auditevent SET event_code = event_code WHERE false;" >/dev/null 2>&1; then
  fail "نجح UPDATE على سجل التدقيق بحساب التطبيق"
fi
if $DC exec -T db psql -U "$APP_USER" -d "$DB_NAME" -c \
  "DELETE FROM auditlog_auditevent WHERE false;" >/dev/null 2>&1; then
  fail "نجح DELETE على سجل التدقيق بحساب التطبيق"
fi

echo "حصانة سجل التدقيق مؤكَّدة: دور التطبيق $APP_USER بلا UPDATE/DELETE ولا ملكية، والمُحفِِّز append-only قائم."
