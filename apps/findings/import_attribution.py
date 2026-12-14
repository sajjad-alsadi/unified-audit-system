from django.db import transaction
from django.db.models import Q

from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record
from apps.findings.models import Finding, Status

IMPORT_EVENT_CODES = (
    "report_import_finding_created",
    "report_import_finding_updated",
)
CORRECTION_EVENT_CODE = "finding_import_approver_corrected"
CORRECTION_ACTOR_USERNAME = "data-migration"


def _is_import_stamped_approval(finding, event):
    detail = event.detail or {}
    if event.event_code == "report_import_finding_updated":
        new = detail.get("new") or {}
        if str(new.get("approved_by")) != str(finding.approved_by_id):
            return False
        stamped_at = new.get("approved_at")
        return bool(stamped_at) and finding.approved_at.isoformat() == stamped_at
    return finding.approved_at <= event.created_at


def correct_legacy_imported_approvals():
    corrected = 0
    with transaction.atomic():
        events = (
            AuditEvent.objects.filter(
                event_code__in=IMPORT_EVENT_CODES,
                object_type="findings.Finding",
            )
            .exclude(Q(detail__batch_id__isnull=True) | Q(detail__batch_id=""))
            .order_by("created_at", "id")
        )
        for event in events:
            finding = Finding.objects.filter(pk=event.object_id, is_deleted=False).first()
            if finding is None:
                continue
            if finding.historically_imported or finding.status != Status.APPROVED:
                continue
            if finding.approved_by_id is None or finding.approved_by_id != event.actor_id:
                continue
            if not _is_import_stamped_approval(finding, event):
                continue
            previous = {
                "approved_by": str(finding.approved_by_id),
                "approved_at": finding.approved_at.isoformat() if finding.approved_at else None,
            }
            Finding.objects.filter(pk=finding.pk).update(
                historically_imported=True,
                approved_by=None,
                approved_at=None,
            )
            corrected += 1
            record(
                CORRECTION_EVENT_CODE,
                username=CORRECTION_ACTOR_USERNAME,
                object_type="findings.Finding",
                object_id=str(finding.pk),
                batch_id=str((event.detail or {}).get("batch_id")),
                import_event=str(event.id),
                previous=previous,
            )
    return corrected
