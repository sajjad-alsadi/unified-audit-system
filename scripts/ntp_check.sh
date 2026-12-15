#!/usr/bin/env sh
# فحص مزامنة الوقت NTP (M6 — PR 2): يقرأ chronyc tracking ويسجّل الحالة التشغيلية للمكوِّن ntp
# عبر أمر record_ops_status داخل حاوية web؛ Leap status: Normal يعني الساعة متزامنة (سليم).
# الاستخدام: جدولة في cron كما في docs/deployment.md — sudo scripts/ntp_check.sh
# متغيرات البيئة:
#   COMPOSE_FILE   مسار ملف docker-compose (افتراضي /srv/unified-audit-system/docker-compose.yml)
set -eu

COMPOSE_FILE="${COMPOSE_FILE:-/srv/unified-audit-system/docker-compose.yml}"

TRACKING="$(chronyc tracking 2>/dev/null || true)"
STRATUM="$(printf '%s\n' "$TRACKING" | awk '/^Stratum/ {print $4}')"

if printf '%s\n' "$TRACKING" | grep -q "Leap status: Normal"; then
  STATUS="ok"
  DETAIL="leap=Normal stratum=${STRATUM:-unknown}"
else
  STATUS="failed"
  DETAIL="leap=abnormal stratum=${STRATUM:-unknown}"
fi

docker compose -f "$COMPOSE_FILE" exec -T web python manage.py record_ops_status \
  --component ntp --status "$STATUS" --source "scripts/ntp_check.sh" --detail "$DETAIL" || true
