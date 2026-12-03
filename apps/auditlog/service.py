import uuid

from apps.auditlog.models import AuditEvent


def record(event_code, *, actor=None, username="", ip=None, object_type="", object_id="", result=AuditEvent.RESULT_SUCCESS, **detail):
    if actor is not None and not username:
        username = actor.get_username()
    return AuditEvent.objects.create(
        id=uuid.uuid4(),
        event_code=event_code,
        actor=actor,
        username_snapshot=username or "",
        ip_address=ip,
        object_type=object_type,
        object_id=str(object_id) if object_id else "",
        result=result,
        detail=detail,
    )
