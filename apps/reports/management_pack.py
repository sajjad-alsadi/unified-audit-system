"""حزمة التقرير الإداري (M7-03) — قرار D-14.

PDF موحّد يُبنى من مصادر الحساب القائمة (بدون إعادة احتساب): الملخص التنفيذي،
مؤشرات §4.7 مقابل حدود التحمل، الملاحظات الجوهرية المفتوحة، المتأخرات، الخطة
السنوية، ورسوم M7-02 بلوحة `PDF_PALETTE`. النسخة الصادرة نسخة `ReportVersion`
append-only ببصمة SHA-256، ويُسجَّل توزيعها عبر `reports.distribution` الحالي
بقيادة صلاحية `report.distribute`، والمستلم رئيس التدقيق الداخلي، ونطاق
التداول «محدود التداول» في تذييل القالب.
"""

from io import BytesIO

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
from django.template.loader import render_to_string
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.findings.models import Finding, Status
from apps.planning.models import AnnualPlan, PlanStatus
from apps.reports.charts import PDF_PALETTE, bar_chart, line_chart
from apps.reports.labels import PERFORMANCE_LABELS, REGULATORY_HINTS, REGULATORY_LABELS
from apps.reports.models import PeriodicReport, ReportType
from apps.reports.pdf import PdfUnavailableError
from apps.reports.services import (
    MATERIAL_OPEN_MAX_AGE_DAYS,
    compute_kpis,
    compute_periodic_review_summary,
)


def _open_findings():
    # المسودات ليست ملاحظات رسمية مفتوحة (م-40).
    return Finding.objects.filter(is_deleted=False).exclude(status__in=[Status.CLOSED, Status.DRAFT])


def build_pack_context(year, watermarked=False, version_no=None):
    today = timezone.localdate()
    kpis = compute_kpis(year=year, quarter=None)
    periodic_summary = compute_periodic_review_summary(year, quarter=None)

    kpi_rows = []
    for kpi in kpis["regulatory"]:
        kpi_rows.append(
            {
                "group": "regulatory",
                "key": kpi["key"],
                "label": REGULATORY_LABELS[kpi["key"]],
                "hint": REGULATORY_HINTS[kpi["key"]],
                "value": kpi["value"],
                "target": kpi["target"],
                "ok": kpi["ok"],
            }
        )
    for kpi in kpis["performance"]:
        kpi_rows.append(
            {
                "group": "performance",
                "key": kpi["key"],
                "label": PERFORMANCE_LABELS[kpi["key"]],
                "hint": "",
                "value": kpi.get("value"),
                "target": kpi.get("target"),
                "ok": kpi["ok"],
            }
        )

    opened_qs = Finding.objects.filter(is_deleted=False, opened_at__year=year).exclude(status=Status.DRAFT)
    material_qs = _open_findings().filter(is_material=True).order_by("opened_at")
    material_findings = []
    for finding in material_qs:
        material_findings.append(
            {
                "pk": finding.pk,
                "finding_number": finding.finding_number,
                "title": finding.title_ar,
                "severity_label": finding.get_severity_display(),
                "severity": finding.severity,
                "risk_category_label": finding.get_risk_category_display(),
                "status_label": finding.get_status_display(),
                "opened_at": timezone.localtime(finding.opened_at).date(),
                "age_days": max((today - timezone.localtime(finding.opened_at).date()).days, 0),
            }
        )
    overdue_findings = []
    for finding in (
        _open_findings()
        .filter(closure_due_date__lt=today)
        .select_related("engagement", "engagement__linked_entity")
        .order_by("closure_due_date")
    ):
        overdue_findings.append(
            {
                "pk": finding.pk,
                "finding_number": finding.finding_number,
                "title": finding.title_ar,
                "entity": (
                    finding.engagement.linked_entity.name_ar
                    if finding.engagement_id and finding.engagement.linked_entity_id
                    else "—"
                ),
                "closure_due_date": finding.closure_due_date,
                "days_late": (today - finding.closure_due_date).days,
            }
        )

    current_plan = AnnualPlan.objects.filter(year=year, status=PlanStatus.EFFECTIVE, is_deleted=False).first()
    next_plan = AnnualPlan.objects.filter(
        year=year + 1, status=PlanStatus.EFFECTIVE, is_deleted=False
    ).first()
    # إعادة استخدام نتائج compute_kpis بدل إعادة الحساب (ن-16).
    performance = {kpi["key"]: kpi for kpi in kpis["performance"]}
    closure_rate = performance["closure_rate"]["value"]
    avg_days = performance["avg_closure_days"]["value"]
    plan_rate = performance["plan_compliance"]["value"]

    summary = {
        "year": year,
        "opened_count": opened_qs.count(),
        "closed_count": opened_qs.filter(closed_at__isnull=False).count(),
        "open_count": _open_findings().count(),
        "material_open": len(material_findings),
        "material_max_age": max((row["age_days"] for row in material_findings), default=0),
        "material_age_limit": MATERIAL_OPEN_MAX_AGE_DAYS,
        "overdue_count": len(overdue_findings),
        "closure_rate": closure_rate,
        "avg_closure_days": avg_days,
        "plan_compliance": plan_rate,
        "regulatory_breaches": sum(1 for kpi in kpis["regulatory"] if not kpi["ok"]),
        "performance_misses": sum(1 for kpi in kpis["performance"] if not kpi["ok"]),
    }

    by_key = performance
    relative_items = [
        (str(PERFORMANCE_LABELS["closure_rate"]), by_key["closure_rate"]["value"]),
        (str(PERFORMANCE_LABELS["repeat_rate"]), by_key["repeat_rate"]["value"]),
        (str(PERFORMANCE_LABELS["plan_compliance"]), by_key["plan_compliance"]["value"]),
    ]
    trend_items = [
        (entry["quarter"].upper(), entry["count"])
        for entry in by_key["high_severity_trend"]["series"]
    ]
    monthly_items = [(str(row["month"]), row["count"]) for row in periodic_summary["monthly"]]

    charts = {
        "performance_bars": bar_chart(
            chart_id="pack-perf-bars",
            title=str(_("مؤشرات الأداء النسبية")),
            description=str(_("نسبة إغلاق الملاحظات وتكرار الملاحظات والالتزام بالخطة (%)")),
            items=relative_items,
            palette=PDF_PALETTE,
            value_suffix="%",
        ),
        "high_severity_trend": line_chart(
            chart_id="pack-high-severity",
            title=str(_("اتجاه الملاحظات عالية الخطورة")),
            description=str(_("عدد الملاحظات عالية الخطورة المفتوحة في كل ربع")),
            points=trend_items,
            palette=PDF_PALETTE,
        ),
        "periodic_monthly": line_chart(
            chart_id="pack-periodic-monthly",
            title=str(_("الاتجاه الشهري للقيود الدورية")),
            description=str(_("عدد القيود في سجل الأعمال الرقابية الدورية لكل شهر")),
            points=monthly_items,
            palette=PDF_PALETTE,
        ),
    }

    return {
        "year": year,
        "version_no": version_no,
        "watermarked": watermarked,
        "generated_on": today,
        "summary": summary,
        "kpi_rows": kpi_rows,
        "material_findings": material_findings,
        "overdue_findings": overdue_findings,
        "current_plan": current_plan,
        "next_plan": next_plan,
        "charts": charts,
        "font_dir": settings.PDF_FONTS_DIR.as_uri(),
    }


def render_management_pack_pdf_bytes(year, watermarked=False, version_no=None):
    from apps.reports.pdf import html_to_pdf

    with translation.override("ar"):  # وثيقة مطبوعة عربية مهما كانت لغة الواجهة
        html = render_to_string(
            "reports/management_pack_pdf.html",
            build_pack_context(year, watermarked=watermarked, version_no=version_no),
        )
    return html_to_pdf(html)


def _next_report_number(year):
    return (
        PeriodicReport.objects.filter(period_year=year).aggregate(models.Max("report_number"))[
            "report_number__max"
        ]
        or 0
    ) + 1


PACK_CREATE_ATTEMPTS = 3


def get_or_create_pack_report(year, user):
    """تقرير الحزمة للسنة؛ تصادم الرقم مع طلب متزامن يُعاد بمحاولة جديدة بدل خطأ 500 (ن-12)."""
    for attempt in range(PACK_CREATE_ATTEMPTS):
        report = (
            PeriodicReport.objects.filter(report_type=ReportType.MANAGEMENT_PACK, period_year=year)
            .order_by("-report_number")
            .first()
        )
        if report is not None:
            return report
        try:
            with transaction.atomic():
                return PeriodicReport.objects.create(
                    report_type=ReportType.MANAGEMENT_PACK,
                    period_year=year,
                    report_number=_next_report_number(year),
                    created_by=user,
                )
        except IntegrityError:
            if attempt == PACK_CREATE_ATTEMPTS - 1:
                raise ValidationError(_("تم إنشاء تقرير آخر في اللحظة ذاتها؛ أعد المحاولة."))
    raise ValidationError(_("تم إنشاء تقرير آخر في اللحظة ذاتها؛ أعد المحاولة."))


def generate_management_pack_version(report, created_by):
    # رقم النسخة يُحسب على صف التقرير المقفل (ن-12): طلبان متزامنان لا يحسبان الرقم نفسه.
    report = PeriodicReport.objects.select_for_update().get(pk=report.pk)
    next_no = (report.versions.order_by("-version_no").values_list("version_no", flat=True).first() or 0) + 1
    content = render_management_pack_pdf_bytes(
        year=report.period_year, watermarked=False, version_no=next_no
    )
    from apps.reports.models import ReportVersion

    version = ReportVersion(
        report=report,
        version_no=next_no,
        created_by=created_by,
        is_watermarked=False,
    )
    version.file.save(
        f"management_pack_{report.period_year}_v{next_no}.pdf", BytesIO(content), save=False
    )
    version.save()
    return version


def generate_and_distribute(report, user, distributed_on, channel, actor_ip=None):
    """توليد نسخة جديدة وتسجيل توزيعها للمستلم المعتمد (D-14) — تُعاد كلمة المرور هنا، وكل عرض لاحق لها يُسجَّل (م-38)."""
    from apps.auditlog.service import record
    from apps.reports.distribution import create_distribution
    from apps.reports.models import RecipientEntity

    with transaction.atomic():
        version = generate_management_pack_version(report, user)
        distribution, password = create_distribution(
            version=version,
            recipient_entity=RecipientEntity.INTERNAL_AUDIT_HEAD,
            distributed_on=distributed_on,
            channel=channel,
            created_by=user,
        )
        record(
            "management_pack_generated",
            actor=user,
            ip=actor_ip,
            object_type="reports.PeriodicReport",
            object_id=report.pk,
            version_no=version.version_no,
            sha256=version.sha256,
        )
        record(
            "report_distributed",
            actor=user,
            ip=actor_ip,
            object_type="reports.ReportDistribution",
            object_id=distribution.pk,
            report_id=str(report.pk),
            recipient_entity=RecipientEntity.INTERNAL_AUDIT_HEAD.value,
        )
    return version, distribution, password
