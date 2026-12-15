#!/usr/bin/env sh
# نسخ احتياطي يومي لقاعدة بيانات النظام (pg_dump) وأدلة العمل في media/ مع ضغط ثم تشفير AES-256
# وملف تجزئة سلامة SHA-256 وأذونات مقيدة واحتفاظ افتراضي 14 يوماً.
# الاستخدام: جدولة في cron كما في docs/deployment.md (قسم النسخ الاحتياطي).
# متغيرات البيئة:
#   COMPOSE_FILE       مسار ملف docker-compose (افتراضي /srv/unified-audit-system/docker-compose.yml)
#   BACKUP_DIR         مجلد النسخ (افتراضي /var/backups/unified-audit-system)
#   RETENTION_DAYS      مدة الاحتفاظ بالأيام (افتراضي 14)
#   POSTGRES_USER/POSTGRES_DB  بيانات الاتصال داخل حاوية db — يجب أن يكون POSTGRES_USER
#                              حساب الإدارة (المالك) وليس دور التطبيق المحدود
#   BACKUP_PASSPHRASE   كلمة سر التشفير؛ إلزامية ما لم يُعطَّل التشفير بـ BACKUP_ENCRYPT=0
#   BACKUP_ENCRYPT      1 (افتراضي) لتشفير النسخة، 0 لتعطيل التشفير عمداً
set -eu
umask 077

COMPOSE_FILE="${COMPOSE_FILE:-/srv/unified-audit-system/docker-compose.yml}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/unified-audit-system}"
MEDIA_DIR="${MEDIA_DIR:-/srv/unified-audit-system/media}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
BACKUP_ENCRYPT="${BACKUP_ENCRYPT:-1}"
STAMP="$(date +%Y%m%d-%H%M%S)"
DUMP_PART="$BACKUP_DIR/.uas-$STAMP.sql.part"
MEDIA_PART="$BACKUP_DIR/.uas-$STAMP.media.part"
GZ_FILE="$BACKUP_DIR/uas-$STAMP.sql.gz"
MEDIA_FILE="$BACKUP_DIR/uas-$STAMP.media.tar.gz"
HASH_FILE="$BACKUP_DIR/uas-$STAMP.sha256"

record_status() {
  op="$1"
  detail="$2"
  docker compose -f "$COMPOSE_FILE" exec -T web python manage.py record_ops_status \
    --component backup --status "$op" --source "scripts/backup.sh" --detail "$detail" >/dev/null 2>&1 || true
}

cleanup() {
  status=$?
  rm -f "$DUMP_PART" "$MEDIA_PART"
  if [ "$status" -ne 0 ]; then
    record_status failed "stamp=$STAMP"
    rm -f "$GZ_FILE" "$GZ_FILE.enc" "$MEDIA_FILE" "$MEDIA_FILE.enc"
  fi
}
trap cleanup EXIT HUP INT TERM

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

# التصريف إلى ملفات مؤقتة أولاً: فشل pg_dump أو الأرشفة يوقف السكربت قبل إنشاء أي نسخة نهائية أو تدوير النسخ القديمة.
docker compose -f "$COMPOSE_FILE" exec -T db \
  pg_dump -U "${POSTGRES_USER:-audit_admin}" "${POSTGRES_DB:-audit_system}" > "$DUMP_PART"

gzip -c "$DUMP_PART" > "$GZ_FILE"
rm -f "$DUMP_PART"

# أرشفة الأدلة من داخل حاوية web حتى تعمل مع وحدة Docker المسماة media لا مسار المضيف؛
# يُخرَج الأرشيف عبر stdout إلى ملف على المضيف لأن BACKUP_DIR غير مركّب داخل الحاوية.
# تعذّر الوصول يوقف النسخ بدل تخطّي أدلة المعالجة بصمت.
if ! docker compose -f "$COMPOSE_FILE" exec -T web test -d /app/media; then
  echo "تعذّر الوصول إلى مجلد الأدلة /app/media داخل حاوية web — توقّف النسخ الاحتياطي." >&2
  exit 1
fi
docker compose -f "$COMPOSE_FILE" exec -T web tar -C /app -cf - media > "$MEDIA_PART"
gzip -c "$MEDIA_PART" > "$MEDIA_FILE"
rm -f "$MEDIA_PART"

if [ "$BACKUP_ENCRYPT" = "1" ]; then
  : "${BACKUP_PASSPHRASE:?يجب ضبط BACKUP_PASSPHRASE لتشفير النسخة الاحتياطية، أو BACKUP_ENCRYPT=0 لتعطيل التشفير عمداً.}"
  openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt \
    -in "$GZ_FILE" -out "$GZ_FILE.enc" -pass env:BACKUP_PASSPHRASE
  rm -f "$GZ_FILE"
  if [ -f "$MEDIA_FILE" ]; then
    openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt \
      -in "$MEDIA_FILE" -out "$MEDIA_FILE.enc" -pass env:BACKUP_PASSPHRASE
    rm -f "$MEDIA_FILE"
  fi
fi

# ملف تجزئة سلامة لكل ملفات هذه النسخة؛ يتحقق منه restore_test.sh قبل أي استعادة.
: > "$HASH_FILE"
for artifact in "$BACKUP_DIR"/uas-"$STAMP".*; do
  [ -f "$artifact" ] || continue
  [ "$artifact" = "$HASH_FILE" ] && continue
  sha256sum "$artifact" >> "$HASH_FILE"
done

find "$BACKUP_DIR" -name "uas-*.sql.gz" -type f -mtime "+$RETENTION_DAYS" -delete
find "$BACKUP_DIR" -name "uas-*.sql.gz.enc" -type f -mtime "+$RETENTION_DAYS" -delete
find "$BACKUP_DIR" -name "uas-*.media.tar.gz" -type f -mtime "+$RETENTION_DAYS" -delete
find "$BACKUP_DIR" -name "uas-*.media.tar.gz.enc" -type f -mtime "+$RETENTION_DAYS" -delete
find "$BACKUP_DIR" -name "uas-*.sha256" -type f -mtime "+$RETENTION_DAYS" -delete

record_status ok "stamp=$STAMP"
