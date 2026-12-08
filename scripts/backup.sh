#!/usr/bin/env sh
# نسخ احتياطي يومي لقاعدة بيانات النظام (pg_dump) مع ضغط ثم تشفير AES-256 وأذونات مقيدة واحتفاظ افتراضي 14 يومًا.
# الاستخدام: جدولة في cron كما في docs/deployment.md (قسم النسخ الاحتياطي).
# متغيرات البيئة:
#   COMPOSE_FILE       مسار ملف docker-compose (افتراضي /srv/unified-audit-system/docker-compose.yml)
#   BACKUP_DIR         مجلد النسخ (افتراضي /var/backups/unified-audit-system)
#   RETENTION_DAYS      مدة الاحتفاظ بالأيام (افتراضي 14)
#   POSTGRES_USER/POSTGRES_DB  بيانات الاتصال داخل حاوية db
#   BACKUP_PASSPHRASE   كلمة سر التشفير؛ إلزامية ما لم يُعطَّل التشفير بـ BACKUP_ENCRYPT=0
#   BACKUP_ENCRYPT      1 (افتراضي) لتشفير النسخة، 0 لتعطيل التشفير عمدًا
set -eu
umask 077

COMPOSE_FILE="${COMPOSE_FILE:-/srv/unified-audit-system/docker-compose.yml}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/unified-audit-system}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
BACKUP_ENCRYPT="${BACKUP_ENCRYPT:-1}"
STAMP="$(date +%Y%m%d-%H%M%S)"
DUMP_PART="$BACKUP_DIR/.uas-$STAMP.sql.part"
GZ_FILE="$BACKUP_DIR/uas-$STAMP.sql.gz"
ENC_FILE="$GZ_FILE.enc"

cleanup() { rm -f "$DUMP_PART"; }
trap cleanup EXIT HUP INT TERM

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

# التصريف إلى ملف مؤقت أولًا: فشل pg_dump يوقف السكربت قبل إنشاء أي نسخة نهائية أو تدوير النسخ القديمة.
docker compose -f "$COMPOSE_FILE" exec -T db \
  pg_dump -U "${POSTGRES_USER:-audit_app}" "${POSTGRES_DB:-audit_system}" > "$DUMP_PART"

gzip -c "$DUMP_PART" > "$GZ_FILE"
rm -f "$DUMP_PART"

if [ "$BACKUP_ENCRYPT" = "1" ]; then
  : "${BACKUP_PASSPHRASE:?يجب ضبط BACKUP_PASSPHRASE لتشفير النسخة الاحتياطية، أو BACKUP_ENCRYPT=0 لتعطيل التشفير عمدًا.}"
  openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt \
    -in "$GZ_FILE" -out "$ENC_FILE" -pass env:BACKUP_PASSPHRASE
  rm -f "$GZ_FILE"
fi

find "$BACKUP_DIR" -name "uas-*.sql.gz" -type f -mtime "+$RETENTION_DAYS" -delete
find "$BACKUP_DIR" -name "uas-*.sql.gz.enc" -type f -mtime "+$RETENTION_DAYS" -delete
