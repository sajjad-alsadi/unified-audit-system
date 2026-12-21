#!/usr/bin/env bash
# نسخ احتياطي يومي لقاعدة بيانات النظام (pg_dump) وأدلة العمل في media/ مع ضغط وتشفير مصادَق عليه
# (OpenPGP المتماثل AES-256 مع رمز كشف التعديل MDC عبر gpg) وملف تجزئة سلامة SHA-256 وأذونات مقيدة
# واحتفاظ افتراضي 14 يوماً.
# الاستخدام: جدولة في cron كما في docs/deployment.md (قسم النسخ الاحتياطي).
# متغيرات البيئة:
#   COMPOSE_FILE          مسار ملف docker-compose (افتراضي /srv/unified-audit-system/docker-compose.yml)
#   BACKUP_DIR            مجلد النسخ (افتراضي /var/backups/unified-audit-system)
#   RETENTION_DAYS        مدة الاحتفاظ بالأيام (افتراضي 14)
#   POSTGRES_USER/POSTGRES_DB  بيانات الاتصال داخل حاوية db — يجب أن يكون POSTGRES_USER
#                              حساب الإدارة (المالك) وليس دور التطبيق المحدود
#   BACKUP_DB_KEY_FILE    ملف عبارة مرور تشفير قاعدة البيانات (افتراضي /etc/unified-audit-system/backup-db.key)
#   BACKUP_MEDIA_KEY_FILE ملف عبارة مرور تشفير الأدلة (افتراضي /etc/unified-audit-system/backup-media.key)
# ضوابط (م-31، م-32، POL-IS06):
#   - لا يُكتب أي محتوى نصي واضح على القرص: pg_dump|gzip|gpg وtar|gzip|gpg في أنبوب واحد مع pipefail.
#   - التشفير إلزامي؛ BACKUP_ENCRYPT=0 يُرفض فشلاً بدل إنتاج نسخة غير مشفرة بحالة «ناجح».
#   - عبارات المرور من ملفات يملكها المستخدم المشغِّل (root) بأذونات 600/400 لا من سطر crontab أو البيئة،
#     وعبارة مستقلة لكل من القاعدة والأدلة (فصل المفاتيح).
set -euo pipefail
umask 077

COMPOSE_FILE="${COMPOSE_FILE:-/srv/unified-audit-system/docker-compose.yml}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/unified-audit-system}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
BACKUP_DB_KEY_FILE="${BACKUP_DB_KEY_FILE:-/etc/unified-audit-system/backup-db.key}"
BACKUP_MEDIA_KEY_FILE="${BACKUP_MEDIA_KEY_FILE:-/etc/unified-audit-system/backup-media.key}"
STAMP="$(date +%Y%m%d-%H%M%S)"
DB_PART="$BACKUP_DIR/.uas-$STAMP.sql.gz.gpg.part"
MEDIA_PART="$BACKUP_DIR/.uas-$STAMP.media.tar.gz.gpg.part"
DB_FILE="$BACKUP_DIR/uas-$STAMP.sql.gz.gpg"
MEDIA_FILE="$BACKUP_DIR/uas-$STAMP.media.tar.gz.gpg"
HASH_FILE="$BACKUP_DIR/uas-$STAMP.sha256"
GNUPGHOME=""

record_status() {
  op="$1"
  detail="$2"
  docker compose -f "$COMPOSE_FILE" exec -T web python manage.py record_ops_status \
    --component backup --status "$op" --source "scripts/backup.sh" --detail "$detail" >/dev/null 2>&1 || true
}

cleanup() {
  status=$?
  rm -f "$DB_PART" "$MEDIA_PART"
  if [ -n "$GNUPGHOME" ]; then
    rm -rf "$GNUPGHOME"
  fi
  if [ "$status" -ne 0 ]; then
    record_status failed "stamp=$STAMP"
    rm -f "$DB_FILE" "$MEDIA_FILE" "$HASH_FILE"
  fi
}
trap cleanup EXIT HUP INT TERM

die() {
  echo "$1" >&2
  exit 1
}

if [ "${BACKUP_ENCRYPT:-1}" != "1" ]; then
  die "تعطيل تشفير النسخ الاحتياطية غير مسموح (BACKUP_ENCRYPT=${BACKUP_ENCRYPT}) — توقّف النسخ الاحتياطي."
fi
if [ -n "${BACKUP_PASSPHRASE:-}" ]; then
  die "BACKUP_PASSPHRASE لم يعد مقبولاً لأنه يظهر في crontab وبيئة العمليات؛ استخدم BACKUP_DB_KEY_FILE وBACKUP_MEDIA_KEY_FILE."
fi
command -v gpg >/dev/null 2>&1 || die "أداة gpg غير مثبتة على الخادم — لا يمكن التشفير المصادَق عليه."

check_key_file() {
  key="$1"
  [ -f "$key" ] || die "ملف مفتاح النسخ الاحتياطي غير موجود: $key"
  [ -s "$key" ] || die "ملف مفتاح النسخ الاحتياطي فارغ: $key"
  [ "$(stat -c %u "$key")" = "$(id -u)" ] || die "ملف المفتاح $key يجب أن يملكه المستخدم المشغِّل للنسخ."
  mode="$(stat -c %a "$key")"
  case "$mode" in
    400|600) ;;
    *) die "أذونات ملف المفتاح $key هي $mode؛ المطلوب 600 أو 400 (لا قراءة للمجموعة أو الآخرين)." ;;
  esac
}
check_key_file "$BACKUP_DB_KEY_FILE"
check_key_file "$BACKUP_MEDIA_KEY_FILE"
if cmp -s "$BACKUP_DB_KEY_FILE" "$BACKUP_MEDIA_KEY_FILE"; then
  die "عبارة مرور القاعدة وعبارة مرور الأدلة متطابقتان؛ المطلوب مفتاح مستقل لكل منهما."
fi

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
GNUPGHOME="$(mktemp -d "${TMPDIR:-/tmp}/uas-backup-gnupg.XXXXXX")"
export GNUPGHOME

encrypt_to() {
  # يقرأ stdin ويكتب نصاً مشفراً فقط: AES-256 مع MDC، فيُكشف أي تعديل عند فك التشفير.
  gpg --batch --yes --no-tty --quiet --pinentry-mode loopback \
    --passphrase-file "$1" --symmetric --cipher-algo AES256 \
    --s2k-mode 3 --s2k-digest-algo SHA512 --s2k-count 65011712 \
    --compress-algo none --output "$2"
}

# القاعدة: تيار واحد مشفّر؛ فشل pg_dump أو الضغط أو التشفير يوقف السكربت (pipefail) قبل أي نسخة نهائية أو تدوير.
docker compose -f "$COMPOSE_FILE" exec -T db \
  pg_dump -U "${POSTGRES_USER:-audit_admin}" "${POSTGRES_DB:-audit_system}" \
  | gzip -c | encrypt_to "$BACKUP_DB_KEY_FILE" "$DB_PART"

# أرشفة الأدلة من داخل حاوية web حتى تعمل مع وحدة Docker المسماة media لا مسار المضيف؛
# يُمرَّر الأرشيف عبر stdout مباشرة إلى التشفير. تعذّر الوصول يوقف النسخ بدل تخطّي الأدلة بصمت.
if ! docker compose -f "$COMPOSE_FILE" exec -T web test -d /app/media; then
  die "تعذّر الوصول إلى مجلد الأدلة /app/media داخل حاوية web — توقّف النسخ الاحتياطي."
fi
docker compose -f "$COMPOSE_FILE" exec -T web tar -C /app -cf - media \
  | gzip -c | encrypt_to "$BACKUP_MEDIA_KEY_FILE" "$MEDIA_PART"

mv "$DB_PART" "$DB_FILE"
mv "$MEDIA_PART" "$MEDIA_FILE"

# ملف تجزئة سلامة لكل ملفات هذه النسخة؛ يتحقق منه restore_test.sh قبل أي استعادة.
: > "$HASH_FILE"
for artifact in "$DB_FILE" "$MEDIA_FILE"; do
  sha256sum "$artifact" >> "$HASH_FILE"
done

# التدوير يشمل الصيغ القديمة (.enc وغير المشفرة) حتى تنقضي مدة احتفاظها.
for pattern in "uas-*.sql.gz" "uas-*.sql.gz.enc" "uas-*.sql.gz.gpg" \
  "uas-*.media.tar.gz" "uas-*.media.tar.gz.enc" "uas-*.media.tar.gz.gpg" "uas-*.sha256"; do
  find "$BACKUP_DIR" -name "$pattern" -type f -mtime "+$RETENTION_DAYS" -delete
done

record_status ok "stamp=$STAMP"
