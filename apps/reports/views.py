import hashlib
import logging
from io import BytesIO

import openpyxl
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DataError, IntegrityError, models, transaction
from django.db.models import Case, F, IntegerField, When
from django.db.models.functions import Cast, ExtractYear, Substr
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_POST

from apps.accounts.middleware import client_ip
from apps.accounts.permissions import permits, require_permission
from apps.auditlog.service import record
from apps.core.editor import render_editor, saved
from apps.core.pagination import paginate
from apps.core.parsing import parse_ui_date
from apps.core.sorting import apply_sort
from apps.correspondence.services import (
    awaits_opening_by,
    create_end_draft,
    first_results_report,
    issue_report_entry,
    log_letter_failure,
    may_request_letters,
    report_entry_for,
    report_issuer_for,
)
from apps.engagements.models import Engagement
from apps.findings.models import Status
from apps.notifications import service as notification_service
from apps.planning.models import AnnualPlan, PlanStatus, Quarter
from apps.planning.views import plan_detail
from apps.reports import actions, corrections
from apps.reports import distribution as distribution_service
from apps.reports import importer as importer_service
from apps.reports import pdf as pdf_service
from apps.reports.catalog import CATALOG
from apps.reports.forms import CorrectionReasonForm, RejectionReasonForm, ReportDetailsForm
from apps.reports.labels import (
    PERFORMANCE_LABELS,
    REGULATORY_HINTS,
    REGULATORY_LABELS,
)
from apps.reports.models import (
    FORM_TEMPLATE,
    PERIOD_FIELDS,
    AnnualAuditOpinion,
    CorrectionStatus,
    PeriodicReport,
    RecipientEntity,
    ReportCorrection,
    ReportDistribution,
    ReportImportBatch,
    ReportState,
    ReportTextVersion,
    ReportType,
    ReportVersion,
    TextKey,
)
from apps.reports.services import (
    approve_annual_opinion,
    compute_kpis,
    compute_periodic_review_summary,
    opinion_actions,
    save_annual_opinion,
)

logger = logging.getLogger(__name__)

# gettext_lazy (ن-17): تُترجم عند العرض بلغة الطلب.
PERIODIC_LABELS = {
    "total": gettext_lazy("إجمالي القيود"),
    "accepted": gettext_lazy("مقبولة"),
    "returned": gettext_lazy("أُعيدت لاستيفاء"),
    "violation": gettext_lazy("مخالفة"),
    "violation_rate": gettext_lazy("نسبة المخالفات"),
}

REGULATORY_ICONS = {
    "regulatory_unprocessed": "inbox",
    "material_open": "alert-triangle",
    "aml_material_open": "ban",
    "aml_minor_open": "shield-check",
}

PERFORMANCE_ICONS = {
    "closure_rate": "clipboard-check",
    "avg_closure_days": "clock",
    "repeat_rate": "calendar-sync",
    "plan_compliance": "calendar-days",
    "high_severity_trend": "alert-triangle",
}

PERIODIC_ICONS = {
    "total": "file-search",
    "accepted": "clipboard-check",
    "returned": "inbox",
    "violation": "alert-triangle",
    "violation_rate": "alert-triangle",
}


def _regulatory_cards(regulatory):
    cards = []
    for kpi in regulatory:
        hint = REGULATORY_HINTS[kpi["key"]]
        if "extra" in kpi:
            hint = f"{hint} — {kpi['extra']} يوماً"
        cards.append(
            {
                "label": REGULATORY_LABELS[kpi["key"]],
                "value": kpi["value"],
                "hint": hint,
                "tone": None if kpi["ok"] else "danger",
                "icon": REGULATORY_ICONS[kpi["key"]],
            }
        )
    return cards


def _performance_cards(performance):
    cards = []
    for kpi in performance:
        key = kpi["key"]
        label = PERFORMANCE_LABELS[key]
        if key == "high_severity_trend":
            series_text = " · ".join(
                f"{entry['quarter'].upper()}: {'—' if entry['count'] is None else entry['count']}"
                for entry in kpi["series"]
            )
            cards.append(
                {
                    "label": label,
                    "value": series_text,
                    "hint": _("الهدف: اتجاه تنازلي"),
                    "tone": None if kpi["ok"] else "danger",
                    "icon": PERFORMANCE_ICONS[key],
                }
            )
            continue
        value = kpi["value"]
        if value is None:
            display = "—"
        elif key in {"closure_rate", "repeat_rate", "plan_compliance"}:
            display = f"{value}%"
        else:
            display = f"{value} يوماً"
        numerator = kpi.get("numerator")
        denominator = kpi.get("denominator")
        hint = ""
        if numerator is not None and denominator is not None:
            hint = f"{numerator} / {denominator}"
        cards.append(
            {
                "label": label,
                "value": display,
                "hint": hint,
                "tone": None if kpi["ok"] else "danger",
                "icon": PERFORMANCE_ICONS[key],
            }
        )
    return cards


@login_required
@require_permission("reports.view_all")
def kpi_dashboard(request):
    year = request.GET.get("year")
    try:
        year = int(year)
    except (TypeError, ValueError):
        year = timezone.localdate().year
    quarter = request.GET.get("quarter")
    if quarter not in Quarter.values:
        quarter = None
    kpis = compute_kpis(year=year, quarter=quarter)
    periodic_summary = compute_periodic_review_summary(
        year, quarter, include_financial=request.user.has_permission("advance.view")
    )
    periodic_cards = [
        {
            "label": PERIODIC_LABELS["total"],
            "value": periodic_summary["total"],
            "icon": PERIODIC_ICONS["total"],
        },
        {
            "label": PERIODIC_LABELS["accepted"],
            "value": periodic_summary["accepted"],
            "icon": PERIODIC_ICONS["accepted"],
        },
        {
            "label": PERIODIC_LABELS["returned"],
            "value": periodic_summary["returned"],
            "icon": PERIODIC_ICONS["returned"],
        },
        {
            "label": PERIODIC_LABELS["violation"],
            "value": periodic_summary["violation"],
            "icon": PERIODIC_ICONS["violation"],
        },
        {
            "label": PERIODIC_LABELS["violation_rate"],
            "value": f"{periodic_summary['violation_rate']}%" if periodic_summary["violation_rate"] is not None else "—",
            "icon": PERIODIC_ICONS["violation_rate"],
        },
    ]
    return render(
        request,
        "reports/kpi_dashboard.html",
        {
            "kpis": kpis,
            "regulatory_cards": _regulatory_cards(kpis["regulatory"]),
            "performance_cards": _performance_cards(kpis["performance"]),
            "periodic_summary": periodic_summary,
            "periodic_cards": periodic_cards,
            "charts": _kpi_charts(kpis, periodic_summary),
            "selected_year": year,
            "selected_quarter": quarter,
            "year_options": range(timezone.localdate().year - 2, timezone.localdate().year + 2),
            "quarter_options": Quarter.choices,
        },
    )


def _kpi_charts(kpis, periodic_summary):
    """رسوم لوحة المؤشرات — نفس مصدر أرقام البطاقات والجداول والتصدير (M7-02)."""
    from apps.reports.charts import UI_PALETTE, bar_chart, line_chart

    by_key = {kpi["key"]: kpi for kpi in kpis["performance"]}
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
    return {
        "performance_bars": bar_chart(
            chart_id="kpi-perf-bars",
            title=str(_("مؤشرات الأداء النسبية")),
            description=str(_("نسبة إغلاق الملاحظات وتكرار الملاحظات والالتزام بالخطة (%)")),
            items=relative_items,
            palette=UI_PALETTE,
            value_suffix="%",
        ),
        "high_severity_trend": line_chart(
            chart_id="kpi-high-severity",
            title=str(_("اتجاه الملاحظات عالية الخطورة")),
            description=str(_("عدد الملاحظات عالية الخطورة المفتوحة في كل ربع")),
            points=trend_items,
            palette=UI_PALETTE,
        ),
        "periodic_monthly": line_chart(
            chart_id="kpi-periodic-monthly",
            title=str(_("الاتجاه الشهري للقيود الدورية")),
            description=str(_("عدد القيود في سجل الأعمال الرقابية الدورية لكل شهر")),
            points=monthly_items,
            palette=UI_PALETTE,
        ),
        "performance_rows": [
            (
                label,
                "—" if value is None else f"{value}%",
                by_key[key].get("target"),
            )
            for (key, label, value) in (
                ("closure_rate", PERFORMANCE_LABELS["closure_rate"], by_key["closure_rate"]["value"]),
                ("repeat_rate", PERFORMANCE_LABELS["repeat_rate"], by_key["repeat_rate"]["value"]),
                ("plan_compliance", PERFORMANCE_LABELS["plan_compliance"], by_key["plan_compliance"]["value"]),
            )
        ],
        "high_severity_rows": trend_items,
    }


@login_required
@require_permission("reports.view_all")
def kpi_export(request):
    year = request.GET.get("year")
    try:
        year = int(year)
    except (TypeError, ValueError):
        year = timezone.localdate().year
    quarter = request.GET.get("quarter")
    if quarter not in Quarter.values:
        quarter = None
    kpis = compute_kpis(year=year, quarter=quarter)
    periodic_summary = compute_periodic_review_summary(
        year, quarter, include_financial=request.user.has_permission("advance.view")
    )
    sections = [
        (str(_("المؤشرات الرقابية")), _regulatory_cards(kpis["regulatory"])),
        (str(_("مؤشرات الأداء الربع سنوية")), _performance_cards(kpis["performance"])),
        (
            str(_("مؤشرات سجل الأعمال الرقابية الدورية")),
            [
                {"label": card["label"], "value": card["value"]}
                for card in [
                    {
                        "label": PERIODIC_LABELS["total"],
                        "value": periodic_summary["total"],
                    },
                    {
                        "label": PERIODIC_LABELS["accepted"],
                        "value": periodic_summary["accepted"],
                    },
                    {
                        "label": PERIODIC_LABELS["returned"],
                        "value": periodic_summary["returned"],
                    },
                    {
                        "label": PERIODIC_LABELS["violation"],
                        "value": periodic_summary["violation"],
                    },
                    {
                        "label": PERIODIC_LABELS["violation_rate"],
                        "value": (
                            f"{periodic_summary['violation_rate']}%"
                            if periodic_summary["violation_rate"] is not None
                            else "—"
                        ),
                    },
                ]
            ],
        ),
    ]
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = str(_("لوحة المؤشرات"))
    sheet.sheet_view.rightToLeft = True
    if quarter:
        scope = f"{year} — {dict(Quarter.choices)[quarter]}"
    else:
        scope = str(year)
    sheet.append([str(_("لوحة المؤشرات")), scope])
    sheet.append([])
    for section_title, cards in sections:
        sheet.append([section_title])
        sheet.append([str(_("المؤشر")), str(_("القيمة")), str(_("ملاحظة"))])
        for card in cards:
            sheet.append([str(card["label"]), card["value"], str(card.get("hint") or "")])
        sheet.append([])
    sheet.append([str(_("التوزيع حسب نوع المعاملة"))])
    sheet.append([str(_("النوع")), str(_("الإجمالي")), str(_("مقبولة")), str(_("مُعادة للاستكمال")), str(_("مخالفة"))])
    for entry in periodic_summary["by_type"]:
        sheet.append(
            [
                str(entry["label"]),
                entry["total"],
                entry["accepted"],
                entry["returned"],
                entry["violation"],
            ]
        )
    # تصدير لوحة المؤشرات حدث تدقيق: بعد فحص الصلاحية وقبل إرجاع الملف، وفشل التسجيل يفشل الطلب (AGENTS §5)
    with transaction.atomic():
        record(
            "kpi_exported",
            actor=request.user,
            ip=client_ip(request),
            object_type="Export",
            year=year,
            quarter=quarter or "",
            rows=sheet.max_row,
        )
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    filename = f"kpi-{timezone.localdate().isoformat()}.xlsx"
    return FileResponse(buffer, as_attachment=True, filename=filename)


REPORT_SORTS = {
    "number": "number_key",
    "type": "report_type",
    "year": "period_year",
}


def _number_key():
    """سنة الرقم المعروض ثم الرقم عدداً: 4/1/9 قبل 4/2/10. والتسلسل ما بعد «4/1/» في الرقم الرسمي."""
    sequence = Cast(Substr("official_reference", 5), IntegerField())
    return Case(
        When(official_reference="", then=F("period_year") * 1_000_000 + F("report_number")),
        default=ExtractYear("official_dated_on") * 1_000_000 + sequence,
        output_field=IntegerField(),
    )


@login_required
@require_permission("reports.view_all")
def report_list(request):
    reports = PeriodicReport.objects.select_related("engagement").annotate(number_key=_number_key())
    reports = apply_sort(request, reports, REPORT_SORTS, ("-period_year", "-report_number"))
    catalog_rows = [
        {
            "label": report_type.label,
            "meta": {
                "recipient": meta["recipient"],
                "source": meta["source"],
                "periodicity_label": meta["periodicity"].label,
                "format_label": meta["format"].label,
            },
        }
        for report_type, meta in CATALOG.items()
    ]
    page, querystring = paginate(request, reports)
    return render(
        request,
        "reports/report_list.html",
        {
            "page_obj": page,
            "catalog_rows": catalog_rows,
            "querystring": querystring,
            "can": {
                "create": permits(request.user, report_create),
                "view_kpis": permits(request.user, kpi_dashboard),
                "view_role_exchange": permits(request.user, role_exchange),
                "manage_texts": permits(request.user, text_list),
                "import": permits(request.user, import_dashboard),
            },
        },
    )


def _report_form_context(request, errors=None):
    return {
        "catalog_rows": [
            {"report_type": report_type.value, "label": report_type.label, "meta": meta}
            for report_type, meta in CATALOG.items()
        ],
        "quarter_choices": Quarter.choices,
        "engagements": Engagement.objects.filter(is_deleted=False).order_by("-engagement_year", "sequence"),
        "errors": errors or {},
        "report_type_choices": [
            choice
            for choice in ReportType.choices
            if choice[0] != ReportType.MANAGEMENT_PACK
        ],
    }


@login_required
@require_permission("report.create")
def report_create(request):
    errors = {}
    if request.method == "POST":
        report_type = request.POST.get("report_type")
        year = request.POST.get("period_year")
        quarter = request.POST.get("period_quarter") or ""
        month = request.POST.get("period_month") or None
        engagement_id = request.POST.get("engagement") or None
        if report_type not in ReportType.values or report_type == ReportType.MANAGEMENT_PACK:
            errors["report_type"] = _("نوع التقرير غير معروف.")
        try:
            year = int(year)
        except (TypeError, ValueError):
            errors["period_year"] = _("السنة رقم غير صالح.")
            year = None
        if month is not None:
            try:
                month = int(month)
                if not 1 <= month <= 12:
                    raise ValueError
            except (TypeError, ValueError):
                errors["period_month"] = _("الشهر يجب أن يكون بين 1 و12.")
                month = None
        engagement = None
        if engagement_id:
            engagement = Engagement.objects.filter(pk=engagement_id, is_deleted=False).first()
            if engagement is None:
                errors["engagement"] = _("المهمة غير موجودة.")
        if report_type == ReportType.ENGAGEMENT_RESULTS and engagement is None:
            errors["engagement"] = _("تقرير نتائج تدقيق الأعمال يتطلب ربط مهمة تدقيق.")
        if not errors and year is not None:
            for _attempt in range(3):
                try:
                    with transaction.atomic():
                        number = (
                            PeriodicReport.objects.filter(period_year=year).aggregate(models.Max("report_number"))[
                                "report_number__max"
                            ]
                            or 0
                        ) + 1
                        report = PeriodicReport.objects.create(
                            report_type=report_type,
                            engagement=engagement,
                            period_year=year,
                            period_quarter=quarter if quarter in Quarter.values else "",
                            period_month=month,
                            report_number=number,
                            created_by=request.user,
                        )
                        record(
                            "report_created",
                            actor=request.user,
                            ip=client_ip(request),
                            object_type="reports.PeriodicReport",
                            object_id=report.pk,
                            report_type=report_type,
                            period_year=year,
                            report_number=number,
                        )
                except IntegrityError:
                    if _attempt == 2:
                        errors["__all__"] = _("تم إنشاء تقرير آخر في اللحظة ذاتها؛ أعد المحاولة.")
                        break
                else:
                    messages.success(request, _("أُنشئ التقرير بنجاح."))
                    return saved(request, redirect("reports:report_detail", pk=report.pk))
    return render_editor(request, "reports/report_form.html", _report_form_context(request, errors))


@login_required
@require_permission("reports.view_all")
def report_detail(request, pk):
    report = get_object_or_404(
        PeriodicReport.objects.select_related("engagement", "created_by", "reviewed_by", "approved_by"),
        pk=pk,
    )
    versions = report.versions.select_related("created_by").order_by("-version_no")
    distributions = ReportDistribution.objects.filter(version__report=report).select_related("version")
    texts = {
        key: (
            ReportTextVersion.objects.filter(text_key=key, effective_from__lte=timezone.localdate())
            .order_by("-effective_from", "-created_at")
            .first()
        )
        for key in TextKey.values
    }
    opinion = None
    if report.report_type == ReportType.ANNUAL_INTERNAL_AUDIT:
        opinion = AnnualAuditOpinion.objects.filter(report=report).select_related("prepared_by", "approved_by").first()
    requests = list(report.corrections.select_related("submitted_by", "decided_by", "version"))
    pending = next((correction for correction in requests if correction.is_pending), None)
    return render(
        request,
        "reports/report_detail.html",
        {
            "report": report,
            "preparers": report.printed_preparers(),
            "shows_details": report.report_type == ReportType.ENGAGEMENT_RESULTS,
            "sees_attendees": actions.may_see_attendees(request.user, report),
            "register_entry": report_entry_for(request.user, report),
            **_offered_actions(request.user, report, opinion),
            "correction": pending,
            "decided_corrections": [correction for correction in requests if correction != pending],
            **(_offered_decisions(request.user, pending) if pending else {}),
            "versions": versions,
            "distributions": distributions,
            "recipient_entity_choices": RecipientEntity.choices,
            "texts": texts,
            "state_choices": ReportState.choices,
            "annual_opinion": opinion,
            "next_year_plan": (
                AnnualPlan.objects.filter(
                    year=report.period_year + 1,
                    status=PlanStatus.EFFECTIVE,
                    is_deleted=False,
                ).first()
                if report.report_type == ReportType.ANNUAL_INTERNAL_AUDIT
                else None
            ),
        },
    )


def _offered_actions(user, report, opinion):
    """`can`: ما يقبله الخادم من هذا المستخدم الآن. وما له وينقصه إعداد يُعرض سببه بدل زره."""
    views = {
        "edit_details": report_details_edit,
        "submit": report_submit_review,
        "review": report_review,
        "return_draft": report_return_draft,
        "approve": report_approve,
        "issue": report_issue,
        "correct": report_correct,
    }
    can, problems = {}, {}
    for action, view in views.items():
        mine = permits(user, view) and actions.is_open(action, report)
        refusal = actions.refusal(action, user, report) if mine else None
        can[action] = mine and refusal is None
        if refusal and refusal.shown:
            problems[action] = refusal.message
    opinion_can = opinion_actions(user, report, opinion)
    can["write_opinion"] = permits(user, annual_opinion_write) and opinion_can["write_opinion"]
    can["approve_opinion"] = permits(user, annual_opinion_approve) and opinion_can["approve_opinion"]
    can["preview"] = permits(user, report_pdf) and actions.may_preview(report)
    can["distribute"] = permits(user, report_distribute) and actions.distributable_version(report) is not None
    can["view_password"] = permits(user, distribution_password)
    can["download_protected"] = permits(user, distribution_download)
    can["open_plan"] = permits(user, plan_detail)
    return {
        "can": can,
        "submit_problem": problems.get("submit") or problems.get("review"),
        "approve_problem": problems.get("approve"),
        "issue_problem": problems.get("issue"),
        "correct_problem": problems.get("correct"),
        "correction_form": CorrectionReasonForm(auto_id="correction-%s"),
        "can_open_register": "issue" in problems and awaits_opening_by(user),
    }


def _offered_decisions(user, correction):
    """`decide`: ما يقبله الخادم من هذا المستخدم في التصحيح المعلّق الآن."""
    views = {"approve": correction_approve, "reject": correction_reject, "withdraw": correction_withdraw}
    refusals = {action: actions.correction_refusal(action, user, correction) for action, view in views.items() if permits(user, view)}
    return {
        "decide": {
            **{action: refusal is None for action, refusal in refusals.items()},
            "preview": actions.may_preview_correction(user, correction),
        },
        "decision_problem": next((refusal.message for refusal in refusals.values() if refusal and refusal.shown), None),
        "rejection_form": RejectionReasonForm(auto_id="rejection-%s"),
    }


@login_required
@require_permission("reports.view_all")
def report_details_edit(request, pk):
    """فترة تقرير نتائج التدقيق واجتماع مناقشته. من يعدّلهما تقرره `actions` بحالته، على الصف المقفل عند الحفظ."""
    is_stale = False
    try:
        if request.method == "POST":
            with transaction.atomic():
                report = actions.locked_with_engagement(pk)
                actions.require("edit_details", request.user, report)
                form = ReportDetailsForm(request.POST, report=report)
                is_valid = form.is_valid()
                is_stale = is_valid and form.is_stale
                is_saved = is_valid and not is_stale
                if is_saved:
                    _save_details(request, report, form.changed_values)
                elif is_stale:
                    form.show_as_current()
            if is_saved:
                messages.success(request, _("تم حفظ بيانات التقرير."))
                return saved(request, redirect("reports:report_detail", pk=report.pk))
        else:
            report = get_object_or_404(PeriodicReport.objects.select_related("engagement"), pk=pk)
            actions.require("edit_details", request.user, report)
            form = ReportDetailsForm(report=report)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect("reports:report_detail", pk=pk)
    return render_editor(request, "reports/report_details_form.html", {"form": form, "report": report, "is_stale": is_stale})


def _save_details(request, report, changed):
    """تغيير الفترة يمسح المراجعة لأنها من المحتوى المراجَع، والاجتماع خارجه. والحدث يذكر ما تغيّر بلا أسماء الحضور."""
    if not changed:
        return
    for field, value in changed.items():
        setattr(report, field, value)
    review_cleared = report.reviewed_by_id is not None and not set(PERIOD_FIELDS).isdisjoint(changed)
    if review_cleared:
        report.reviewed_by = None
    report.save()
    record(
        "report_details_updated",
        actor=request.user,
        ip=client_ip(request),
        object_type="reports.PeriodicReport",
        object_id=report.pk,
        changed_fields=list(changed),
        review_cleared=review_cleared,
    )


def _warn_of_markers(request, report):
    if warning := pdf_service.report_print_warning(report):
        messages.warning(request, warning)


@login_required
@require_POST
@require_permission("report.create")
def report_submit_review(request, pk):
    """المُعِدّ (حامل report.create) يقدّم المسودة للمراجعة؛ لا يُضبط المراجع هنا (ن-11)."""
    try:
        with transaction.atomic():
            report = actions.locked_with_engagement(pk)
            actions.require("submit", request.user, report)
            report.state, report.submitted_by = ReportState.UNDER_REVIEW, request.user
            report.save()
            event = record(
                "report_submitted_review",
                actor=request.user,
                ip=client_ip(request),
                object_type="reports.PeriodicReport",
                object_id=report.pk,
                preparers=sorted(map(str, report.preparer_ids())),
            )
            notification_service.notify_report_submitted(report, actor=request.user, audit_event=event)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect("reports:report_detail", pk=pk)
    messages.success(request, _("أُرسل التقرير لمراجعة الشعبة."))
    _warn_of_markers(request, report)
    return redirect("reports:report_detail", pk=report.pk)


@login_required
@require_POST
@require_permission("report.review")
def report_review(request, pk):
    """خطوة مراجعة الشعبة الصريحة (ن-11): يُسجَّل المراجع عند إتمام المراجعة، وهو غير المُعِدّ وغير المُرسِل (PRD 9.3)."""
    try:
        with transaction.atomic():
            report = actions.locked_report(pk)
            actions.require("review", request.user, report)
            report.reviewed_by = request.user
            report.save()
            record(
                "report_reviewed",
                actor=request.user,
                ip=client_ip(request),
                object_type="reports.PeriodicReport",
                object_id=report.pk,
            )
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect("reports:report_detail", pk=pk)
    messages.success(request, _("سُجّلت مراجعة الشعبة للتقرير."))
    return redirect("reports:report_detail", pk=report.pk)


@login_required
@require_POST
@require_permission("report.review")
def report_return_draft(request, pk):
    with transaction.atomic():
        report = actions.locked_report(pk)
        actions.require("return_draft", request.user, report)
        previous_reviewer_id = report.reviewed_by_id
        report.state = ReportState.DRAFT
        # دورة مراجعة جديدة بعد الإعادة (ن-11): المراجعة السابقة لا تغطي المحتوى المعدَّل.
        report.reviewed_by = None
        report.save()
        event = record(
            "report_returned_draft",
            actor=request.user,
            ip=client_ip(request),
            object_type="reports.PeriodicReport",
            object_id=report.pk,
            review_cleared=previous_reviewer_id is not None,
        )
        notification_service.notify_report_returned(report, actor=request.user, audit_event=event)
    messages.success(request, _("أُعيد التقرير إلى المسودة."))
    return redirect("reports:report_detail", pk=report.pk)


@login_required
@require_POST
@require_permission("report.approve")
def report_approve(request, pk):
    try:
        with transaction.atomic():
            report = actions.locked_with_engagement(pk)
            actions.require("approve", request.user, report)
            # رمز المُصدِر من صفة المعتمد الآن: لا يغيّره تغيّر صفته أو تعطيل حسابه قبل الإصدار (D5).
            report.approved_issuer = report_issuer_for(request.user)
            report.state = ReportState.APPROVED
            report.approved_by, report.approved_at = request.user, timezone.now()
            if report.report_type == ReportType.ENGAGEMENT_RESULTS:
                report.template_family = FORM_TEMPLATE  # قبل اللقطة: منه يُعرف مخططها
            # تجميد المحتوى المعتمد (م-36): ما يُصدر لاحقاً هو هذه اللقطة وبصمتها لا البيانات الحية.
            report.approved_content = pdf_service.build_snapshot(report)
            report.approved_content_sha256 = pdf_service.snapshot_sha256(report.approved_content)
            # فصل المهام (ع-02): save() يرفض المعتمد إن كان مُعِدّ التقرير أو مراجعه.
            report.save()
            event = record(
                "report_approved",
                actor=request.user,
                ip=client_ip(request),
                object_type="reports.PeriodicReport",
                object_id=report.pk,
                content_sha256=report.approved_content_sha256,
                issuer=report.approved_issuer,
            )
            notification_service.notify_report_approved(report, actor=request.user, audit_event=event)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect("reports:report_detail", pk=pk)
    messages.success(request, _("اعتُمد التقرير."), extra_tags="celebrate")
    _warn_of_markers(request, report)
    return redirect("reports:report_detail", pk=report.pk)


def _refuse_frozen_content(request, pk, exc, message, **detail):
    """رفض مغلق: لا نسخة ولا رقم ولا تغيير حالة، ويبقى أثر للمحاولة في السجل."""
    with transaction.atomic():
        record(
            "report_issue_blocked",
            actor=request.user,
            ip=client_ip(request),
            object_type="reports.PeriodicReport",
            object_id=pk,
            reason=exc.reason,
            **detail,
        )
    messages.error(request, message)
    return redirect("reports:report_detail", pk=pk)


def _issue_with_version(request, pk):
    """الرقم والحالة والملف والأحداث معاً أو لا شيء، فلا يُستهلك رقم لإصدار لم يتم (س4.4، D5)."""
    ip = client_ip(request)
    with pdf_service.discard_on_failure(), transaction.atomic():
        report = actions.locked_with_engagement(pk)
        if not actions.is_open("issue", report):
            raise PermissionDenied()
        snapshot, frozen_at = pdf_service.approved_snapshot(report), "approval"
        if snapshot is None:
            # تقرير اعتُمد قبل تجميد المحتوى: يُصدر من لقطة لحظة الإصدار ويُوسَم ذلك في الأثر.
            snapshot, frozen_at = pdf_service.build_snapshot(report), "issue"
        actions.require("issue", request.user, report)  # بعد فحص اللقطة: اختلالها يُسجَّل ولو وُجد مانع آخر
        with issue_report_entry(report, actor=request.user, ip=ip) as (entry, issued_at):
            report.state = ReportState.ISSUED
            report.issued_at = issued_at
            report.official_reference, report.official_dated_on = entry.reference, entry.dated_on
            report.approved_issuer = entry.issuer
            report.save()
            version = pdf_service.generate_report_version(
                report, request.user, watermarked=False, snapshot=snapshot
            )
        event = record(
            "report_issued",
            actor=request.user,
            ip=ip,
            object_type="reports.PeriodicReport",
            object_id=report.pk,
            official_reference=report.official_reference,
            version_no=version.version_no,
            sha256=version.sha256,
            content_sha256=version.content_sha256,
            content_frozen_at=frozen_at,
        )
        notification_service.notify_report_issued(report, actor=request.user, audit_event=event)
    return report


@login_required
@require_POST
@require_permission("report.issue")
def report_issue(request, pk):
    try:
        report = _issue_with_version(request, pk)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect("reports:report_detail", pk=pk)
    except pdf_service.FrozenContentError as exc:
        return _refuse_frozen_content(
            request, pk, exc, _("المحتوى المحفوظ عند اعتماد التقرير مفقود أو غير سليم؛ أُوقف الإصدار.")
        )
    if report.report_type == ReportType.ENGAGEMENT_RESULTS and report.engagement_id:  # وتقرير قديم قد يكون بلا مهمة
        _draft_end_letter(request, report)
    else:
        messages.success(request, _("صدر التقرير."))
    return redirect("reports:report_detail", pk=report.pk)


def _draft_end_letter(request, report):
    """كتاب انتهاء المهمة بعد تثبيت الإصدار وبمعاملة مستقلة: فشله، أياً كان، يُسجَّل ويُحذَّر منه والتقرير صادر (المواصفة §6.2)."""
    engagement, success = report.engagement, _("صدر التقرير.")
    try:
        letter = create_end_draft(report.pk, actor=request.user, ip=client_ip(request))
    except Exception as error:
        log_letter_failure(logger, "end letter draft", engagement, error)
        if may_request_letters(request.user, engagement):
            warning = _("صدر التقرير، لكن تعذر إنشاء مسودة كتاب الانتهاء. أنشئها من تبويب «المراسلات» في صفحة المهمة.")
        else:
            warning = _("صدر التقرير، لكن تعذر إنشاء مسودة كتاب الانتهاء. أبلغ مسؤول الشعبة أو مدير القسم لينشئها.")
        messages.warning(request, warning)
    else:
        if letter and request.user.has_permission("correspondence.view"):
            success = _with_link(success, reverse("correspondence:entry_detail", args=[letter.pk]), _("افتح مسودة كتاب الانتهاء"))
        messages.success(request, success)
    if first_results_report(engagement) != report:
        notice = _("هذا التقرير سبقه تقرير نتائج آخر لهذه المهمة، وكتاب الانتهاء عن الأول وحده. لإبلاغ الجهة بهذا التقرير أنشئ كتاباً عاماً.")
        if request.user.has_permission("correspondence.prepare"):
            notice = _with_link(notice, reverse("correspondence:letter_create"), _("إنشاء كتاب عام"))
        messages.warning(request, notice)


def _with_link(text, url, label):
    return format_html('<span>{} <a class="linklike" href="{}">{}</a></span>', text, url, label)


@login_required
@require_POST
@require_permission("report.issue")
def report_correct(request, pk):
    """يقدّم التصحيح للاعتماد ولا يصدره؛ يتكرر ما دام التقرير صادراً (م-36)."""
    form = CorrectionReasonForm(request.POST)
    if not form.is_valid():
        messages.error(request, form.errors["reason"][0])
        return redirect("reports:report_detail", pk=pk)
    try:
        corrections.submit(pk, form.cleaned_data["reason"], actor=request.user, ip=client_ip(request))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    except pdf_service.FrozenContentError as exc:
        return _refuse_frozen_content(request, pk, exc, _correction_stopped())
    else:
        messages.success(request, _("قُدّم التصحيح للاعتماد، ويبقى التقرير الصادر نافذاً حتى يُعتمد."))
    return redirect("reports:report_detail", pk=pk)


def _correction_stopped():
    return _("المحتوى المحفوظ عند اعتماد التقرير أو عند تقديم تصحيحه مفقود أو غير سليم؛ أُوقف التصحيح.")


@login_required
@require_POST
@require_permission("report.approve")
def correction_approve(request, pk):
    correction = get_object_or_404(ReportCorrection.objects.only("report_id"), pk=pk)
    try:
        corrections.approve(pk, actor=request.user, ip=client_ip(request))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    except pdf_service.FrozenContentError as exc:
        return _refuse_frozen_content(request, correction.report_id, exc, _correction_stopped(), correction_id=str(pk))
    else:
        messages.success(request, _("اعتُمد التصحيح وصدر بنسخة جديدة مرقّمة مع بقاء الأصل."))
    return redirect("reports:report_detail", pk=correction.report_id)


@login_required
@require_POST
@require_permission("report.approve")
def correction_reject(request, pk):
    correction = get_object_or_404(ReportCorrection.objects.only("report_id"), pk=pk)
    form = RejectionReasonForm(request.POST)
    if not form.is_valid():
        messages.error(request, form.errors["reason"][0])
        return redirect("reports:report_detail", pk=correction.report_id)
    try:
        corrections.reject(pk, form.cleaned_data["reason"], actor=request.user, ip=client_ip(request))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, _("رُفض التصحيح، ويبقى التقرير الصادر كما هو."))
    return redirect("reports:report_detail", pk=correction.report_id)


@login_required
@require_POST
@require_permission("report.issue")
def correction_withdraw(request, pk):
    correction = get_object_or_404(ReportCorrection.objects.only("report_id"), pk=pk)
    try:
        corrections.withdraw(pk, actor=request.user, ip=client_ip(request))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, _("سُحب التصحيح، ويبقى التقرير الصادر كما هو."))
    return redirect("reports:report_detail", pk=correction.report_id)


@login_required
@require_permission("reports.view_all")
def correction_preview(request, pk):
    """ما سيصدر إن اعتُمد التصحيح، من محتواه المحفوظ وبعلامة «مسودة». يُسجَّل العرض ببصمة المحتوى قبل إرسال الملف."""
    if not (request.user.has_permission("report.issue") or request.user.has_permission("report.approve")):
        raise PermissionDenied
    correction = get_object_or_404(ReportCorrection.objects.select_related("report"), pk=pk, status=CorrectionStatus.PENDING)
    report = correction.report
    try:
        content = pdf_service.submitted_correction_content(correction)
    except pdf_service.FrozenContentError:
        messages.error(request, _("المحتوى المحفوظ للتصحيح مفقود أو غير سليم؛ لا يمكن عرضه."))
        return redirect("reports:report_detail", pk=report.pk)
    version_no = correction.base_version_no + 1
    pdf = pdf_service.render_report_pdf_bytes(report, version_no=version_no, snapshot=content, force_watermark=True)
    with transaction.atomic():
        record(
            "report_pdf_viewed",
            actor=request.user,
            ip=client_ip(request),
            object_type="reports.PeriodicReport",
            object_id=report.pk,
            report_number=report.report_number,
            period_year=report.period_year,
            official_reference=report.official_reference,
            state=report.state,
            source="correction_preview",
            correction_id=str(correction.pk),
            content_sha256=correction.content_sha256,
        )
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="report_{report.period_year}_{report.report_number}_correction_preview.pdf"'
    response["Cache-Control"] = "no-store, private"
    return response


class VersionIntegrityError(Exception):
    """ملف نسخة التقرير المخزَّن لا يطابق بصمته المسجَّلة عند الإصدار (م-37، م-38)."""


def _read_verified_version(version):
    """يقرأ ملف النسخة ويتحقق من SHA-256 المسجَّلة قبل أي عرض أو توزيع؛ OSError إن كان الملف مفقوداً."""
    version.file.open("rb")
    try:
        content = version.file.read()
    finally:
        version.file.close()
    if not version.sha256 or hashlib.sha256(content).hexdigest() != version.sha256:
        raise VersionIntegrityError()
    return content


def _record_version_integrity_failure(request, report, version, exc, action):
    reason = "sha256_mismatch" if isinstance(exc, VersionIntegrityError) else "file_missing"
    with transaction.atomic():
        record(
            "report_version_integrity_failed",
            actor=request.user,
            ip=client_ip(request),
            object_type="reports.PeriodicReport",
            object_id=report.pk,
            version_no=version.version_no,
            reason=reason,
            action=action,
        )


@login_required
@require_permission("reports.view_all")
def report_pdf(request, pk):
    """معاينة PDF (م-37): الصادر يُقدَّم من نسخته المخزّنة الموثَّقة ببصمتها، وغيره معاينة بعلامة مائية دائماً.

    المعاينة قبل الإصدار تُعرض من اللقطة المعتمدة إن وُجدت، وكل عرض يُسجَّل في سجل التدقيق.
    """
    report = get_object_or_404(PeriodicReport, pk=pk)
    if report.is_issued:
        version = report.versions.order_by("-version_no").first()
        if version is None:
            raise Http404()
        try:
            content = _read_verified_version(version)
        except (OSError, VersionIntegrityError) as exc:
            _record_version_integrity_failure(request, report, version, exc, action="preview")
            messages.error(request, _("ملف نسخة التقرير المخزَّن تالف أو لا يطابق بصمته المسجَّلة؛ لا يمكن عرضه أو توزيعه."))
            return redirect("reports:report_detail", pk=report.pk)
        source, version_no = "stored_version", version.version_no
        filename = report.version_filename(version_no)
    else:
        if not actions.may_preview(report):
            messages.error(request, actions.no_template_message())
            return redirect("reports:report_detail", pk=report.pk)
        try:
            snapshot = pdf_service.preview_snapshot(report)
        except pdf_service.FrozenContentError:
            messages.error(request, _("المحتوى المحفوظ عند اعتماد التقرير مفقود أو غير سليم؛ لا يمكن عرضه."))
            return redirect("reports:report_detail", pk=report.pk)
        content = pdf_service.render_report_pdf_bytes(report, watermarked=True, snapshot=snapshot)
        source, version_no = "preview", None
        filename = f"report_{report.period_year}_{report.report_number}_preview.pdf"
    with transaction.atomic():
        record(
            "report_pdf_viewed",
            actor=request.user,
            ip=client_ip(request),
            object_type="reports.PeriodicReport",
            object_id=report.pk,
            report_number=report.report_number,
            period_year=report.period_year,
            official_reference=report.official_reference,
            state=report.state,
            source=source,
            version_no=version_no,
        )
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response


@login_required
@require_POST
@require_permission("report.distribute")
def report_distribute(request, pk):
    recipient_entity = request.POST.get("recipient_entity")
    channel = (request.POST.get("channel") or "").strip()
    distributed_on_raw = request.POST.get("distributed_on") or timezone.localdate().isoformat()
    distributed_on = parse_ui_date(distributed_on_raw)
    with transaction.atomic():
        # آخر نسخة والتقرير مقفل: اعتماد تصحيح جارٍ يُنتظر، فلا تُوزَّع نسخة استُبدلت لتوّها
        report = actions.locked_report(pk)
        version = actions.distributable_version(report)
        if version is None:
            raise PermissionDenied()
        if distributed_on is None:
            messages.error(request, _("تاريخ التوزيع غير صالح؛ استخدم صيغة yyyy/mm/dd."))
            return redirect("reports:report_detail", pk=report.pk)
        if recipient_entity not in RecipientEntity.values or not channel:
            messages.error(request, _("الجهة المستلمة وقناة التوزيع مطلوبتان."))
            return redirect("reports:report_detail", pk=report.pk)
        try:
            # لا يُوزَّع ملف تغيّر بعد إصداره (م-38).
            _read_verified_version(version)
        except (OSError, VersionIntegrityError) as exc:
            _record_version_integrity_failure(request, report, version, exc, action="distribute")
            messages.error(request, _("ملف نسخة التقرير المخزَّن تالف أو لا يطابق بصمته المسجَّلة؛ لا يمكن عرضه أو توزيعه."))
            return redirect("reports:report_detail", pk=report.pk)
        distribution, _password = distribution_service.create_distribution(
            version=version,
            recipient_entity=recipient_entity,
            distributed_on=distributed_on,
            channel=channel,
            created_by=request.user,
        )
        event = record(
            "report_distributed",
            actor=request.user,
            ip=client_ip(request),
            object_type="reports.ReportDistribution",
            object_id=distribution.pk,
            report_id=str(report.pk),
            recipient_entity=recipient_entity,
        )
        notification_service.notify_report_distributed(report, actor=request.user, audit_event=event)
    messages.success(request, _("سُجِّل التوزيع — بدون إرسال بريدي."))
    return redirect("reports:distribution_password", pk=distribution.pk)


@login_required
@require_permission("report.distribute")
def distribution_password(request, pk):
    distribution = get_object_or_404(ReportDistribution.objects.select_related("version__report"), pk=pk)
    # كلمة المرور تُعرض لحامل report.distribute كلما طلبها، فيُسجَّل كل عرض (م-38) دون الكلمة نفسها.
    with transaction.atomic():
        record(
            "distribution_password_viewed",
            actor=request.user,
            ip=client_ip(request),
            object_type="reports.ReportDistribution",
            object_id=distribution.pk,
            report_id=str(distribution.version.report_id),
            version_no=distribution.version.version_no,
        )
    return render_editor(
        request,
        "reports/distribution_password.html",
        {"distribution": distribution, "password": distribution_service.distribution_password(distribution)},
    )


@login_required
@require_permission("report.distribute")
def distribution_download(request, pk):
    distribution = get_object_or_404(ReportDistribution.objects.select_related("version__report"), pk=pk)
    report = distribution.version.report
    try:
        # التحقق من البصمة قبل الحماية والتسليم (م-38).
        source = _read_verified_version(distribution.version)
        protected = distribution_service.protect_pdf(source, distribution_service.distribution_password(distribution))
    except (OSError, ValueError, VersionIntegrityError, distribution_service.InvalidSourcePdfError) as exc:
        # ملف النسخة مفقود أو تالف: رفض مغلق برسالة مفهومة وحدث تدقيق (لا 500، ولا ملف يخرج، ولا كلمة مرور في الأثر).
        if isinstance(exc, distribution_service.InvalidSourcePdfError):
            reason = "invalid_pdf"
        elif isinstance(exc, VersionIntegrityError):
            reason = "sha256_mismatch"
        else:
            reason = "file_missing"
        with transaction.atomic():
            record(
                "distribution_download_failed",
                actor=request.user,
                ip=client_ip(request),
                object_type="reports.ReportDistribution",
                object_id=distribution.pk,
                report_id=str(report.pk),
                version_no=distribution.version.version_no,
                reason=reason,
            )
        messages.error(request, _("تعذّر تنزيل نسخة التوزيع: ملف النسخة المخزَّن تالف أو مفقود. أصدر نسخة جديدة من التقرير ثم وزّعها."))
        return redirect("reports:report_detail", pk=report.pk)
    # نجاح التنزيل حدث تدقيق (الفاشل يسجّل distribution_download_failed): قبل الإرجاع، وبلا كلمة المرور في الأثر
    with transaction.atomic():
        record(
            "distribution_downloaded",
            actor=request.user,
            ip=client_ip(request),
            object_type="reports.ReportDistribution",
            object_id=distribution.pk,
            report_id=str(report.pk),
            version_no=distribution.version.version_no,
            recipient_entity=distribution.recipient_entity,
            sha256=distribution.version.sha256,
        )
    response = HttpResponse(protected, content_type="application/pdf")
    name = report.version_filename(distribution.version.version_no) if report.official_reference else f"{distribution.pk}.pdf"
    response["Content-Disposition"] = f'attachment; filename="distribution_{name}"'
    return response


@login_required
@require_permission("reports.view_all")
def role_exchange(request):
    year = request.GET.get("year")
    try:
        year = int(year)
    except (TypeError, ValueError):
        year = timezone.localdate().year
    engagements = (
        Engagement.objects.filter(engagement_year__lt=year, is_deleted=False)
        .select_related("linked_entity", "lead_supervisor")
        .prefetch_related("members__user")
        .order_by("-engagement_year", "sequence")
    )
    rows = [
        {
            "year": engagement.engagement_year,
            "entity": engagement.linked_entity,
            "lead_supervisor": engagement.lead_supervisor,
            "members": [member.user for member in engagement.members.all()],
        }
        for engagement in engagements
    ]
    return render(
        request,
        "reports/role_exchange.html",
        {"rows": rows, "selected_year": year},
    )


TEXT_SORTS = {
    "key": "text_key",
    "effective": "effective_from",
}


@login_required
@require_permission("report.texts_manage")
def text_list(request):
    texts = ReportTextVersion.objects.select_related("created_by")
    texts = apply_sort(request, texts, TEXT_SORTS, ("-effective_from", "-id"))
    page, querystring = paginate(request, texts)
    return render(request, "reports/text_list.html", {"page_obj": page, "text_key_choices": TextKey.choices, "querystring": querystring})


@login_required
@require_POST
@require_permission("report.texts_manage")
def text_create(request):
    text_key = request.POST.get("text_key")
    body = request.POST.get("body", "").strip()
    effective_from = request.POST.get("effective_from")
    errors = {}
    if text_key not in TextKey.values:
        errors["text_key"] = _("مفتاح النص غير معروف.")
    if not body:
        errors["body"] = _("النص مطلوب.")
    effective_date = parse_ui_date(effective_from)
    if effective_date is None:
        errors["effective_from"] = _("تاريخ النفاذ غير صالح.")
    if errors:
        for error in errors.values():
            messages.error(request, error)
        return redirect("reports:text_list")
    with transaction.atomic():
        ReportTextVersion.objects.create(
            text_key=text_key,
            body=body,
            effective_from=effective_date,
            created_by=request.user,
        )
        record(
            "report_texts_updated",
            actor=request.user,
            ip=client_ip(request),
            object_type="reports.ReportTextVersion",
            object_id=text_key,
            effective_from=effective_from,
        )
    messages.success(request, _("أُضيف إصدار جديد من النص الثابت."))
    return redirect("reports:text_list")


@login_required
@require_permission("report.import_run")
def import_dashboard(request):
    batches = ReportImportBatch.objects.select_related("created_by")[:25]
    return render(request, "reports/import_dashboard.html", {"batches": batches})


@login_required
@require_POST
@require_permission("report.import_run")
def import_upload(request):
    uploaded = request.FILES.get("source_file")
    suffix = uploaded.name.rsplit(".", 1)[-1].lower() if uploaded and "." in uploaded.name else ""
    if uploaded is None:
        messages.error(request, _("الملف مطلوب."))
        return redirect("reports:import_dashboard")
    if suffix not in ("xlsx", "csv"):
        messages.error(request, _("الصيغة المدعومة XLSX أو CSV فقط."))
        return redirect("reports:import_dashboard")
    try:
        batch, parsed = importer_service.preview_batch(uploaded, request.user, actor_ip=client_ip(request))
    except ValidationError as exc:
        for message in exc.messages:
            messages.error(request, message)
        return redirect("reports:import_dashboard")
    if parsed and batch.rows_failed:
        messages.warning(request, _("المعاينة وجدت صفوفًا فاشلة — صلّح الملف ثم أعِد المعاينة قبل الالتزام."))
    else:
        messages.success(request, _("تمت المعاينة — راجع الصفوف ثم أكّد الالتزام."))
    return redirect("reports:import_batch", batch.pk)


@login_required
@require_permission("report.import_run")
def import_batch(request, pk):
    batch = get_object_or_404(ReportImportBatch, pk=pk)
    rows = importer_service.rows_from_batch(batch)
    page, querystring = paginate(request, rows)
    status_labels = {value: str(label) for value, label in Status.choices}
    return render(request, "reports/import_batch.html", {"batch": batch, "page_obj": page, "querystring": querystring, "status_labels": status_labels})


@login_required
@require_POST
@require_permission("report.import_run")
def import_commit(request, pk):
    batch = get_object_or_404(ReportImportBatch, pk=pk)
    try:
        created, updated = importer_service.commit_batch(batch, request.user, actor_ip=client_ip(request))
    except ValidationError as exc:
        for message in exc.messages:
            messages.error(request, message)
        return redirect("reports:import_batch", batch.pk)
    messages.success(request, _("تم الالتزام: %(created)s ملاحظة جديدة و%(updated)s محدَّثة.") % {"created": created, "updated": updated})
    return redirect("reports:import_batch", batch.pk)


@login_required
@require_POST
@require_permission("report.import_run")
def import_reject(request, pk):
    batch = get_object_or_404(ReportImportBatch, pk=pk)
    try:
        importer_service.reject_batch(batch, request.user, actor_ip=client_ip(request))
    except ValidationError as exc:
        for message in exc.messages:
            messages.error(request, message)
        return redirect("reports:import_batch", batch.pk)
    messages.success(request, _("رُفضت الدفعة ولم تُكتب أي بيانات."))
    return redirect("reports:import_dashboard")


def _report_unexpected_opinion_error(request):
    """خطأ غير متوقع: تفصيله في سجل الخادم وحده، ولا يصل نصه إلى المستخدم."""
    logger.exception("annual opinion request failed")
    messages.error(request, _("تعذّر حفظ الرأي المهني أو اعتماده؛ أعد المحاولة، وإن تكرر فأبلغ مدير النظام."))


@login_required
@require_permission("report.create")
def annual_opinion_write(request, pk):
    report = get_object_or_404(PeriodicReport, pk=pk)
    if report.report_type != ReportType.ANNUAL_INTERNAL_AUDIT:
        raise Http404()
    opinion = AnnualAuditOpinion.objects.filter(report=report).first()
    if request.method == "POST":
        body = request.POST.get("body", "")
        try:
            save_annual_opinion(report, request.user, body, actor_ip=client_ip(request))
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        except (ValueError, DataError):
            _report_unexpected_opinion_error(request)
        else:
            messages.success(request, _("حُفظ مسودة الرأي المهني."))
            return redirect("reports:report_detail", pk=report.pk)
    return render(
        request,
        "reports/annual_opinion_form.html",
        {"report": report, "opinion": opinion},
    )


@login_required
@require_POST
@require_permission("report.approve")
def annual_opinion_approve(request, pk):
    report = get_object_or_404(PeriodicReport, pk=pk)
    try:
        approve_annual_opinion(report, request.user, actor_ip=client_ip(request))
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    except (ValueError, DataError):
        _report_unexpected_opinion_error(request)
    else:
        messages.success(request, _("اعتمُد الرأي المهني المستقل."), extra_tags="celebrate")
    return redirect("reports:report_detail", pk=report.pk)


@login_required
@require_permission("report.distribute")
def management_pack(request):
    from apps.reports import management_pack as pack_service

    year = request.GET.get("year")
    try:
        year = int(year)
    except (TypeError, ValueError):
        year = timezone.localdate().year
    pack_reports = PeriodicReport.objects.filter(
        report_type=ReportType.MANAGEMENT_PACK, period_year=year
    )
    versions = (
        ReportVersion.objects.filter(report__in=pack_reports)
        .select_related("report", "created_by")
        .order_by("-created_at")
    )
    distributions = ReportDistribution.objects.filter(version__in=versions).select_related("version")
    return render(
        request,
        "reports/management_pack.html",
        {
            "context": pack_service.build_pack_context(year=year),
            "selected_year": year,
            "year_options": range(timezone.localdate().year - 2, timezone.localdate().year + 2),
            "versions": versions,
            "distributions": distributions,
        },
    )


@login_required
@require_POST
@require_permission("report.distribute")
def management_pack_generate(request):
    from apps.reports import management_pack as pack_service
    from apps.reports.pdf import PdfUnavailableError

    year = request.POST.get("year")
    try:
        year = int(year)
    except (TypeError, ValueError):
        year = timezone.localdate().year
    channel = (request.POST.get("channel") or "").strip()
    distributed_on_raw = request.POST.get("distributed_on") or timezone.localdate().isoformat()
    distributed_on = parse_ui_date(distributed_on_raw)
    if distributed_on is None:
        messages.error(request, _("تاريخ التوزيع غير صالح؛ استخدم صيغة yyyy/mm/dd."))
        return redirect("reports:management_pack")
    if not channel:
        messages.error(request, _("قناة التوزيع مطلوبة."))
        return redirect("reports:management_pack")
    try:
        # التقرير الحاوي والنسخة والتوزيع وأحداث السجل في معاملة واحدة (ع-01): لا يبقى تقرير بلا أثر عند الفشل.
        with transaction.atomic():
            report = pack_service.get_or_create_pack_report(year, request.user)
            version, distribution, _password = pack_service.generate_and_distribute(
                report, request.user, distributed_on, channel, actor_ip=client_ip(request)
            )
    except PdfUnavailableError:
        messages.error(request, _("محرك PDF (WeasyPrint) غير متاح على هذا الخادم."))
        return redirect("reports:management_pack")
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect("reports:management_pack")
    messages.success(request, _("وُلِّدت حزمة التقرير الإداري وسُجِّل توزيعها — بدون إرسال بريدي."))
    return redirect("reports:distribution_password", pk=distribution.pk)
