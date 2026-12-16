from datetime import timedelta

from django.utils import timezone

from apps.ops.models import Component, OpsStatus

STALENESS_THRESHOLDS = {
    Component.NTP: 3600,
    Component.BACKUP: 93600,
    Component.NOTIFICATIONS_SCAN: 93600,
    Component.CLAMAV: 93600,
    Component.AUDIT_CHAIN: 691200,
    Component.RESTORE_TEST: 2764800,
}


def effective_status(row, now=None):
    now = now or timezone.now()
    if row is None:
        return OpsStatus.Status.UNKNOWN, False
    threshold = STALENESS_THRESHOLDS.get(row.component)
    if threshold is not None and (now - row.checked_at) > timedelta(seconds=threshold):
        return OpsStatus.Status.UNKNOWN, True
    return row.status, False


def build_health(now=None):
    now = now or timezone.now()
    rows = {row.component: row for row in OpsStatus.objects.all()}
    components = []
    for value, _label in Component.choices:
        row = rows.get(value)
        status, stale = effective_status(row, now)
        components.append({
            "component": value,
            "label": Component(value).label,
            "status": status,
            "stale": stale,
            "checked_at": row.checked_at if row else None,
            "source": row.source if row else "",
            "detail": row.detail if row else "",
        })
    return components
