#!/usr/bin/env sh
# اختبار استعادة فعلي موثّق (POL-IS06): يتحقق من ملف السلامة ثم يستعيد آخر نسخة احتياطية
# في حاوية PostgreSQL مؤقتة معزولة، ويقيس زمن الاستعادة RTO ويفشل عند أي تلف.
# الاستخدام (شهرياً وفق docs/deployment.md): sudo scripts/restore_test.sh
# متغيرات البيئة:
#   BACKUP_DIR         مجلد النسخ (افتراضي /var/backups/unified-audit-system)
#   RESTORE_IMAGE      صورة PostgreSQL المعزولة (افتراضي postgres:16-alpine — نفس صورة الإنتاج)
#   RESTORE_DB         اسم القاعدة داخل الحاوية المؤقتة (افتراضي audit_system)
#   BACKUP_DB_KEY_FILE    ملف عبارة مرور القاعدة للنسخ الحالية .gpg (افتراضي /etc/unified-audit-system/backup-db.key)
#   BACKUP_MEDIA_KEY_FILE ملف عبارة مرور الأدلة للنسخ الحالية .gpg (افتراضي /etc/unified-audit-system/backup-media.key)
#   BACKUP_PASSPHRASE     للنسخ القديمة .enc (openssl) فقط حتى تنقضي مدة احتفاظها
#   RESTORE_OWNER      دور مالك الكائنات في النسخة (افتراضي audit_admin — حساب الإدارة)
#   RESTORE_APP_USER   دور التطبيق المحدود المذكور في أوامر GRANT داخل النسخة (افتراضي audit_app)
#   RTO_MAX_SECONDS    الحد الأقصى المقبول لزمن الاستعادة (افتراضي 14400 = 4 ساعات وفق PRD 11)
set -eu
umask 077

COMPOSE_FILE="${COMPOSE_FILE:-/srv/unified-audit-system/docker-compose.yml}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/unified-audit-system}"
RESTORE_IMAGE="${RESTORE_IMAGE:-postgres:16-alpine}"
RESTORE_DB="${RESTORE_DB:-audit_system}"
RESTORE_OWNER="${RESTORE_OWNER:-audit_admin}"
RESTORE_APP_USER="${RESTORE_APP_USER:-audit_app}"
RTO_MAX_SECONDS="${RTO_MAX_SECONDS:-14400}"
BACKUP_DB_KEY_FILE="${BACKUP_DB_KEY_FILE:-/etc/unified-audit-system/backup-db.key}"
BACKUP_MEDIA_KEY_FILE="${BACKUP_MEDIA_KEY_FILE:-/etc/unified-audit-system/backup-media.key}"
CONTAINER="uas-restore-test-$$"
NETWORK="uas-restore-net-$$"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/uas-restore-test.XXXXXX")"
START="$(date +%s)"

cleanup() {
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
  docker network rm "$NETWORK" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT HUP INT TERM

record_status() {
  op="$1"
  detail="$2"
  docker compose -f "$COMPOSE_FILE" exec -T web python manage.py record_ops_status \
    --component restore_test --status "$op" --source "scripts/restore_test.sh" --detail "$detail" >/dev/null 2>&1 || true
}

fail() {
  record_status failed "reason=$1"
  echo "فشل اختبار الاستعادة: $1" >&2
  exit 1
}

case "$RESTORE_OWNER" in
  ""|*[!A-Za-z0-9_]*|[0-9]*)
    fail "RESTORE_OWNER must start with a letter or underscore and contain only letters, digits, and underscores"
    ;;
esac
case "$RESTORE_APP_USER" in
  ""|*[!A-Za-z0-9_]*|[0-9]*)
    fail "RESTORE_APP_USER must start with a letter or underscore and contain only letters, digits, and underscores"
    ;;
esac
[ "$RESTORE_OWNER" != "$RESTORE_APP_USER" ] || fail "RESTORE_OWNER و RESTORE_APP_USER يجب أن يختلفا"
[ -n "$RESTORE_DB" ] || fail "RESTORE_DB لا يمكن أن يكون فارغًا"

[ -d "$BACKUP_DIR" ] || fail "مجلد النسخ $BACKUP_DIR غير موجود"

# فك تشفير نسخ gpg (AES-256 مع MDC): أي تعديل على النص المشفر يُفشل فك التشفير (م-32).
gpg_decrypt() {
  [ -r "$1" ] || fail "ملف المفتاح $1 غير مقروء"
  mkdir -p "$WORK/gnupg"
  GNUPGHOME="$WORK/gnupg" gpg --batch --yes --no-tty --quiet --pinentry-mode loopback \
    --passphrase-file "$1" --decrypt --output "$3" "$2"
}

# 1) آخر ملف سلامة، ثم التحقق من كل ملفات تلك النسخة قبل أي استعادة.
HASH_FILE="$(ls -t "$BACKUP_DIR"/uas-*.sha256 2>/dev/null | head -n 1 || true)"
[ -n "$HASH_FILE" ] || fail "لا يوجد ملف تجزئة uas-*.sha256 في $BACKUP_DIR"
echo "التحقق من ملف السلامة: $HASH_FILE"
sha256sum -c "$HASH_FILE" --quiet || fail "فشل التحقق من تجزئة السلامة — النسخة تالفة أو معدّلة"

# 2) آخر ملف قاعدة بيانات ضمن تلك النسخة (مشفّر أو غير مشفّر).
STAMP="$(basename "$HASH_FILE" .sha256)"
if [ -f "$BACKUP_DIR/$STAMP.sql.gz.gpg" ]; then
  gpg_decrypt "$BACKUP_DB_KEY_FILE" "$BACKUP_DIR/$STAMP.sql.gz.gpg" "$WORK/restore.sql.gz" \
    || fail "فشل فك تشفير قاعدة البيانات أو التحقق من سلامتها"
elif [ -f "$BACKUP_DIR/$STAMP.sql.gz.enc" ]; then
  : "${BACKUP_PASSPHRASE:?يجب ضبط BACKUP_PASSPHRASE لفك تشفير النسخة.}"
  openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -in "$BACKUP_DIR/$STAMP.sql.gz.enc" \
    -out "$WORK/restore.sql.gz" -pass env:BACKUP_PASSPHRASE || fail "فشل فك التشفير"
elif [ -f "$BACKUP_DIR/$STAMP.sql.gz" ]; then
  cp "$BACKUP_DIR/$STAMP.sql.gz" "$WORK/restore.sql.gz"
else
  fail "لا يوجد ملف قاعدة بيانات للنسخة $STAMP"
fi
gzip -t "$WORK/restore.sql.gz" || fail "أرشيف قاعدة البيانات تالف (gzip -t)"

# 3) فحص أرشيف الأدلة إن وُجد في نفس النسخة.
if [ -f "$BACKUP_DIR/$STAMP.media.tar.gz.gpg" ]; then
  gpg_decrypt "$BACKUP_MEDIA_KEY_FILE" "$BACKUP_DIR/$STAMP.media.tar.gz.gpg" "$WORK/media.tar.gz" \
    || fail "فشل فك تشفير أرشيف الأدلة أو التحقق من سلامته"
elif [ -f "$BACKUP_DIR/$STAMP.media.tar.gz.enc" ]; then
  : "${BACKUP_PASSPHRASE:?يجب ضبط BACKUP_PASSPHRASE لفك تشفير أرشيف الأدلة.}"
  openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -in "$BACKUP_DIR/$STAMP.media.tar.gz.enc" \
    -out "$WORK/media.tar.gz" -pass env:BACKUP_PASSPHRASE || fail "فشل فك تشفير أرشيف الأدلة"
elif [ -f "$BACKUP_DIR/$STAMP.media.tar.gz" ]; then
  cp "$BACKUP_DIR/$STAMP.media.tar.gz" "$WORK/media.tar.gz"
fi
if [ -f "$WORK/media.tar.gz" ]; then
  gzip -t "$WORK/media.tar.gz" || fail "أرشيف الأدلة تالف (gzip -t)"
  tar -tzf "$WORK/media.tar.gz" > "$WORK/media.list" || fail "فشل قراءة محتويات أرشيف الأدلة"
  if grep -qE '(^/|(^|/)\.\.(/|$))' "$WORK/media.list"; then
    fail "أرشيف الأدلة يحتوي مسارات غير آمنة (مطلقة أو ..) — رُفض الاستخراج"
  fi
  MEDIA_ARCHIVE_ENTRIES="$(grep -vc '/$' "$WORK/media.list")"
  MEDIA_ARCHIVE_BYTES="$(stat -c %s "$WORK/media.tar.gz")"
  [ "$MEDIA_ARCHIVE_BYTES" -gt 0 ] || fail "أرشيف الأدلة فارغ"
  tar -tvzf "$WORK/media.tar.gz" | awk 'substr($1,1,1)=="-" {size=$3; path=""; for(i=6;i<=NF;i++) path=path (i>6?" ":"") $i; if (path != "") print path "\t" size}' > "$WORK/media.sizes" || fail "فشل قراءة أحجام مدخلات أرشيف الأدلة"
  MEDIA_UNCOMPRESSED_BYTES="$(awk -F'\t' '{s+=$2} END {print s+0}' "$WORK/media.sizes")"
  AVAILABLE_KB="$(df -Pk "$WORK" | awk 'NR==2 {print $4}')"
  REQUIRED_KB=$(( (MEDIA_UNCOMPRESSED_BYTES + MEDIA_ARCHIVE_BYTES + 1023) / 1024 ))
  [ "${AVAILABLE_KB:-0}" -ge "$REQUIRED_KB" ] || fail "المساحة المتاحة غير كافية لاستخراج الأدلة: المتاح ${AVAILABLE_KB} كيلوبايت والمطلوب ${REQUIRED_KB} كيلوبايت — حرّر مساحة قبل إعادة المحاولة"
  mkdir "$WORK/media_restored"
  tar -xzf "$WORK/media.tar.gz" --no-same-owner -C "$WORK/media_restored" || fail "فشل استخراج أرشيف الأدلة فعلياً"
  MEDIA_FILES="$(find "$WORK/media_restored" -type f | wc -l)"
  [ "$MEDIA_FILES" -eq "$MEDIA_ARCHIVE_ENTRIES" ] || fail "عدد الملفات المستخرجة ($MEDIA_FILES) لا يطابق مدخلات الأرشيف ($MEDIA_ARCHIVE_ENTRIES)"
  TAB="$(printf '\t')"
  while IFS="$TAB" read -r rel size; do
    [ -n "$rel" ] || continue
    [ -f "$WORK/media_restored/$rel" ] || fail "ملف مفقود بعد الاستخراج: $rel"
    actual="$(stat -c %s "$WORK/media_restored/$rel")"
    [ "$actual" = "$size" ] || fail "حجم الملف $rel ($actual) لا يطابق مدخل الأرشيف ($size)"
  done < "$WORK/media.sizes"
  MEDIA_EXTRACTED_BYTES="$(du -sb "$WORK/media_restored" | cut -f1)"
  [ "$MEDIA_EXTRACTED_BYTES" -gt 0 ] || fail "الأدلة المستخرجة فارغة الحجم"
  echo "استُعيدت الأدلة فعلياً: ملفات = $MEDIA_FILES، حجم مستخرج = $MEDIA_EXTRACTED_BYTES بايت، الأرشيف = $MEDIA_ARCHIVE_BYTES بايت (تمت مطابقة حجم كل ملف مع مدخلات الأرشيف)"
fi

# 4) استعادة في حاوية PostgreSQL مؤقتة معزولة (لا تلمس قاعدة الإنتاج).
docker run -d --name "$CONTAINER" \
  -e POSTGRES_DB="$RESTORE_DB" -e POSTGRES_USER=restore_test -e POSTGRES_PASSWORD=restore-test-only \
  "$RESTORE_IMAGE" >/dev/null || fail "تعذر تشغيل حاوية الاستعادة المؤقتة"
READY=0
i=0
while [ "$i" -lt 60 ]; do
  if docker exec "$CONTAINER" pg_isready -U restore_test -d "$RESTORE_DB" >/dev/null 2>&1; then
    READY=1
    break
  fi
  i=$((i + 1))
  sleep 1
done
[ "$READY" = "1" ] || fail "لم تصبح حاوية الاستعادة جاهزة خلال 60 ثانية"

# pg_dump يُصدر أوامر ALTER ... OWNER TO لمالك الكائنات؛ يُنشأ الدور قبل الاستيراد حتى لا يفشل ON_ERROR_STOP.
docker exec -i -e RESTORE_OWNER="$RESTORE_OWNER" -e RESTORE_APP_USER="$RESTORE_APP_USER" \
  "$CONTAINER" psql -v ON_ERROR_STOP=1 -U restore_test -d "$RESTORE_DB" > "$WORK/roles.log" 2>&1 <<'SQL' || { tail -n 20 "$WORK/roles.log" >&2; fail "فشل إنشاء أدوار الاستعادة في الحاوية المؤقتة"; }
\getenv restore_owner RESTORE_OWNER
\getenv restore_app_user RESTORE_APP_USER
SELECT format('CREATE ROLE %I NOLOGIN', :'restore_owner')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'restore_owner') \gexec
SELECT format('CREATE ROLE %I NOLOGIN', :'restore_app_user')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'restore_app_user') \gexec
SQL

gunzip -c "$WORK/restore.sql.gz" | \
  docker exec -i "$CONTAINER" psql -v ON_ERROR_STOP=1 -U restore_test -d "$RESTORE_DB" > "$WORK/psql.log" 2>&1 \
  || { tail -n 20 "$WORK/psql.log" >&2; fail "فشل استعادة قاعدة البيانات (psql ON_ERROR_STOP)"; }

# 5) فحوص عقلانية: جداول فعلية وسجل الهجرات مقروء.
TABLES="$(docker exec "$CONTAINER" psql -tA -U restore_test -d "$RESTORE_DB" \
  -c "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public';")"
[ "${TABLES:-0}" -ge 10 ] || fail "عدد الجداول المستعادة غير منطقي: $TABLES"
docker exec "$CONTAINER" psql -tA -U restore_test -d "$RESTORE_DB" \
  -c "SELECT count(*) FROM django_migrations;" >/dev/null || fail "جدول django_migrations غير مقروء بعد الاستعادة"

# 6) التحقق من سلسلة التدقيق وسلامة الأدلة على القاعدة المستعادة (M6-04).
docker network create "$NETWORK" >/dev/null || fail "تعذّر إنشاء الشبكة المؤقتة للاستعادة"
docker network connect --alias db "$NETWORK" "$CONTAINER" >/dev/null 2>&1 \
  || fail "تعذّر ربط حاوية القاعدة المؤقتة بالشبكة المعزولة"
APP_IMAGE="${RESTORE_WEB_IMAGE:-$(docker compose -f "$COMPOSE_FILE" images -q web 2>/dev/null)}"
[ -n "$APP_IMAGE" ] || fail "تعذّر تحديد صورة التطبيق؛ اضبط RESTORE_WEB_IMAGE"
mkdir -p "$WORK/media_restored"
docker run --rm --network "$NETWORK" \
  -v "$WORK/media_restored":/app/media:ro \
  -e POSTGRES_HOST=db \
  -e POSTGRES_DB="$RESTORE_DB" \
  -e POSTGRES_USER=restore_test \
  -e POSTGRES_PASSWORD=restore-test-only \
  -e DEBUG=1 \
  -e SECRET_KEY=restore-test-only \
  "$APP_IMAGE" \
  python manage.py check_audit_chain \
  || fail "فشل فحص سلسلة التدقيق على القاعدة المستعادة"
docker run --rm --network "$NETWORK" \
  -v "$WORK/media_restored":/app/media:ro \
  -e POSTGRES_HOST=db \
  -e POSTGRES_DB="$RESTORE_DB" \
  -e POSTGRES_USER=restore_test \
  -e POSTGRES_PASSWORD=restore-test-only \
  -e DEBUG=1 \
  -e SECRET_KEY=restore-test-only \
  "$APP_IMAGE" \
  python manage.py verify_media_integrity \
  || fail "فشل التحقق من سلامة الأدلة المستعادة (SHA-256)"

# 7) قياس RTO وتوثيق النتيجة.
END="$(date +%s)"
ELAPSED=$((END - START))
echo "نجحت الاستعادة: النسخة $STAMP، الجداول = $TABLES"
echo "زمن الاستعادة المقاس RTO = ${ELAPSED} ثانية (${RTO_MAX_SECONDS} حد أقصى) — وثّق النتيجة في سجل اختبارات الاستعادة الشهري."
[ "$ELAPSED" -le "$RTO_MAX_SECONDS" ] || fail "تجاوز RTO الحد الأقصى المقبول: ${ELAPSED} > ${RTO_MAX_SECONDS} ثانية"

record_status ok "RTO=${ELAPSED}s stamp=$STAMP tables=$TABLES chain=ok media=ok"
