from django.core.management.base import BaseCommand, CommandError

from apps.auditlog.models import AuditEvent
from apps.auditlog.service import GENESIS_HASH, compute_entry_hash


class Command(BaseCommand):
    help = (
        "فحص سلامة سلسلة تجزئة سجل التدقيق (LOG-001): التحقق من ربط كل إدخال بسابقه "
        "ومن صحة entry_hash لكل إدخال. يفشل برمز خروج 1 عند اكتشاف أي عبث أو كسر."
    )

    def handle(self, *args, **options):
        expected_prev = GENESIS_HASH
        checked = 0
        for event in AuditEvent.objects.order_by("created_at", "id").iterator(chunk_size=500):
            if event.prev_hash != expected_prev:
                raise CommandError(
                    f"chain broken at id={event.id} created_at={event.created_at.isoformat()} "
                    f"event_code={event.event_code}: prev_hash does not match previous entry_hash"
                )
            actual = compute_entry_hash(event)
            if actual != event.entry_hash:
                raise CommandError(
                    f"chain broken at id={event.id} created_at={event.created_at.isoformat()} "
                    f"event_code={event.event_code}: entry_hash mismatch (tampering detected)"
                )
            expected_prev = event.entry_hash
            checked += 1
        self.stdout.write(self.style.SUCCESS(f"check_audit_chain: OK ({checked} events verified)"))
