from django.core.management.base import BaseCommand, CommandError

from apps.auditlog.models import AuditEvent
from apps.auditlog.service import GENESIS_HASH, compute_entry_hash
from apps.ops.service import record_status


class Command(BaseCommand):
    help = (
        "فحص سلامة سلسلة تجزئة سجل التدقيق (LOG-001): التحقق من ربط كل إدخال بسابقه "
        "ومن صحة entry_hash لكل إدخال. يفشل برمز خروج 1 عند اكتشاف أي عبث أو كسر."
    )

    def handle(self, *args, **options):
        expected_prev = GENESIS_HASH
        checked = 0
        broken = None
        for event in AuditEvent.objects.order_by("created_at", "id").iterator(chunk_size=500):
            if event.prev_hash != expected_prev:
                broken = "prev_hash does not match previous entry_hash"
                break
            try:
                calculated_hash = compute_entry_hash(event)
            except ValueError as exc:
                broken = str(exc)
            else:
                if calculated_hash != event.entry_hash:
                    broken = "entry_hash mismatch (tampering detected)"
                else:
                    expected_prev = event.entry_hash
                    checked += 1
                    continue
            break
        if broken is None:
            record_status("audit_chain", "ok", source="manage.py check_audit_chain", detail=f"events={checked}", audit=False)
            self.stdout.write(self.style.SUCCESS(f"check_audit_chain: OK ({checked} events verified)"))
            return
        self._record_failed(event.id, event.event_code)
        raise CommandError(
            f"chain broken at id={event.id} created_at={event.created_at.isoformat()} "
            f"event_code={event.event_code}: {broken}"
        )

    def _record_failed(self, event_id, event_code):
        record_status(
            "audit_chain",
            "failed",
            source="manage.py check_audit_chain",
            detail=f"reason=chain_broken at_event_id={event_id} event_code={event_code}",
            audit=False,
        )
