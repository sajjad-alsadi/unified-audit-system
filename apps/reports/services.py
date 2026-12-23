import hashlib

from django.db import transaction
from django.db.models import Count, Min, Q
from django.db.models.functions import ExtractMonth
from django.utils import timezone

from apps.auditlog.service import record

from apps.engagements.models import Engagement, EngagementStatus
from apps.findings.models import (
    Finding,
    RiskCategory,
    Severity,
    Source,
    Status,
)
from apps.planning.models import Quarter

MATERIAL_OPEN_LIMIT = 3
MATERIAL_OPEN_MAX_AGE_DAYS = 30
CLOSURE_RATE_TARGET = 90
AVG_CLOSURE_DAYS_TARGET = 60
REPEAT_RATE_TARGET = 10
PLAN_COMPLIANCE_TARGET = 95

OPEN_EXCLUDE_STATUSES = {Status.CLOSED}
# المسودة ليست ملاحظة رسمية بعد (م-40): لا تُعدّ مفتوحة ولا تدخل أي مؤشر.
NON_OFFICIAL_STATUSES = {Status.DRAFT}
HIGH_SEVERITIES = (Severity.CRITICAL, Severity.HIGH)


def _official_findings():
    return Finding.objects.filter(is_deleted=False).exclude(status__in=NON_OFFICIAL_STATUSES)


def _open_at_q(as_of, inclusive=False):
    """شرط «مفتوحة في لحظة as_of» (م-40): فُتحت قبلها ولم تُغلق قبلها.

    حدّ الفترة حصري (ما فُتح في أول لحظة من الفترة التالية لا يخصها)؛ وقياس «الآن» يشمل ما فُتح في اللحظة ذاتها.
    """
    still_open = Q(closed_at__isnull=True) & ~Q(status=Status.CLOSED)
    if inclusive:
        return Q(opened_at__lte=as_of) & (still_open | Q(closed_at__gt=as_of))
    return Q(opened_at__lt=as_of) & (still_open | Q(closed_at__gte=as_of))


def _age_days(opened_at, now):
    return max((now - opened_at).days, 0)


def _aware(*args):
    return timezone.make_aware(timezone.datetime(*args))


def _year_bounds(year):
    return _aware(year, 1, 1), _aware(year + 1, 1, 1)


def _quarter_bounds(year, quarter):
    idx = list(Quarter.values).index(quarter) + 1
    start = _aware(year, 3 * (idx - 1) + 1, 1)
    end = _aware(year, 3 * idx + 1, 1) if idx < 4 else _aware(year + 1, 1, 1)
    return start, end


def period_bounds(year, quarter=None):
    """حدود الفترة [start, end) — الربع إن اختير وإلا السنة (م-39، م-40)."""
    if quarter in Quarter.values:
        return _quarter_bounds(year, quarter)
    return _year_bounds(year)


def compute_regulatory_kpis(now=None, as_of=None):
    """المؤشرات الرقابية الأربعة وفق حدود POL-RM02 (PRD §4.7) — المفتوح في لحظة as_of (افتراضاً الآن).

    استعلام واحد بتجميع شرطي (ن-16)؛ والعمر يُقاس حتى as_of.
    """
    inclusive = as_of is None
    as_of = as_of or now or timezone.now()
    material = Q(is_material=True)
    aml_material = Q(is_material=True, risk_category=RiskCategory.AML_CTF)
    aml_minor = Q(is_material=False, risk_category=RiskCategory.AML_CTF)
    agg = _official_findings().filter(_open_at_q(as_of, inclusive=inclusive)).aggregate(
        regulatory=Count("pk", filter=Q(source=Source.REGULATORY_REPORT)),
        material=Count("pk", filter=material),
        material_oldest=Min("opened_at", filter=material),
        aml_material=Count("pk", filter=aml_material),
        aml_minor=Count("pk", filter=aml_minor),
        aml_minor_oldest=Min("opened_at", filter=aml_minor),
    )
    max_age = _age_days(agg["material_oldest"], as_of) if agg["material_oldest"] else 0
    aml_minor_max_age = _age_days(agg["aml_minor_oldest"], as_of) if agg["aml_minor_oldest"] else 0
    material_count = agg["material"]
    aml_minor_count = agg["aml_minor"]
    return [
        {
            "key": "regulatory_unprocessed",
            "value": agg["regulatory"],
            "target": 0,
            "ok": agg["regulatory"] == 0,
        },
        {
            "key": "material_open",
            "value": material_count,
            "extra": max_age,
            "target": MATERIAL_OPEN_LIMIT,
            "ok": material_count <= MATERIAL_OPEN_LIMIT and max_age <= MATERIAL_OPEN_MAX_AGE_DAYS,
        },
        {
            "key": "aml_material_open",
            "value": agg["aml_material"],
            "target": 0,
            "ok": agg["aml_material"] == 0,
        },
        {
            "key": "aml_minor_open",
            "value": aml_minor_count,
            "extra": aml_minor_max_age,
            "target": MATERIAL_OPEN_LIMIT,
            "ok": aml_minor_count <= MATERIAL_OPEN_LIMIT
            and aml_minor_max_age <= MATERIAL_OPEN_MAX_AGE_DAYS,
        },
    ]


def compute_closure_rate(year, quarter=None):
    """المغلق خلال الفترة ÷ (المفتوح في بدايتها + المفتوح خلالها) (§4.20، م-39).

    الحد الأعلى حصري (__lt)، فلا تدخل أول لحظة من الفترة التالية.
    """
    start, end = period_bounds(year, quarter)
    agg = (
        _official_findings()
        .filter(opened_at__lt=end)
        .filter(
            (Q(closed_at__isnull=True) & ~Q(status=Status.CLOSED)) | Q(closed_at__gte=start)
        )
        .aggregate(
            total=Count("pk"),
            closed=Count("pk", filter=Q(closed_at__gte=start, closed_at__lt=end)),
        )
    )
    closed_count, total_count = agg["closed"], agg["total"]
    rate = round(closed_count * 100 / total_count) if total_count else None
    return closed_count, total_count, rate


def compute_avg_closure_days(year, quarter=None):
    start, end = period_bounds(year, quarter)
    durations = [
        (closed_at - opened_at).days
        for opened_at, closed_at in _official_findings()
        .filter(closed_at__gte=start, closed_at__lt=end)
        .values_list("opened_at", "closed_at")
    ]
    avg = round(sum(durations) / len(durations)) if durations else None
    return len(durations), avg


def compute_repeat_rate(year, quarter=None):
    start, end = period_bounds(year, quarter)
    agg = _official_findings().filter(opened_at__gte=start, opened_at__lt=end).aggregate(
        total=Count("pk"),
        repeat=Count("pk", filter=Q(is_repeat=True)),
    )
    repeat_count, total_count = agg["repeat"], agg["total"]
    rate = round(repeat_count * 100 / total_count) if total_count else None
    return repeat_count, total_count, rate


def compute_plan_compliance(year, quarter=None):
    """مهام منفذة ÷ مهام مخططة (D18) — الاستبعاد: المهام الملغاة."""
    qs = Engagement.objects.filter(engagement_year=year, is_deleted=False).exclude(
        status=EngagementStatus.CANCELLED
    )
    if quarter:
        qs = qs.filter(quarter=quarter)
    agg = qs.aggregate(
        planned=Count("pk"),
        executed=Count("pk", filter=Q(status=EngagementStatus.COMPLETED)),
    )
    planned, executed = agg["planned"], agg["executed"]
    rate = round(executed * 100 / planned) if planned else None
    return executed, planned, rate


def compute_high_severity_trend(year, now=None):
    """ملاحظات عالية الخطورة (حرجة وعالية) المفتوحة في نهاية كل ربع (D22، م-40) — الهدف: اتجاه تنازلي.

    الربع الجاري يُقاس حتى الآن، والربع الذي لم يبدأ قيمته None (فجوة في الرسم). استعلام واحد (ن-16).
    """
    now = now or timezone.now()
    aggregates = {}
    for quarter_value in Quarter.values:
        start, end = _quarter_bounds(year, quarter_value)
        if start > now:
            continue
        aggregates[quarter_value] = Count(
            "pk", filter=_open_at_q(now, inclusive=True) if now < end else _open_at_q(end)
        )
    counts = (
        _official_findings().filter(severity__in=HIGH_SEVERITIES).aggregate(**aggregates)
        if aggregates
        else {}
    )
    series = [{"quarter": q, "count": counts.get(q)} for q in Quarter.values]
    known = [point["count"] for point in series if point["count"] is not None]
    descending = all(known[i] >= known[i + 1] for i in range(len(known) - 1))
    return series, descending


def compute_performance_kpis(year, quarter=None, now=None):
    """مؤشرات الأداء الخمسة (PRD §4.7 — خطة 2026) محسوبة على الفترة المختارة (م-40)."""
    closed_count, total_count, closure_rate = compute_closure_rate(year, quarter)
    closed_n, avg_days = compute_avg_closure_days(year, quarter)
    repeat_count, repeat_total, repeat_rate = compute_repeat_rate(year, quarter)
    executed, planned, plan_rate = compute_plan_compliance(year, quarter)
    series, descending = compute_high_severity_trend(year, now=now)
    return [
        {
            "key": "closure_rate",
            "value": closure_rate,
            "numerator": closed_count,
            "denominator": total_count,
            "target": CLOSURE_RATE_TARGET,
            "ok": closure_rate is None or closure_rate >= CLOSURE_RATE_TARGET,
        },
        {
            "key": "avg_closure_days",
            "value": avg_days,
            "numerator": closed_n,
            "target": AVG_CLOSURE_DAYS_TARGET,
            "ok": avg_days is None or avg_days <= AVG_CLOSURE_DAYS_TARGET,
        },
        {
            "key": "repeat_rate",
            "value": repeat_rate,
            "numerator": repeat_count,
            "denominator": repeat_total,
            "target": REPEAT_RATE_TARGET,
            "ok": repeat_rate is None or repeat_rate <= REPEAT_RATE_TARGET,
        },
        {
            "key": "plan_compliance",
            "value": plan_rate,
            "numerator": executed,
            "denominator": planned,
            "target": PLAN_COMPLIANCE_TARGET,
            "ok": plan_rate is None or plan_rate >= PLAN_COMPLIANCE_TARGET,
        },
        {
            "key": "high_severity_trend",
            "series": series,
            "descending": descending,
            "ok": descending,
        },
    ]


def compute_kpis(year=None, quarter=None, now=None):
    """كل المؤشرات لفترة واحدة؛ الرقابية تُقاس بنهاية الفترة أو الآن أيهما أسبق (م-40)."""
    year = year or timezone.localdate().year
    now = now or timezone.now()
    _start, end = period_bounds(year, quarter)
    return {
        "year": year,
        "quarter": quarter,
        "regulatory": compute_regulatory_kpis(now=now) if now < end else compute_regulatory_kpis(as_of=end),
        "performance": compute_performance_kpis(year, quarter, now=now),
    }


def _periodic_review_scope(year, quarter=None):
    from apps.periodic_review.models import PeriodicReview

    reviews = PeriodicReview.objects.filter(transaction_date__year=year)
    months = range(1, 13)
    if quarter in Quarter.values:
        idx = list(Quarter.values).index(quarter) + 1
        months = range(3 * (idx - 1) + 1, 3 * idx + 1)
        reviews = reviews.filter(transaction_date__month__in=months)
    return reviews, months


def compute_periodic_review_summary(year, quarter=None, *, include_financial=True):
    """مؤشرات سجل الأعمال الرقابية الدورية (تحسين ق6 — إضافة v1.1) — قراءة فقط."""
    from apps.periodic_review.models import GENERAL, Result, TransactionType

    reviews, months = _periodic_review_scope(year, quarter)
    if not include_financial:
        reviews = reviews.filter(transaction_type__in=GENERAL)
    # تجميع شرطي بدل استعلام لكل نوع ولكل شهر (ن-16).
    totals = reviews.aggregate(
        total=Count("id"),
        accepted=Count("id", filter=Q(result=Result.ACCEPTED)),
        returned=Count("id", filter=Q(result=Result.RETURNED_FOR_COMPLETION)),
        violation=Count("id", filter=Q(result=Result.VIOLATION)),
    )
    total = totals["total"]
    accepted = totals["accepted"]
    returned = totals["returned"]
    violation = totals["violation"]
    violation_rate = round(violation * 100 / total, 1) if total else None
    per_type = {
        row["transaction_type"]: row
        for row in reviews.order_by().values("transaction_type").annotate(
            total=Count("id"),
            accepted=Count("id", filter=Q(result=Result.ACCEPTED)),
            returned=Count("id", filter=Q(result=Result.RETURNED_FOR_COMPLETION)),
            violation=Count("id", filter=Q(result=Result.VIOLATION)),
        )
    }
    by_type = []
    for type_value, label in TransactionType.choices:
        if not include_financial and type_value not in GENERAL:
            continue
        row = per_type.get(type_value, {})
        by_type.append(
            {
                "label": label,
                "total": row.get("total", 0),
                "accepted": row.get("accepted", 0),
                "returned": row.get("returned", 0),
                "violation": row.get("violation", 0),
            }
        )
    by_entity = list(
        reviews.values("entity_id", "entity__name_ar").annotate(
            total=Count("id"),
            violation=Count("id", filter=Q(result=Result.VIOLATION)),
        ).order_by("-total", "entity__name_ar")
    )
    by_auditor = list(
        reviews.values("auditor_id", "auditor__full_name").annotate(
            total=Count("id"),
            violation=Count("id", filter=Q(result=Result.VIOLATION)),
        ).order_by("-total", "auditor__full_name")
    )
    per_month = {
        row["month"]: row["count"]
        for row in reviews.order_by()
        .annotate(month=ExtractMonth("transaction_date"))
        .values("month")
        .annotate(count=Count("id"))
    }
    monthly = [{"month": month, "count": per_month.get(month, 0)} for month in months]
    return {
        "year": year,
        "quarter": quarter,
        "total": total,
        "accepted": accepted,
        "returned": returned,
        "violation": violation,
        "violation_rate": violation_rate,
        "by_type": by_type,
        "by_entity": by_entity,
        "by_auditor": by_auditor,
        "monthly": monthly,
    }


def _body_fingerprint(body):
    body = body or ""
    return hashlib.sha256(body.encode("utf-8")).hexdigest(), len(body)


def _opinion_contributor_ids(opinion):
    """كل من أعدّ نص الرأي أو حرّره: المُعِدّ، وآخر محرِّر، وكل فاعل في أحداث حفظ الرأي (سجل append-only)."""
    from apps.auditlog.models import AuditEvent

    ids = {opinion.prepared_by_id, opinion.last_edited_by_id}
    ids.update(
        AuditEvent.objects.filter(
            event_code="annual_opinion_saved",
            object_type="reports.AnnualAuditOpinion",
            object_id=str(opinion.report_id),
            actor__isnull=False,
        ).values_list("actor_id", flat=True)
    )
    ids.discard(None)
    return ids


def _opinion_write_problem(report, opinion):
    from apps.reports.models import ReportState, ReportType

    if report.report_type != ReportType.ANNUAL_INTERNAL_AUDIT:
        return "annual opinion applies to annual_internal_audit reports only"
    if report.state not in {ReportState.DRAFT, ReportState.UNDER_REVIEW}:
        return "opinion editable only before report approval"
    if opinion is not None and opinion.approved_at is not None:
        return "approved opinion is frozen"
    return None


def _opinion_approval_problem(report, opinion):
    from apps.reports.models import ReportType

    if report.report_type != ReportType.ANNUAL_INTERNAL_AUDIT:
        return "annual opinion applies to annual_internal_audit reports only"
    if opinion is None or not opinion.body.strip():
        return "a drafted opinion is required before approval"
    if opinion.approved_at is not None:
        return "opinion already approved"
    return None


def opinion_actions(user, report, opinion) -> dict:
    """ما يقبله حفظ الرأي واعتماده أدناه الآن؛ والصلاحية من عرض كل منهما."""
    return {
        "write_opinion": _opinion_write_problem(report, opinion) is None,
        "approve_opinion": _opinion_approval_problem(report, opinion) is None
        and user.pk not in _opinion_contributor_ids(opinion),
    }


def save_annual_opinion(report, user, body, actor_ip=None):
    """كتابة/تعديل مسودة الرأي المهني السنوي — حامل report.create فقط (D-08 خيار ب).

    كل تعديل للنص يسجّل محرِّره في last_edited_by (ع-03) ويكتب بصمة النص القديم والجديد في حدث
    التدقيق، داخل المعاملة ذاتها مع قفل التقرير والرأي (ع-01).
    """
    from django.core.exceptions import PermissionDenied

    from apps.reports.models import AnnualAuditOpinion, PeriodicReport

    if not user.has_permission("report.create"):
        raise PermissionDenied()
    body = (body or "").strip()
    with transaction.atomic():
        report = PeriodicReport.objects.select_for_update().get(pk=report.pk)
        opinion = AnnualAuditOpinion.objects.select_for_update().filter(report=report).first()
        if problem := _opinion_write_problem(report, opinion):
            raise ValueError(problem)
        if not body:
            raise ValueError("opinion body is required")
        if opinion is None:
            previous_sha256, previous_length = None, 0
            opinion = AnnualAuditOpinion(
                report=report, body=body, prepared_by=user, last_edited_by=user
            )
        else:
            previous_sha256, previous_length = _body_fingerprint(opinion.body)
            if opinion.body != body:
                opinion.body = body
                opinion.last_edited_by = user
        opinion.save()
        new_sha256, new_length = _body_fingerprint(opinion.body)
        record(
            "annual_opinion_saved",
            actor=user,
            ip=actor_ip,
            object_type="reports.AnnualAuditOpinion",
            object_id=report.pk,
            previous_sha256=previous_sha256,
            previous_length=previous_length,
            sha256=new_sha256,
            length=new_length,
            body_changed=previous_sha256 != new_sha256,
        )
    return opinion


def approve_annual_opinion(report, user, actor_ip=None):
    """اعتماد الرأي المهني السنوي — حامل report.approve لم يُعِدّ النص ولم يحرّره (D-08 خيار ب، ع-03)."""
    from django.core.exceptions import PermissionDenied

    from apps.reports.models import AnnualAuditOpinion

    if not user.has_permission("report.approve"):
        raise PermissionDenied()
    with transaction.atomic():
        opinion = AnnualAuditOpinion.objects.select_for_update().filter(report=report).first()
        if problem := _opinion_approval_problem(report, opinion):
            raise ValueError(problem)
        if user.pk in _opinion_contributor_ids(opinion):
            raise PermissionDenied()
        opinion.approved_by = user
        opinion.approved_at = timezone.now()
        opinion.save()
        sha256, length = _body_fingerprint(opinion.body)
        record(
            "annual_opinion_approved",
            actor=user,
            ip=actor_ip,
            object_type="reports.AnnualAuditOpinion",
            object_id=report.pk,
            sha256=sha256,
            length=length,
        )
    return opinion
