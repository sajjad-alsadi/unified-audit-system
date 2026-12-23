import hashlib
import logging
from io import BytesIO

from django.conf import settings
from django.template.loader import render_to_string

from apps.core.stored_files import StoredFileGuard
from apps.reports.models import ReportTextVersion, ReportType, ReportVersion, TextKey, version_upload_path

logger = logging.getLogger(__name__)
_version_files = StoredFileGuard(ReportVersion, logger)
discard_on_failure = _version_files.discard_on_failure  # يوضع خارج `transaction.atomic` التي تحفظ النسخة


class PdfUnavailableError(Exception):
    pass


class NoPdfTemplateError(Exception):
    """لا قالب PDF رسمياً لنوع التقرير؛ يُرفض الإصدار والمعاينة بدل الطباعة بقالب نوع آخر (م-43)."""


# القوالب الرسمية المتاحة لكل نوع (م-43). قالب نتائج التدقيق يحوي أقسام التقرير السنوي (§3.3)؛
# وبقية الأنواع لا تُصدر PDF حتى يُعتمد لها قالب. حزمة الإدارة لها مسارها وقالبها المستقلان.
PDF_TEMPLATES = {
    ReportType.ENGAGEMENT_RESULTS: "reports/engagement_results_pdf.html",
    ReportType.ANNUAL_INTERNAL_AUDIT: "reports/engagement_results_pdf.html",
}


def has_pdf_template(report_type):
    return report_type in PDF_TEMPLATES


def weasyprint_available():
    try:
        import weasyprint  # noqa: F401
    except Exception:
        return False
    return True


_FETCHER_CLASS = None


def pdf_url_fetcher():
    """جالب موارد WeasyPrint مقصور على مجلد الخطوط (ن-14).

    المحمّل الافتراضي يفتح أي file:// وأي http(s)://؛ فلو أُدرج نص غير مهرَّب في قالب PDF يوماً
    لأمكنه تضمين ملفات الخادم في التقرير. هنا لا يُقبل إلا ملف داخل PDF_FONTS_DIR وروابط data:.
    """
    global _FETCHER_CLASS
    if _FETCHER_CLASS is None:
        from pathlib import Path
        from urllib.parse import unquote, urlsplit
        from urllib.request import url2pathname

        from weasyprint.urls import URLFetcher

        class FontsOnlyURLFetcher(URLFetcher):
            def fetch(self, url, headers=None):
                parts = urlsplit(url)
                scheme = parts.scheme.lower()
                if scheme == "data":
                    return super().fetch(url, headers)
                if scheme == "file" and parts.netloc in ("", "localhost"):
                    fonts_dir = Path(settings.PDF_FONTS_DIR).resolve()
                    target = Path(url2pathname(unquote(parts.path))).resolve()
                    if target.is_relative_to(fonts_dir) and target.is_file():
                        return super().fetch(target.as_uri(), headers)
                raise ValueError("resource outside the PDF fonts directory is not allowed")

        _FETCHER_CLASS = FontsOnlyURLFetcher
    return _FETCHER_CLASS(allowed_protocols=("file", "data"), allow_redirects=False)


def html_to_pdf(html):
    """تحويل HTML إلى PDF بجالب الموارد المقصور على الخطوط وأساس روابط داخل مجلدها (ن-14)."""
    try:
        from weasyprint import HTML
    except Exception as exc:
        raise PdfUnavailableError(str(exc)) from exc
    base_url = f"{settings.PDF_FONTS_DIR.as_uri()}/"
    return bytes(HTML(string=html, base_url=base_url, url_fetcher=pdf_url_fetcher()).write_pdf())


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


def build_report_snapshot(report):
    """لقطة JSON لمحتوى التقرير كما يُعرض في PDF (م-36).

    تُبنى من build_report_context نفسه ثم تُحوَّل إلى قيم JSON بسيطة، فتُخزَّن عند الاعتماد
    ويُصدر منها لاحقاً بالمحتوى ذاته مهما تغيرت البيانات الحية.
    """
    import json

    from django.core.serializers.json import DjangoJSONEncoder

    context = build_report_context(report, watermarked=False)
    engagement = context["engagement"]
    snapshot = {
        "schema": 1,
        "report": {
            "report_type": report.report_type,
            "period_year": report.period_year,
            "report_number": report.report_number,
            "period_quarter": report.period_quarter,
            "get_period_quarter_display": report.get_period_quarter_display() if report.period_quarter else "",
        },
        "engagement": None
        if engagement is None
        else {
            "title_ar": engagement.title_ar,
            "linked_entity": {"name_ar": engagement.linked_entity.name_ar if engagement.linked_entity_id else ""},
            "lead_supervisor": {
                "full_name": engagement.lead_supervisor.full_name if engagement.lead_supervisor_id else ""
            },
        },
        "engagement_ref": context["engagement_ref"],
        "findings": context["findings"],
        "texts": context["texts"],
    }
    if "annual_kpis" in context:
        opinion = context["annual_opinion"]
        plan = context["next_year_plan"]
        snapshot["annual_kpis"] = context["annual_kpis"]
        snapshot["annual_opinion"] = None if opinion is None else {
            "body": opinion.body,
            "prepared_by": str(opinion.prepared_by),
            "approved_by": str(opinion.approved_by) if opinion.approved_by_id else "",
            "approved_at": opinion.approved_at,
        }
        snapshot["next_year_plan"] = None if plan is None else {
            "title_ar": plan.title_ar,
            "year": plan.year,
            "get_status_display": plan.get_status_display(),
            "external_decision_ref": plan.external_decision_ref,
        }
    return json.loads(json.dumps(snapshot, cls=DjangoJSONEncoder))


def snapshot_sha256(snapshot):
    """بصمة حتمية للقطة (مفاتيح مرتّبة)؛ تُسجَّل عند الاعتماد ويُتحقق منها قبل الإصدار (م-36)."""
    import json

    canonical = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _context_from_snapshot(report, snapshot, watermarked, version_no):
    from django.utils.dateparse import parse_datetime

    context = dict(snapshot)
    opinion = context.get("annual_opinion")
    if opinion and isinstance(opinion.get("approved_at"), str):
        context["annual_opinion"] = {**opinion, "approved_at": parse_datetime(opinion["approved_at"])}
    context.update(
        {
            "watermarked": watermarked and not report.is_issued,
            "version_no": version_no,
            # الرقم بجانب اللقطة لا فيها: يُمنح بعد تجميدها، فلا تتغير بصمتها
            "display_number": report.display_number,
            "official_dated_on": report.official_dated_on,
            "has_internal_number": report.has_internal_number,
            "font_dir": settings.PDF_FONTS_DIR.as_uri(),
        }
    )
    return context


def render_report_pdf_bytes(report, watermarked=True, version_no=None, snapshot=None):
    """يُعرض PDF دائماً من لقطة: المخزَّنة عند تمريرها، وإلا لقطة حية للمعاينة."""
    template_name = PDF_TEMPLATES.get(report.report_type)
    if template_name is None:
        raise NoPdfTemplateError(report.report_type)
    if snapshot is None:
        snapshot = build_report_snapshot(report)
    html = render_to_string(
        template_name,
        _context_from_snapshot(report, snapshot, watermarked, version_no),
    )
    return html_to_pdf(html)


def generate_report_version(report, created_by, watermarked, snapshot=None, correction_reason=""):
    """نسخة PDF مرقّمة من لقطة محددة؛ بلا لقطة تُبنى لقطة حية وتُسجَّل بصمتها (م-36)."""
    if not has_pdf_template(report.report_type):
        raise NoPdfTemplateError(report.report_type)
    if snapshot is None:
        snapshot = build_report_snapshot(report)
    next_no = (report.versions.order_by("-version_no").values_list("version_no", flat=True).first() or 0) + 1
    content = render_report_pdf_bytes(report, watermarked=watermarked, version_no=next_no, snapshot=snapshot)
    version = ReportVersion(
        report=report,
        version_no=next_no,
        created_by=created_by,
        is_watermarked=watermarked,
        sha256=hashlib.sha256(content).hexdigest(),
        content_sha256=snapshot_sha256(snapshot),
        correction_reason=correction_reason,
    )
    with discard_on_failure():
        version.file = _version_files.save(version_upload_path(version, report.version_filename(next_no)), BytesIO(content))
        version.save()
    return version
