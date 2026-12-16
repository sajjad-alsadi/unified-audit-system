from io import BytesIO

from django.conf import settings
from django.template.loader import render_to_string

from apps.reports.models import ReportTextVersion, ReportVersion, TextKey


class PdfUnavailableError(Exception):
    pass


def weasyprint_available():
    try:
        import weasyprint  # noqa: F401
    except Exception:
        return False
    return True


def _effective_texts():
    from django.utils import timezone

    texts = {}
    for key in TextKey.values:
        version = (
            ReportTextVersion.objects.filter(text_key=key, effective_from__lte=timezone.localdate())
            .order_by("-effective_from", "-created_at")
            .first()
        )
        if version is not None:
            texts[key] = version.body
    return texts


def _findings_rows(report):
    if report.engagement_id is None:
        return []
    findings = (
        report.engagement.findings.filter(is_deleted=False)
        .exclude(status="draft")
        .order_by("finding_number")
    )
    rows = []
    for index, finding in enumerate(findings, start=1):
        rows.append(
            {
                "number": f"1.{index}",
                "finding_number": finding.finding_number,
                "title": finding.title_ar,
                "statement": finding.statement,
                "cause": finding.cause,
                "effect": finding.effect,
                "recommendation": finding.recommendation_summary,
                "severity": finding.severity,
                "severity_label": finding.get_severity_display(),
                "is_material": finding.is_material,
                "risk_category_label": finding.get_risk_category_display(),
                "status_label": finding.get_status_display(),
            }
        )
    return rows


def _annual_extras(report):
    from apps.planning.models import AnnualPlan, PlanStatus
    from apps.reports.models import AnnualAuditOpinion, ReportType
    from apps.reports.services import compute_kpis

    if report.report_type != ReportType.ANNUAL_INTERNAL_AUDIT:
        return {}
    return {
        "annual_kpis": compute_kpis(year=report.period_year, quarter=None),
        "annual_opinion": AnnualAuditOpinion.objects.filter(
            report=report, approved_at__isnull=False
        )
        .select_related("prepared_by", "approved_by")
        .first(),
        "next_year_plan": AnnualPlan.objects.filter(
            year=report.period_year + 1,
            status=PlanStatus.EFFECTIVE,
            is_deleted=False,
        ).first(),
    }


def build_report_context(report, watermarked=True, version_no=None):
    engagement = report.engagement
    return {
        "report": report,
        "engagement": engagement,
        "engagement_ref": report.engagement_ref,
        "findings": _findings_rows(report),
        "texts": _effective_texts(),
        "watermarked": watermarked and not report.is_issued,
        "version_no": version_no,
        "font_dir": settings.PDF_FONTS_DIR.as_uri(),
        **_annual_extras(report),
    }


def render_report_pdf_bytes(report, watermarked=True, version_no=None):
    try:
        from weasyprint import HTML
    except Exception as exc:
        raise PdfUnavailableError(str(exc)) from exc

    html = render_to_string(
        "reports/engagement_results_pdf.html",
        build_report_context(report, watermarked=watermarked, version_no=version_no),
    )
    pdf = HTML(string=html, base_url=f"{settings.BASE_DIR}/").write_pdf()
    return bytes(pdf)


def generate_report_version(report, created_by, watermarked):
    next_no = (report.versions.order_by("-version_no").values_list("version_no", flat=True).first() or 0) + 1
    content = render_report_pdf_bytes(report, watermarked=watermarked, version_no=next_no)
    version = ReportVersion(
        report=report,
        version_no=next_no,
        created_by=created_by,
        is_watermarked=watermarked,
    )
    version.file.save(f"report_{report.period_year}_{report.report_number}_v{next_no}.pdf", BytesIO(content), save=False)
    version.save()
    return version
