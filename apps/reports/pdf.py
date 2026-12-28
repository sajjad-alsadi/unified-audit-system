import hashlib
import json
import logging
import re
import textwrap
import unicodedata
from functools import cache
from io import BytesIO

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.template.loader import render_to_string
from django.utils import translation
from django.utils.translation import gettext as _

from apps.core.stored_files import StoredFileGuard
from apps.correspondence.services import report_approver_title, report_issuer_for
from apps.findings.models import Impact, Likelihood, Severity, compute_severity
from apps.reports.bidi import isolate_words
from apps.reports.models import (
    LEGACY_TEMPLATE,
    ReportState,
    ReportTextVersion,
    ReportType,
    ReportVersion,
    TextKey,
    version_upload_path,
)
from apps.settings_i18n.models import SystemSettings

logger = logging.getLogger(__name__)
_version_files = StoredFileGuard(ReportVersion, logger)
discard_on_failure = _version_files.discard_on_failure  # يوضع خارج `transaction.atomic` التي تحفظ النسخة


class PdfUnavailableError(Exception):
    pass


class NoPdfTemplateError(Exception):
    """لا قالب PDF رسمياً لنوع التقرير؛ يُرفض الإصدار والمعاينة بدل الطباعة بقالب نوع آخر (م-43)."""


class FrozenContentError(Exception):
    """لقطة الاعتماد مفقودة أو لا تطابق بصمتها أو مخطط قالبها، فلا يُصدر منها ولا يُصحَّح (م-36). `reason` يُكتب في سجل التدقيق."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


# القوالب الرسمية المتاحة لكل نوع (م-43)، وبقية الأنواع لا تُصدر PDF حتى يُعتمد لها قالب.
# حزمة الإدارة لها مسارها وقالبها المستقلان.
PDF_TEMPLATES = {
    ReportType.ENGAGEMENT_RESULTS: "reports/engagement_results_v2_pdf.html",
    ReportType.ANNUAL_INTERNAL_AUDIT: "reports/annual_internal_audit_pdf.html",
}
# لتقرير نتائج التدقيق المعتمد قبل 0.28.0 وحده (docs/specs/correspondence.md §12.3)
LEGACY_RESULTS_TEMPLATE = "reports/engagement_results_pdf.html"
OLD_SCHEMA, FORM_SCHEMA = 1, 2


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
    """جالب موارد WeasyPrint مقصور على مجلدي الخطوط والشعار (ن-14).

    المحمّل الافتراضي يفتح أي file:// وأي http(s)://؛ فلو أُدرج نص غير مهرَّب في قالب PDF يوماً
    لأمكنه تضمين ملفات الخادم في التقرير. هنا لا يُقبل إلا ملف داخل PDF_FONTS_DIR أو PDF_ASSETS_DIR وروابط data:.
    """
    global _FETCHER_CLASS
    if _FETCHER_CLASS is None:
        from pathlib import Path
        from urllib.parse import unquote, urlsplit
        from urllib.request import url2pathname

        from weasyprint.urls import URLFetcher

        class LocalAssetsURLFetcher(URLFetcher):
            def fetch(self, url, headers=None):
                parts = urlsplit(url)
                scheme = parts.scheme.lower()
                if scheme == "data":
                    return super().fetch(url, headers)
                if scheme == "file" and parts.netloc in ("", "localhost"):
                    allowed = [Path(folder).resolve() for folder in (settings.PDF_FONTS_DIR, settings.PDF_ASSETS_DIR)]
                    target = Path(url2pathname(unquote(parts.path))).resolve()
                    if any(map(target.is_relative_to, allowed)) and target.is_file():
                        return super().fetch(target.as_uri(), headers)
                raise ValueError("resource outside the PDF fonts and assets directories is not allowed")

        _FETCHER_CLASS = LocalAssetsURLFetcher
    return _FETCHER_CLASS(allowed_protocols=("file", "data"), allow_redirects=False)


def html_to_pdf(html):
    """تحويل HTML إلى PDF بجالب الموارد المقصور على الخطوط والشعار وأساس روابط داخل مجلدها (ن-14)."""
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


def _numbered_findings(report):
    """[(1.1، ملاحظة)…]: ما يُطبع من ملاحظات المهمة، برقمه في التقرير."""
    if report.engagement_id is None:
        return []
    findings = report.engagement.findings.filter(is_deleted=False).exclude(status="draft").order_by("finding_number")
    return [(f"1.{index}", finding) for index, finding in enumerate(findings, start=1)]


def _findings_rows(report):
    rows = []
    for number, finding in _numbered_findings(report):
        rows.append(
            {
                "number": number,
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
    context = build_report_context(report, watermarked=False)
    engagement = context["engagement"]
    snapshot = {
        "schema": OLD_SCHEMA,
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


def _matrix_rows():
    """المصفوفة التي تُحسب بها درجة الخطر الآن. تُجمَّد خلاياها في اللقطة، فلا يغيّر تعديلها تقريراً اعتُمد قبله."""
    return {
        "impacts": [impact.label for impact in Impact],
        "rows": [
            {
                "likelihood": likelihood.label,
                "cells": [
                    {"severity": severity.value, "label": severity.label}
                    for severity in (Severity(compute_severity(likelihood, impact)) for impact in Impact)
                ],
            }
            for likelihood in Likelihood
        ],
    }


def _person(user):
    return user.full_name or user.username


def _approver(report, department):
    if report.approved_by_id is None:
        return {"name": "", "title": ""}
    return {"name": _person(report.approved_by), "title": report_approver_title(report.approved_issuer, department)}


def build_form_snapshot(report):
    """لقطة القالب المطابق للنموذج (PRD 4.8): بالعربية أياً كانت لغة الواجهة، وبلا السبب وفئة الخطر واجتماع المناقشة."""
    engagement = report.engagement
    with translation.override("ar"):
        system = SystemSettings.load()
        snapshot = {
            "schema": FORM_SCHEMA,
            "app_version": settings.APP_VERSION,
            "header": {
                "company": system.company_name,
                "department": system.division_name,
                "division": engagement.get_division_display() if engagement else "",
            },
            "footer": system.report_footer_text,
            "engagement": None
            if engagement is None
            else {
                "number": engagement.engagement_number,
                "is_unscheduled": engagement.is_unscheduled,
                "title_ar": engagement.title_ar,
                "client": engagement.linked_entity.name_ar if engagement.linked_entity_id else "",
                "scope": engagement.scope,
            },
            "period": {"from": report.covers_from, "to": report.covers_to},
            "texts": _effective_texts(),
            "matrix": _matrix_rows(),
            "findings": [
                {
                    "number": number,
                    "title": finding.title_ar,
                    "type": finding.finding_type,
                    "type_label": finding.get_finding_type_display(),
                    "severity": finding.severity,
                    "severity_label": finding.get_severity_display(),
                    "statement": finding.statement,
                    "effect": finding.effect,
                    "recommendation": finding.recommendation_summary,
                }
                for number, finding in _numbered_findings(report)
            ],
            "preparers": [_person(user) for user in report.printed_preparers()],
            "approver": _approver(report, system.division_name),
        }
        return json.loads(json.dumps(snapshot, cls=DjangoJSONEncoder))


def rendering_for(report):
    """(القالب، باني لقطته): المصدر الوحيد لاختيارهما (docs/specs/correspondence.md §12.3). القالب None لما لا قالب لنوعه."""
    if report.report_type != ReportType.ENGAGEMENT_RESULTS:
        return PDF_TEMPLATES.get(report.report_type), build_report_snapshot
    if report.template_family == LEGACY_TEMPLATE:
        return LEGACY_RESULTS_TEMPLATE, build_report_snapshot
    return PDF_TEMPLATES[report.report_type], build_form_snapshot


def _uses_form(report):
    return rendering_for(report)[1] is build_form_snapshot


def build_snapshot(report):
    """لقطة المحتوى الحالي، بالعربية أياً كانت لغة الواجهة: وثيقة رسمية تُحفظ وتُطبع."""
    with translation.override("ar"):
        return rendering_for(report)[1](report)


def approved_snapshot(report):
    """لقطة الاعتماد بعد فحص بصمتها ومخططها، أو None لما اعتُمد بالقالب القديم قبل حفظ اللقطات."""
    content = report.approved_content
    if content is None:
        if _uses_form(report):
            raise FrozenContentError("approved_content_missing")
        return None
    return _checked(report, content, report.approved_content_sha256, "approved_content")


def _checked(report, content, sha256, name):
    """المحتوى المحفوظ بعد فحص بصمته ومخطط قالب تقريره. `name` ما يُسجَّل في سبب الرفض."""
    if snapshot_sha256(content) != sha256:
        raise FrozenContentError(f"{name}_mismatch")
    if content.get("schema") != (FORM_SCHEMA if _uses_form(report) else OLD_SCHEMA):
        raise FrozenContentError(f"{name}_schema_mismatch")
    return content


def correction_snapshot(report):
    """محتوى التصحيح عند تقديمه: الحالي، وفي القالب الجديد يبقى المُعدّون والفترة كما اعتُمدا، وخانة المعتمد فارغة حتى يُعتمد."""
    if not _uses_form(report):
        return build_snapshot(report)
    approved = approved_snapshot(report)
    return {
        **build_snapshot(report),
        "preparers": approved["preparers"],
        "period": approved["period"],
        "approver": {"name": "", "title": ""},
    }


def submitted_correction_content(correction):
    """محتوى التصحيح كما قُدّم بعد فحص بصمته، وبصمة لقطة الأصل في القالب الجديد."""
    if _uses_form(correction.report):
        approved_snapshot(correction.report)
    return _checked(correction.report, correction.content, correction.content_sha256, "correction_content")


def issued_correction_snapshot(content, approver):
    """ما يصدر: محتوى التصحيح كما قُدّم ومعه من اعتمده ومنصبه الآن.

    لا يُقرأ من البيانات غيرهما، إلا اسم القسم في منصبه للقالبين السابق والسنوي: لقطتهما لا تحمله.
    """
    is_form = content["schema"] == FORM_SCHEMA
    with translation.override("ar"):
        department = content["header"]["department"] if is_form else SystemSettings.load().division_name
        title = report_approver_title(report_issuer_for(approver), department)
    return {**content, "approver" if is_form else "correction_approver": {"name": _person(approver), "title": title}}


def preview_snapshot(report):
    """لقطة الاعتماد، أو None لما يُعاين من بياناته الحالية."""
    if _uses_form(report) and report.state == ReportState.APPROVED:
        return approved_snapshot(report)
    return report.approved_content


# آخر الخطوط في القالب هو DejaVu Sans، وحروف Tajawal كلها فيه؛ فالمغطّى ما في هذين الملفين لكل وزن
FONT_FILES = {False: ("NotoNaskhArabic-Regular.ttf", "DejaVuSans.ttf"), True: ("NotoNaskhArabic-Bold.ttf", "DejaVuSans-Bold.ttf")}


@cache
def _covered(bold):
    """رموز يطبعها القالب من خطوطه بهذا الوزن."""
    from fontTools.ttLib import TTFont

    covered = set()
    for name in FONT_FILES[bold]:
        with TTFont(settings.PDF_FONTS_DIR / name, lazy=True) as font:
            covered |= font.getBestCmap().keys()
    return frozenset(covered)


VISIBLE_FORMATS = {*range(0x0600, 0x0606), 0x06DD, 0x070F, 0x0890, 0x0891, 0x08E2, 0x110BD, 0x110CD}  # علامات أرقام تُرسم وصنفها Cf
SELECTORS = {*range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)}
FILLERS = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0}


def prints_nothing(character):
    code, category = ord(character), unicodedata.category(character)
    if category == "Cf":
        return code not in VISIBLE_FORMATS
    return category in ("Cc", "Zs", "Zl", "Zp") or code in SELECTORS or code in FILLERS


def _printed_texts(snapshot):
    """(الموضع، النص، أهو عريض) لكل ما يُطبع من اللقطة."""
    header, engagement, approver, texts = snapshot["header"], snapshot["engagement"] or {}, snapshot["approver"], snapshot["texts"]
    yield _("اسم الشركة في الإعدادات"), header["company"], True
    yield _("اسم القسم في الإعدادات"), header["department"], True
    yield _("اسم الشعبة"), header["division"], True
    yield _("تذييل التقارير في الإعدادات"), snapshot["footer"], True
    yield _("رقم المهمة"), str(engagement.get("number", "")), False
    yield _("اسم عميل التدقيق"), engagement.get("client", ""), False
    yield _("نطاق المهمة"), engagement.get("scope", ""), False
    yield _("نص المقدمة"), texts.get(TextKey.INTRODUCTION, ""), False
    yield _("نص الإيضاحات"), texts.get(TextKey.CLARIFICATIONS, ""), False
    for finding in snapshot["findings"]:
        number = {"number": finding["number"]}
        yield _("عنوان الملاحظة %(number)s") % number, finding["title"], False
        yield _("نوع الملاحظة %(number)s") % number, finding["type_label"], False
        yield _("درجة خطر الملاحظة %(number)s") % number, finding["severity_label"], True
        yield _("نص الملاحظة %(number)s") % number, finding["statement"], False
        yield _("أثر الملاحظة %(number)s") % number, finding["effect"], False
        yield _("توصية الملاحظة %(number)s") % number, finding["recommendation"], False
    for name in snapshot["preparers"]:
        yield _("اسم المُعدّ «%(name)s»") % {"name": name}, name, True
    yield _("اسم المعتمد"), approver["name"], True
    yield _("منصب المعتمد"), approver["title"], True


# رموز خطَّي Word ‏Symbol وWingdings: يحملها اللصق بأرقام خاصة بلا معنى خارجهما، فتُطبع بنظيرها العادي الذي تغطيه خطوط التقرير.
# ما اختلف معناه بين الخطين أُخذ بمعناه نقطةً في القوائم، وما لا يُعرف قصده يبقى خارج الجدول فيُطبع رقمه.
WORD_SYMBOLS = {
    "\uf0b7": "•",  # Symbol: نقطة القائمة المعتادة
    "\uf0a7": "▪",  # Wingdings: مربع صغير
    "\uf0d8": "➢",  # Wingdings: رأس سهم
    "\uf0fc": "✓",  # Wingdings: علامة صح
    "\uf0a8": "□",  # Wingdings: مربع فارغ
    "\uf076": "❖",  # Wingdings: معيّن
    "\uf0e0": "→",  # Wingdings: سهم «-->» الذي يحوّله Word
    "\uf0fb": "✗",  # Wingdings: علامة خطأ
    "\uf0fd": "☒",  # Wingdings: خانة بعلامة خطأ
    "\uf0fe": "☑",  # Wingdings: خانة بعلامة صح
}
JOINER = "\u200d"
SKIN_TONES = {chr(code) for code in range(0x1F3FB, 0x1F400)}


def _with_markers(text, bold):
    """(النص كما يُطبع بهذا الوزن، ما لا تغطيه خطوطه): نظير رموز Word، و«[U+2705]» لكل رمز بلا خط.

    الرمز التعبيري المركّب علامة لكل رمز ظاهر فيه: لون البشرة بعد رمز، والواصل بعد علامة، ليسا رمزين بذاتهما.
    """
    printed, missing = [], []
    after_symbol = after_marker = False
    for char in text:
        if char in SKIN_TONES and after_symbol or char == JOINER and after_marker:
            continue
        char = WORD_SYMBOLS.get(char, char)
        if ord(char) in _covered(bold) or prints_nothing(char):
            printed.append(char)
            if ord(char) in SELECTORS:
                continue
            after_marker = False
        else:
            printed.append(f"[U+{ord(char):04X}]")
            missing.append(char)
            after_marker = True
        after_symbol = unicodedata.category(char) in ("So", "Cn")  # Cn: رمز أحدث من جدول Python
    return "".join(printed), list(dict.fromkeys(missing))


BOLD_PARTS = {"header", "footer", "preparers", "approver"}


def _marked(value, bold=False):
    """اللقطة بنصوصها بعد `_with_markers`، بوزن كل نص كما في `_printed_texts`."""
    if isinstance(value, str):
        return _with_markers(value, bold)[0]
    if isinstance(value, dict):
        return {key: _marked(item, bold or key in BOLD_PARTS or key == "severity_label") for key, item in value.items()}
    return [_marked(item, bold) for item in value] if isinstance(value, list) else value


def unprintable_places(texts) -> str:
    """كل رمز يُطبع رقمه بدل شكله مع موضعه، من (الموضع، النص، أهو عريض)؛ فارغ إن طُبع كل شيء."""
    places = []
    for place, text, bold in texts:
        if missing := _with_markers(text, bold)[1]:
            places.append(f"{place}: " + "، ".join(f"\u2068{char}\u2069 (U+{ord(char):04X})" for char in missing))
    return "؛ ".join(places)


def print_warning(snapshot) -> str | None:
    """تنبيه بكل رمز يُطبع رقمه بدل شكله وموضعه، أو None. لا يوقف إجراءً: قد لا يملك أحد تعديل النص بعد إرساله."""
    places = unprintable_places(_printed_texts(snapshot))
    return _("رموز لا تغطيها خطوط التقرير يُطبع رقم كل منها بدل شكله — %(places)s.") % {"places": places} if places else None


def report_print_warning(report) -> str | None:
    """`print_warning` لما سيُطبع: لقطة الاعتماد إن وُجدت، وإلا البيانات الحالية. للقالب المطابق للنموذج وحده."""
    return print_warning(report.approved_content or build_form_snapshot(report)) if _uses_form(report) else None


def snapshot_sha256(snapshot):
    """بصمة حتمية للقطة (مفاتيح مرتّبة)؛ تُسجَّل عند الاعتماد ويُتحقق منها قبل الإصدار (م-36)."""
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
            "watermarked": watermarked,
            "version_no": version_no,
            # الرقم بجانب اللقطة لا فيها: يُمنح بعد تجميدها، فلا تتغير بصمتها
            "display_number": report.display_number,
            "official_dated_on": report.official_dated_on,
            "has_internal_number": report.has_internal_number,
            "font_dir": settings.PDF_FONTS_DIR.as_uri(),
        }
    )
    return context


# مساحة الصفحة وسطرها بالمليمتر عند 13pt، وعرض النص في خانتي النموذج؛ تتبع CSS في القالب
PAGE_HEIGHT, LINE_HEIGHT, CELL_PADDING = 147, 7.2, 2.6
STATEMENT_WIDTH, SIDE_WIDTH = 153, 107
SIDE_MIN_HEIGHT = 20
CHAR_WIDTH = 2.7  # فوق متوسط الخط بربعه، والحروف العريضة تُحسب حرفين
WIDE_CHARS = re.compile("[سشصضفپچڤگٸA-Zmw@%©—…]")


def _lines(text, width):
    """عدد أسطر النص في هذا العرض، بتقدير يميل إلى الزيادة."""
    widened = WIDE_CHARS.sub(r"\g<0>\g<0>", text.replace("][U+", "] [U+"))  # السطر ينقسم بين علامتين متلاصقتين
    return sum(max(1, len(textwrap.wrap(line, int(width / CHAR_WIDTH)))) for line in widened.split("\n"))


def _cell_height(text, width):
    return CELL_PADDING + LINE_HEIGHT * (1 + _lines(text, width))  # سطر للعنوان الفرعي


def _heading_height(finding):
    """صفّا الرقم والعنوان والنوع، ويتكرران في كل صفحة."""
    title = _lines(f"{_('عنوان الملاحظة:')} {finding['title']}", STATEMENT_WIDTH - 36)
    return 2 * CELL_PADDING + LINE_HEIGHT * (title + 1)


def is_long(finding, reserved=0):
    """هل تُطبع الملاحظة بصفوف كاملة العرض تنقسم بين الصفحات، لا بشكل النموذج الذي لا ينقسم؟ عند الشك: نعم.

    `reserved` ما يلزم بقاؤه معها في صفحتها، وهو التوقيع بعد الأخيرة.
    """
    sides = sum(max(SIDE_MIN_HEIGHT, _cell_height(finding[name], SIDE_WIDTH)) for name in ("effect", "recommendation"))
    return _heading_height(finding) + max(_cell_height(finding["statement"], STATEMENT_WIDTH), sides) + reserved > PAGE_HEIGHT


TAIL_LENGTH = 250  # نحو أربعة أسطر
SENTENCE_ENDS = (r"\n+", r"(?<=[.؛؟!])\s+")
WORD_ENDS = (r"\s+", r"(?<=\])(?=\[U\+)")  # أو بين علامتي رمزين متلاصقتين


def _split_tail(text):
    """(النص، ذيله): الذيل من آخر فقرة أو جملة قصيرة، وإلا فآخر كلماته."""
    start = max(0, len(text) - TAIL_LENGTH)
    for boundary in SENTENCE_ENDS + WORD_ENDS:
        cuts = [match for match in re.finditer(boundary, text) if match.start() >= start and text[match.end() :].strip()]
        if cuts:
            cut = cuts[-1] if boundary in SENTENCE_ENDS else cuts[0]
            return text[: cut.start()], text[cut.end() :]
    return text, ""


def _last_row_height(finding, text):
    """ترويسة الملاحظة وخانة توصيتها بهذا النص، بعرض الصفحة."""
    return _heading_height(finding) + _cell_height(text, STATEMENT_WIDTH + SIDE_WIDTH)


def _with_signature_tail(finding, reserved):
    """آخر توصية طويلة: لا يعود WeasyPrint إلى داخل الخانة ليُبقي شيئاً منها مع التوقيع، فيُفصل ذيلها في صف يرافقه."""
    alone = _last_row_height(finding, finding["recommendation"]) + reserved
    if not finding["is_long"] or alone <= PAGE_HEIGHT:
        return finding
    text, tail = _split_tail(finding["recommendation"])
    return {**finding, "recommendation": text, "recommendation_tail": tail}


PREPARERS_PER_ROW = 4
NAME_WIDTH = 35


def _signature_height(rows, approver):
    """هوامش التوقيع وعنوانه، ثم لكل صف مكان التوقيع والأسماء."""
    prepared = sum(15 + 8 * max(_lines(name, NAME_WIDTH) for name in row) for row in rows)
    approved = 15 + 8 * sum(_lines(part, 85) for part in approver.values())
    return 9 + 8 + max(prepared, approved)


# فوق ثمانية مُعدّين بأسماء طويلة: أسماؤهم بخط أصغر (بالنقطة) وعمود أعرض، ومكان التوقيع أقصر؛ تتبع `.sg.small` في القالب
FULL_SIZE, SMALL_SIZES, SMALL_GAP = 14, range(13, 6, -1), 10
SMALL_NAME_WIDTH, SMALL_APPROVER_WIDTH = 44, 77


def _small_signature_height(rows, approver, size):
    line, scale = size * 0.46, FULL_SIZE / size
    prepared = sum(SMALL_GAP + line * max(_lines(name, SMALL_NAME_WIDTH * scale) for name in row) for row in rows)
    approved = SMALL_GAP + 8 * sum(_lines(part, SMALL_APPROVER_WIDTH) for part in approver.values())
    return 9 + 8 + max(prepared, approved)


def _signature(rows, approver, last):
    """(شكل التوقيع، ارتفاعه) ليبقى مع آخر ملاحظة: إلى ثمانية بشكل النموذج، وفوقها أكبر خط يتسع.

    ما لا يتسع بأصغر خط لا صفحة تحمله، فيُقسم بين صفوف الأسماء بدل أن ينفرد بصفحته.
    """
    height = _signature_height(rows, approver)
    if len(rows) <= 2:
        return {}, height
    room = PAGE_HEIGHT - 20  # صندوق «لا ملاحظات»
    if last is not None:
        text, tail = _split_tail(last["recommendation"])
        room = PAGE_HEIGHT - _last_row_height(last, tail or text)
    if height <= room:
        return {}, height
    for size in SMALL_SIZES:
        height = _small_signature_height(rows, approver, size)
        if height <= room:
            return {"size": size}, height
    return {"size": size, "split": True}, room


SCOPE_WIDTH, SCOPE_LINES = 80, 12


TEXT_STYLE = "\ufe0e"
SHAPING = {*range(0x200B, 0x2010), *range(0x202A, 0x202F), *range(0x2060, 0x206A), 0x061C, 0x00AD, 0xFEFF}


def _printed(character):
    """الرمز كما يُطبع: بلا ما لا يُرى ولا يغطيه خط، ومع الرمز التصويري طلب شكله النصي، وإلا أخذه Pango من خط الخادم الملوّن."""
    code = ord(character)
    if code < 0x0300 and character.isprintable() or character in "\n\r\t" or code in SHAPING:
        return character
    if prints_nothing(character) and (code in SELECTORS or code not in _covered(False)):
        return " " if character.isspace() else ""
    return character + TEXT_STYLE if code >= 0x2000 and unicodedata.category(character) in ("So", "Sm", "Po", "Sk") else character


def _printable(value):
    """القيمة بنصوصها كما تُطبع: رموزها من الخطوط المضمّنة، وكلماتها غير العربية معزولة الاتجاه، على عمقها. ورمز الدرجة صنف CSS لا نص."""
    if isinstance(value, str):
        return "".join(map(_printed, isolate_words(value)))
    if isinstance(value, dict):
        return {key: item if key == "severity" else _printable(item) for key, item in value.items()}
    return [_printable(item) for item in value] if isinstance(value, list) else value


def printable_text(text, bold=False):
    """نص كما يُطبع بهذا الوزن من الخطوط المضمّنة وحدها، برقم كل رمز لا تغطيه. لما يُطبع خارج التقارير كالكتب."""
    return _printable(_with_markers(text, bold)[0])


CLAUSE = re.compile(r"\s*(?:(?P<number>[0-9٠-٩]{1,2}-)(?![0-9٠-٩])|(?P<letter>[\u0621-\u064A]\.))\s*(?P<text>.*)")


def _clauses(text):
    """أسطر الإيضاحات: «1-» و«أ.» في أول السطر يُعلَّقان ويبدأ النص بعدهما."""
    clauses = []
    for line in filter(str.strip, text.splitlines()):
        match = CLAUSE.fullmatch(line)
        clauses.append(
            {"marker": match["number"] or match["letter"], "sub": bool(match["letter"]), "text": match["text"]}
            if match
            else {"marker": "", "sub": False, "text": line}
        )
    return clauses


def _form_context(report, snapshot, watermarked, version_no):
    """اللقطة تبقى كما كُتبت، والعلامات تُوضع هنا قبل تقدير الأسطر: فلا يمس تعديل جدولها بصمة، ويطبع التصحيح كالأصل."""
    snapshot = _marked(snapshot)
    names = snapshot["preparers"]
    rows = [names[start : start + PREPARERS_PER_ROW] for start in range(0, len(names), PREPARERS_PER_ROW)]
    signature, reserved = _signature(rows, snapshot["approver"], snapshot["findings"][-1] if snapshot["findings"] else None)
    findings = [{**finding, "is_long": is_long(finding)} for finding in snapshot["findings"]]
    if findings:
        last = findings[-1]
        findings[-1] = _with_signature_tail({**last, "is_long": is_long(last, reserved)}, reserved)
    texts = snapshot["texts"]
    return {
        **_printable(snapshot),
        "findings": _printable(findings),
        "introduction": _printable(texts.get(TextKey.INTRODUCTION, "")),
        "clauses": _printable(_clauses(texts.get(TextKey.CLARIFICATIONS, ""))),
        "period": {name: (day or "").replace("-", "/") for name, day in snapshot["period"].items()},
        "preparer_rows": _printable(rows),
        "signature": signature,
        "scope_below": _lines((snapshot["engagement"] or {}).get("scope", ""), SCOPE_WIDTH) > SCOPE_LINES,
        "official_reference": report.official_reference,
        "correction_no": version_no if version_no and version_no > 1 else None,
        "watermarked": watermarked,
        "font_dir": settings.PDF_FONTS_DIR.as_uri(),
        "assets_dir": settings.PDF_ASSETS_DIR.as_uri(),
    }


def render_report_pdf_bytes(report, watermarked=True, version_no=None, snapshot=None, force_watermark=False):
    """يُعرض PDF دائماً من لقطة: المخزَّنة عند تمريرها، وإلا لقطة حية للمعاينة. وبالعربية أياً كانت لغة الواجهة.

    تسقط العلامة عن كل تقرير صادر؛ و`force_watermark` يبقيها على ما لم يُعتمد من محتواه، وهو تصحيح ينتظر القرار.
    """
    template_name = rendering_for(report)[0]
    if template_name is None:
        raise NoPdfTemplateError(report.report_type)
    if snapshot is None:
        snapshot = build_snapshot(report)
    context = _form_context if _uses_form(report) else _context_from_snapshot
    watermarked = force_watermark or (watermarked and not report.is_issued)
    with translation.override("ar"):
        html = render_to_string(template_name, context(report, snapshot, watermarked, version_no))
    return html_to_pdf(html)


def generate_report_version(report, created_by, watermarked, snapshot=None, correction_reason=""):
    """نسخة PDF مرقّمة من لقطة محددة؛ بلا لقطة تُبنى لقطة حية وتُسجَّل بصمتها (م-36)."""
    if not has_pdf_template(report.report_type):
        raise NoPdfTemplateError(report.report_type)
    if snapshot is None:
        snapshot = build_snapshot(report)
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
