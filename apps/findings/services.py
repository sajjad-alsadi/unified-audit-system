from django.db.models import Count, Q

from apps.findings.models import Finding

# M7-01 (قرار D-13): القيد الحالي يمنع سلاسل التكرار، فكل ملاحظة متكررة تشير
# إلى مبتدئ سلسلة واحد مباشر. تُحسب المؤشرات بالاستعلام دون رفع القيد.


def repeat_counts(linked_entity_id=None):
    """مؤشرات التكرار لكل (الجهة المرتبطة، التصنيف المرجعي للسبب الجذري).

    المعادلة (موثقة في docs/specs/findings-recommendations.md §7):
      - عدد مرات التكرار = عدد الملاحظات غير الملغاة ذات is_repeat=True في المجموعة.
      - نسبة التكرار = round(عدد مرات التكرار ÷ إجمالي الملاحظات غير الملغاة × 100).
    المجموعات: (engagement.linked_entity_id, root_cause_category).
    """
    qs = Finding.objects.filter(is_deleted=False).values(
        "engagement__linked_entity_id", "root_cause_category__code"
    )
    if linked_entity_id is not None:
        qs = qs.filter(engagement__linked_entity_id=linked_entity_id)
    rows = qs.annotate(
        total=Count("id"),
        repeat_count=Count("id", filter=Q(is_repeat=True)),
    ).order_by("engagement__linked_entity_id", "root_cause_category__code")
    stats = []
    for row in rows:
        total = row["total"]
        repeat_count = row["repeat_count"]
        stats.append(
            {
                "linked_entity_id": row["engagement__linked_entity_id"],
                "root_cause_category_code": row["root_cause_category__code"],
                "total": total,
                "repeat_count": repeat_count,
                "repeat_rate": round(repeat_count * 100 / total) if total else None,
            }
        )
    return stats
