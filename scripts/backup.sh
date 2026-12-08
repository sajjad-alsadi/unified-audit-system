#!/usr/bin/env sh
# نسخ احتياطي يومي لقاعدة بيانات النظام (pg_dump) مع احتفاظ افتراضي 14 يومًا.
# الاستخدام: جدولة في cron كما في docs/deployment.md (قسم النسخ الاحتياطي).
set -eu

COMPOSE_FILE="${COMPOSE_FILE:-/srv/unified-audit-system/docker-compose.yml}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/unified-audit-system}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
STAMP="$(date +%Y%m%d-%H%M%S)"

mkdir -p "$BACKUP_DIR"
docker compose -f "$COMPOSE_FILE" exec -T db \
  pg_dump -U "${POSTGRES_USER:-audit_app}" "${POSTGRES_DB:-audit_system}" \
  | gzip > "$BACKUP_DIR/uas-$STAMP.sql.gz"

find "$BACKUP_DIR" -name "uas-*.sql.gz" -type f -mtime "+$RETENTION_DAYS" -delete
