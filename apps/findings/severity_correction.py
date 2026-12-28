from django.db import transaction

from apps.auditlog.service import record

CORRECTION_EVENT_CODE = "finding_severity_corrected"
CORRECTION_ACTOR_USERNAME = "system"


def recalculate_unlikely_negligible(finding_model) -> list[str]:
    """يعيد حسبة ملاحظات «غير محتمل × ضئيل» غير المغلقة من «منخفض» إلى «منخفض جداً» (PRD 4.2.2).

    تُحدَّث الدرجة وحدها: مدة المعالجة 90 يوماً في الدرجتين، والجوهرية لا تتغير.
    """
    with transaction.atomic():
        rows = list(
            finding_model.objects.select_for_update()
            .filter(likelihood="unlikely", impact="negligible", severity="low", is_deleted=False)
            .exclude(status="closed")
            .order_by("pk")
            .values_list("pk", "finding_number")
        )
        finding_model.objects.filter(pk__in=[pk for pk, _ in rows]).update(severity="very_low")
        # التسجيل بعد كل التحديثات: record يقفل سلسلة التدقيق، فلا يُطلب قفل صف بعده.
        for pk, number in rows:
            record(
                CORRECTION_EVENT_CODE,
                username=CORRECTION_ACTOR_USERNAME,
                object_type="Finding",
                object_id=str(pk),
                finding_number=number,
                previous={"severity": "low"},
                new={"severity": "very_low"},
            )
    return [number for _, number in rows]
