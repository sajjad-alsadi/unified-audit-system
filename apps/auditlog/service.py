import hashlib
import json
import uuid
import zlib
from datetime import UTC

from django.db import connection, transaction
from django.utils import timezone

from apps.auditlog.models import AuditEvent

GENESIS_HASH = "0" * 64
AUDIT_CHAIN_LOCK_KEY = zlib.crc32(b"auditlog_audit_chain")

APPEND_ONLY_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION auditlog_audit_event_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only: % blocked', TG_OP;
END;
$$ LANGUAGE plpgsql;
"""

APPEND_ONLY_TRIGGER_SQL = """
CREATE TRIGGER audit_event_append_only
BEFORE UPDATE OR DELETE ON auditlog_auditevent
FOR EACH ROW EXECUTE FUNCTION auditlog_audit_event_append_only();
"""

DROP_APPEND_ONLY_TRIGGER_SQL = "DROP TRIGGER IF EXISTS audit_event_append_only ON auditlog_auditevent;"


def _to_utc(value):
    if timezone.is_naive(value):
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


HASH_VERSION_V1 = 1
HASH_VERSION_V2 = 2
HASH_VERSION_V3 = 3


def compute_entry_hash(event):
    created_at_utc = _to_utc(event.created_at)
    version = getattr(event, "hash_version", HASH_VERSION_V1)
    if version is None:
        version = HASH_VERSION_V1
    if version not in (HASH_VERSION_V1, HASH_VERSION_V2, HASH_VERSION_V3):
        raise ValueError(f"unsupported audit hash version: {version}")
    if version >= HASH_VERSION_V3:
        payload = {
            "version": HASH_VERSION_V3,
            "prev_hash": event.prev_hash or GENESIS_HASH,
            "id": str(event.id),
            "event_code": event.event_code,
            "username_snapshot": event.username_snapshot,
            "ip_address": event.ip_address or "",
            "object_type": event.object_type,
            "object_id": event.object_id,
            "result": event.result,
            "detail": event.detail,
            "created_at": created_at_utc.isoformat(),
            "actor_id": str(event.actor_id) if event.actor_id else "",
        }
        canonical = json.dumps(
            payload,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        )
    else:
        base = [
            event.prev_hash or GENESIS_HASH,
            str(event.id),
            event.event_code,
            event.username_snapshot,
            event.ip_address or "",
            event.object_type,
            event.object_id,
            event.result,
            json.dumps(event.detail, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str),
            created_at_utc.isoformat(),
        ]
        if version >= HASH_VERSION_V2:
            base.append(str(event.actor_id) if event.actor_id else "")
        canonical = "|".join(base)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record(event_code, *, actor=None, username="", ip=None, object_type="", object_id="", result=AuditEvent.RESULT_SUCCESS, **detail):
    if actor is not None and not username:
        username = actor.get_username()
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [AUDIT_CHAIN_LOCK_KEY])
        last = AuditEvent.objects.order_by("created_at", "id").only("entry_hash").last()
        event = AuditEvent(
            id=uuid.uuid4(),
            event_code=event_code,
            actor=actor,
            username_snapshot=username or "",
            ip_address=ip,
            object_type=object_type,
            object_id=str(object_id) if object_id else "",
            result=result,
            detail=detail,
            prev_hash=(last.entry_hash or GENESIS_HASH) if last else GENESIS_HASH,
            hash_version=HASH_VERSION_V3,
            created_at=timezone.now(),
        )
        event.entry_hash = compute_entry_hash(event)
        event.save(force_insert=True)  # بلا محاولة UPDATE: دور التطبيق لا يملكه على هذا الجدول
    return event


def backfill_audit_chain(*, chunk_size=500):
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute(DROP_APPEND_ONLY_TRIGGER_SQL)
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [AUDIT_CHAIN_LOCK_KEY])
        count = 0
        prev_hash = GENESIS_HASH
        for event in AuditEvent.objects.order_by("created_at", "id").defer("hash_version").iterator(chunk_size=chunk_size):
            event.prev_hash = prev_hash
            event.entry_hash = compute_entry_hash(event)
            event.save(update_fields=["prev_hash", "entry_hash"])
            prev_hash = event.entry_hash
            count += 1
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute(APPEND_ONLY_FUNCTION_SQL)
                cursor.execute(APPEND_ONLY_TRIGGER_SQL)
    return count
