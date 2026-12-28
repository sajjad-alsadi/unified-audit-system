#!/usr/bin/env sh
# إثبات فعلي أن حساب التطبيق لا يستطيع تعديل أو حذف أحداث سجل التدقيق (PRD D4)،
# وأن ما سُحب منه على سجل البريد والتقارير ما زال مسحوباً.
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

# مطابقة لما تسحبه الهجرات correspondence/0003 وcorrespondence/0004 وcorrespondence/0006 وcorrespondence/0007 وreports/0009 وreports/0013 وreports/0015؛ يحرس ذلك tests/test_postgres_scripts.py.
REVOKED="correspondence_entry:DELETE,TRUNCATE,TRIGGER
correspondence_entryfile:UPDATE,DELETE,TRUNCATE,TRIGGER
correspondence_filewithdrawal:UPDATE,DELETE,TRUNCATE,TRIGGER
correspondence_entryparticipant:UPDATE,DELETE,TRUNCATE,TRIGGER
correspondence_registercounter:DELETE,TRUNCATE,TRIGGER
correspondence_lettertemplate:DELETE,TRUNCATE,TRIGGER
correspondence_templateversion:DELETE,TRUNCATE,TRIGGER
correspondence_templateeditor:UPDATE,DELETE,TRUNCATE,TRIGGER
correspondence_gapdismissal:UPDATE,DELETE,TRUNCATE,TRIGGER
correspondence_referral:UPDATE,DELETE,TRUNCATE,TRIGGER
reports_periodicreport:TRUNCATE,TRIGGER
reports_reportpreparer:DELETE,TRUNCATE,TRIGGER
reports_reportcorrection:DELETE,TRUNCATE,TRIGGER"

compose() { docker compose -f "$COMPOSE_FILE" "$@"; }
fail() { echo "فشل التحقق من صلاحيات قاعدة البيانات: $1" >&2; exit 1; }

case "$APP_USER" in
  ""|*[!A-Za-z0-9_]*|[0-9]*)
    fail "POSTGRES_APP_USER must start with a letter or underscore and contain only letters, digits, and underscores"
    ;;
esac

# متغيرات psql (:'app_user') لا تُستبدل داخل -c، فتُمرَّر الاستعلامات التي تستخدمها عبر الإدخال القياسي.
SUPER="$(printf '%s\n' "SELECT coalesce((SELECT rolsuper FROM pg_roles WHERE rolname = :'app_user'), NULL);" | \
  compose exec -T db psql -v ON_ERROR_STOP=1 -U "$ADMIN_USER" -d "$DB_NAME" -v app_user="$APP_USER" -tA)"
if [ -z "$SUPER" ]; then
  fail "دور التطبيق $APP_USER غير موجود في قاعدة البيانات"
fi
[ "$SUPER" = "f" ] || fail "دور التطبيق $APP_USER Superuser"

OWNER="$(compose exec -T db psql -v ON_ERROR_STOP=1 -U "$ADMIN_USER" -d "$DB_NAME" -tA -c \
  "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = 'auditlog_auditevent'::regclass;")"
[ -n "$OWNER" ] || fail "جدول سجل التدقيق غير موجود"
[ "$OWNER" != "$APP_USER" ] || fail "دور التطبيق $APP_USER مالك جدول سجل التدقيق"

PRIVS="$(printf '%s\n' "SELECT has_table_privilege(:'app_user', 'auditlog_auditevent', 'INSERT') || ',' || \
          has_table_privilege(:'app_user', 'auditlog_auditevent', 'UPDATE') || ',' || \
          has_table_privilege(:'app_user', 'auditlog_auditevent', 'DELETE') || ',' || \
          has_table_privilege(:'app_user', 'auditlog_auditevent', 'TRUNCATE') || ',' || \
          has_table_privilege(:'app_user', 'auditlog_auditevent', 'TRIGGER');" | \
  compose exec -T db psql -v ON_ERROR_STOP=1 -U "$ADMIN_USER" -d "$DB_NAME" -v app_user="$APP_USER" -tA)"
[ "$PRIVS" = "true,false,false,false,false" ] || fail "صلاحيات دور التطبيق على سجل التدقيق ليست (INSERT فقط): $PRIVS"

TRIGGER="$(compose exec -T db psql -v ON_ERROR_STOP=1 -U "$ADMIN_USER" -d "$DB_NAME" -tA -c \
  "SELECT count(*) FROM pg_trigger WHERE tgrelid = 'auditlog_auditevent'::regclass AND tgname = 'audit_event_append_only';")"
[ "$TRIGGER" = "1" ] || fail "مُحفِِّز append-only غير موجود على جدول سجل التدقيق"

if compose exec -T db psql -v ON_ERROR_STOP=1 -U "$APP_USER" -d "$DB_NAME" -c \
  "UPDATE auditlog_auditevent SET event_code = event_code WHERE false;" >/dev/null 2>&1; then
  fail "نجح UPDATE على سجل التدقيق بحساب التطبيق"
fi
if compose exec -T db psql -v ON_ERROR_STOP=1 -U "$APP_USER" -d "$DB_NAME" -c \
  "DELETE FROM auditlog_auditevent WHERE false;" >/dev/null 2>&1; then
  fail "نجح DELETE على سجل التدقيق بحساب التطبيق"
fi
if compose exec -T db psql -v ON_ERROR_STOP=1 -U "$APP_USER" -d "$DB_NAME" -c \
  "BEGIN; TRUNCATE auditlog_auditevent; ROLLBACK;" >/dev/null 2>&1; then
  fail "نجح TRUNCATE على سجل التدقيق بحساب التطبيق"
fi

# has_table_privilege بقائمة صلاحيات تجيب بنعم إن بقيت واحدة منها.
for ITEM in $REVOKED; do
  TABLE="${ITEM%%:*}"
  HELD="$(printf '%s\n' "SELECT has_table_privilege(:'app_user', 'public.$TABLE', '${ITEM#*:}');" | \
    compose exec -T db psql -v ON_ERROR_STOP=1 -U "$ADMIN_USER" -d "$DB_NAME" -v app_user="$APP_USER" -tA)"
  [ "$HELD" = "f" ] || fail "دور التطبيق $APP_USER يملك صلاحية من (${ITEM#*:}) على $TABLE"
done

echo "حصانة سجل التدقيق مؤكَّدة: دور التطبيق $APP_USER بلا UPDATE/DELETE/TRUNCATE ولا ملكية، والمُحفِِّز append-only قائم. وصلاحياته المسحوبة على سجل البريد والتقارير ما زالت مسحوبة."
