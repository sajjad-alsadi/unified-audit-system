from django.db import transaction
from django.utils import timezone

from apps.auditlog.service import record
from apps.ops.models import OpsStatus


def record_status(component, status, *, source, detail="", audit=True):
    with transaction.atomic():
        row, _created = OpsStatus.objects.update_or_create(
            component=component,
            defaults={
                "status": status,
                "source": source[:64],
                "detail": (detail or "")[:255],
                "checked_at": timezone.now(),
            },
        )
        if audit:
            record(
                "ops_status_recorded",
                username="system",
                object_type="ops_status",
                object_id=component,
                component=component,
                status=status,
                source=source[:64],
                detail=(detail or "")[:255],
            )
    return row
