from django.db.models import Count, Q
from django.utils import timezone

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


def _open_findings(**filters):
    base = Finding.objects.filter(is_deleted=False).exclude(status=Status.CLOSED)
    if filters:
        base = base.filter(**filters)
    return base


def _age_days(opened_at, now):
    return max((now - opened_at).days, 0)


def compute_regulatory_kpis(now=None):
    """المؤشرات الرقابية الأربعة وفق حدود POL-RM02 (PRD §4.7)."""
    now = now or timezone.now()
    max_age = 0
    material_qs = _open_findings(is_material=True)
    material_count = material_qs.count()
    for opened_at in material_qs.values_list("opened_at", flat=True):
        max_age = max(max_age, _age_days(opened_at, now))

    aml_material_qs = _open_findings(is_material=True, risk_category=RiskCategory.AML_CTF)
    aml_material_count = aml_material_qs.count()

    aml_minor_qs = _open_findings(is_material=False, risk_category=RiskCategory.AML_CTF)
    aml_minor_count = aml_minor_qs.count()
    aml_minor_max_age = 0
    for opened_at in aml_minor_qs.values_list("opened_at", flat=True):
        aml_minor_max_age = max(aml_minor_max_age, _age_days(opened_at, now))

    return [
        {
            "key": "regulatory_unprocessed",
            "value": _open_findings(source=Source.REGULATORY_REPORT).count(),
            "target": 0,
            "ok": _open_findings(source=Source.REGULATORY_REPORT).count() == 0,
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
            "value": aml_material_count,
            "target": 0,
            "ok": aml_material_count == 0,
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


def _aware(*args):
    return timezone.make_aware(timezone.datetime(*args))


def _year_bounds(year):
    return _aware(year, 1, 1), _aware(year + 1, 1, 1)


def compute_closure_rate(year):
    """ملاحظات مغلقة خلال السنة ÷ إجمالي الملاحظات المفتوحة حتى نهاية السنة (§4.20)."""
    start, end = _year_bounds(year)
    closed_count = Finding.objects.filter(
        is_deleted=False,
        closed_at__isnull=False,
        closed_at__range=(start, end),
    ).count()
    total_count = Finding.objects.filter(
        is_deleted=False,
        opened_at__lt=end,
    ).count()
    rate = round(closed_count * 100 / total_count) if total_count else None
    return closed_count, total_count, rate


def compute_avg_closure_days(year):
    start, end = _year_bounds(year)
    durations = [
        (closed_at - opened_at).days
        for opened_at, closed_at in Finding.objects.filter(
            is_deleted=False,
            closed_at__isnull=False,
            closed_at__range=(start, end),
        ).values_list("opened_at", "closed_at")
    ]
    avg = round(sum(durations) / len(durations)) if durations else None
    return len(durations), avg


def compute_repeat_rate(year):
    start, end = _year_bounds(year)
    total_count = Finding.objects.filter(
        is_deleted=False,
        opened_at__range=(start, end),
    ).count()
    repeat_count = Finding.objects.filter(
        is_deleted=False,
        opened_at__range=(start, end),
        is_repeat=True,
    ).count()
    rate = round(repeat_count * 100 / total_count) if total_count else None
    return repeat_count, total_count, rate


def compute_plan_compliance(year, quarter=None):
    """مهام منفذة ÷ مهام مخططة (D18) — الاستبعاد: المهام الملغاة."""
    qs = Engagement.objects.filter(engagement_year=year, is_deleted=False).exclude(
        status=EngagementStatus.CANCELLED
    )
    if quarter:
        qs = qs.filter(quarter=quarter)
    planned = qs.count()
    executed = qs.filter(status=EngagementStatus.COMPLETED).count()
    rate = round(executed * 100 / planned) if planned else None
    return executed, planned, rate


def compute_high_severity_trend(year):
    """عدد ملاحظات «عالية» مفتوحة في كل ربع (D22) — الهدف: اتجاه تنازلي."""
    series = []
    for idx, quarter_value in enumerate(Quarter.values, start=1):
        start = _aware(year, 3 * (idx - 1) + 1, 1)
        end = _aware(year, 3 * idx + 1, 1) if idx < 4 else _aware(year + 1, 1, 1)
        count = Finding.objects.filter(
            is_deleted=False,
            severity=Severity.HIGH,
            opened_at__gte=start,
            opened_at__lt=end,
        ).count()
        series.append({"quarter": quarter_value, "count": count})
    descending = all(
        series[i]["count"] >= series[i + 1]["count"] for i in range(len(series) - 1)
    )
    return series, descending




def compute_performance_kpis(year, quarter=None):
    """المؤشرات الأداء الخمسة ربع السنوية (PRD §4.7 — خطة 2026)."""
    closed_count, total_count, closure_rate = compute_closure_rate(year)
    closed_n, avg_days = compute_avg_closure_days(year)
    repeat_count, repeat_total, repeat_rate = compute_repeat_rate(year)
    executed, planned, plan_rate = compute_plan_compliance(year, quarter)
    series, descending = compute_high_severity_trend(year)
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
    year = year or timezone.localdate().year
    return {
        "year": year,
        "quarter": quarter,
        "regulatory": compute_regulatory_kpis(now=now),
        "performance": compute_performance_kpis(year, quarter),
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


def compute_periodic_review_summary(year, quarter=None):
    """مؤشرات سجل الأعمال الرقابية الدورية (تحسين ق6 — إضافة v1.1) — قراءة فقط."""
    from apps.periodic_review.models import Result, TransactionType

    reviews, months = _periodic_review_scope(year, quarter)
    total = reviews.count()
    accepted = reviews.filter(result=Result.ACCEPTED).count()
    returned = reviews.filter(result=Result.RETURNED_FOR_COMPLETION).count()
    violation = reviews.filter(result=Result.VIOLATION).count()
    violation_rate = round(violation * 100 / total, 1) if total else None
    by_type = []
    for type_value, label in TransactionType.choices:
        scoped = reviews.filter(transaction_type=type_value)
        by_type.append(
            {
                "label": label,
                "total": scoped.count(),
                "accepted": scoped.filter(result=Result.ACCEPTED).count(),
                "returned": scoped.filter(result=Result.RETURNED_FOR_COMPLETION).count(),
                "violation": scoped.filter(result=Result.VIOLATION).count(),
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
    monthly = [
        {"month": month, "count": reviews.filter(transaction_date__month=month).count()}
        for month in months
    ]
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


def save_annual_opinion(report, user, body):
    """كتابة/تعديل مسودة الرأي المهني السنوي — حامل report.create فقط (D-08 خيار ب)."""
    from django.core.exceptions import PermissionDenied

    from apps.reports.models import AnnualAuditOpinion, ReportState, ReportType

    if not user.has_permission("report.create"):
        raise PermissionDenied()
    if report.report_type != ReportType.ANNUAL_INTERNAL_AUDIT:
        raise ValueError("annual opinion applies to annual_internal_audit reports only")
    if report.state not in {ReportState.DRAFT, ReportState.UNDER_REVIEW}:
        raise ValueError("opinion editable only before report approval")
    body = (body or "").strip()
    if not body:
        raise ValueError("opinion body is required")
    opinion = AnnualAuditOpinion.objects.filter(report=report).first()
    if opinion is None:
        opinion = AnnualAuditOpinion(report=report, body=body, prepared_by=user)
    else:
        if opinion.approved_at is not None:
            raise ValueError("approved opinion is frozen")
        opinion.body = body
    opinion.save()
    return opinion


def approve_annual_opinion(report, user):
    """اعتماد الرأي المهني السنوي — حامل report.approve مختلف عن مُعِدّه (D-08 خيار ب)."""
    from django.core.exceptions import PermissionDenied

    from apps.reports.models import AnnualAuditOpinion, ReportType

    if not user.has_permission("report.approve"):
        raise PermissionDenied()
    if report.report_type != ReportType.ANNUAL_INTERNAL_AUDIT:
        raise ValueError("annual opinion applies to annual_internal_audit reports only")
    opinion = AnnualAuditOpinion.objects.filter(report=report).first()
    if opinion is None or not opinion.body.strip():
        raise ValueError("a drafted opinion is required before approval")
    if opinion.approved_at is not None:
        raise ValueError("opinion already approved")
    if opinion.prepared_by_id == user.pk:
        raise PermissionDenied()
    opinion.approved_by = user
    opinion.approved_at = timezone.now()
    opinion.save()
    return opinion
