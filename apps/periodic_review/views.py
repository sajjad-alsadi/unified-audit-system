from io import BytesIO

import openpyxl
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import FileResponse, Http404
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.editor import is_editor, render_editor, saved
from apps.core.htmx import is_partial_request
from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.core.pagination import paginate
from apps.core.parsing import clean_date_range
from apps.core.sorting import apply_sort
from apps.periodic_review.advance_report import finance_tabs
from apps.periodic_review.forms import FinanceForm, PeriodicReviewForm
from apps.periodic_review.models import GENERAL, SECTIONS, PeriodicReview, Result, TransactionType
from apps.universe.models import AuditableEntity

PAGE_SIZE = 20
MAX_EXPORT_ROWS = 50000


def _filtered_reviews(request, types):
    reviews = PeriodicReview.objects.filter(transaction_type__in=types).select_related("entity", "auditor", "finding")
    if query := request.GET.get("q", "").strip():
        reviews = reviews.filter(Q(reference__icontains=query) | Q(title__icontains=query))
    if request.GET.get("type"):
        reviews = reviews.filter(transaction_type=request.GET["type"])
    if request.GET.get("entity"):
        reviews = reviews.filter(entity_id=request.GET["entity"])
    if request.GET.get("auditor"):
        reviews = reviews.filter(auditor_id=request.GET["auditor"])
    if request.GET.get("result"):
        reviews = reviews.filter(result=request.GET["result"])
    date_from, date_to, _error = clean_date_range(request)
    if date_from:
        reviews = reviews.filter(transaction_date__gte=date_from)
    if date_to:
        reviews = reviews.filter(transaction_date__lte=date_to)
    return reviews


def _date_filter_error(request):
    _from, _to, error = clean_date_range(request)
    return error


REVIEW_SORTS = {
    "date": "transaction_date",
    "type": "transaction_type",
    "result": "result",
    "updated": "updated_at",
}


@login_required
@require_permission("dashboard.view")
def review_list(request):
    return register(request, "list")


def register(request, section, form=None, heading=None):
    request.nav_url_name = section
    types = SECTIONS[section]
    reviews = _filtered_reviews(request, types)
    reviews = apply_sort(request, reviews, REVIEW_SORTS, ("-transaction_date", "-id"))
    page, querystring = paginate(request, reviews)
    context = {
        "page_obj": page, "section": section, "financial": section != "list",
        "form": form, "heading": heading, "tabs": finance_tabs(section) if section != "list" else [],
        "register_url": reverse("periodic_review:" + section),
        "export_url": reverse("periodic_review:" + ("export" if section == "list" else section + "_export")),
        "can_write": request.user.has_permission("periodic_review.write"),
        "transaction_type_choices": [(t.value, t.label) for t in types],
        "result_choices": Result.choices,
        "entity_choices": AuditableEntity.objects.filter(is_deleted=False),
        "auditor_choices": PeriodicReview.objects.filter(transaction_type__in=types).order_by().values(
            "auditor_id", "auditor__full_name").distinct(),
        "filter_error": _date_filter_error(request),
        "querystring": querystring,
    }
    if not form and is_partial_request(request):
        return render(request, "periodic_review/_review_results.html", context)
    return render(request, "periodic_review/review_list.html", context)


@require_permission("advance.view")
@require_http_methods(["GET", "POST"])
def financial(request, section):
    kind = request.GET.get("add")
    if not kind and request.method == "GET":
        return register(request, section)
    if section == "legacy" or kind not in SECTIONS[section]:
        raise Http404
    if not request.user.has_permission("periodic_review.write"):
        raise PermissionDenied
    return finance_editor(request, section, TransactionType(kind))


def finance_editor(request, section, kind, review=None):
    before = _audited_values(review) if review else None
    form = FinanceForm(request.POST if request.method == "POST" else None, kind=kind,
                       instance=review, user=request.user, initial={} if review else {"auditor": request.user.pk})
    if form.is_valid():
        try:
            save_review(request, form, before)
        except IntegrityError:
            item = form.instance
            if not item.entry_year or not PeriodicReview.objects.filter(
                    entity=item.entity, transaction_type=kind, entry_year=item.entry_year,
                    reference=item.reference).exclude(pk=item.pk).exists():
                raise
            form.add_error("reference", _("القيد مسجّل سابقًا لهذه الجهة والسنة."))
        else:
            messages.success(request, _("تم حفظ القيد."))
            return saved(request, redirect("periodic_review:" + section))
    if is_editor(request):
        return render_editor(request, "periodic_review/_finance_dialog.html", {"form": form, "heading": kind.label})
    return register(request, section, form, kind.label)


@transaction.atomic
def save_review(request, form, before=None):
    item = form.save(commit=False)
    creating = item._state.adding
    if creating:
        item.created_by = request.user
    item.save()
    details = dict(actor=request.user, ip=client_ip(request), object_type="PeriodicReview", object_id=item.id)
    if not creating:
        after = _audited_values(item)
        details["changes"] = {key: [before[key], value] for key, value in after.items() if before[key] != value}
    record("periodic_review_created" if creating else "periodic_review_updated", **details,
           transaction_type=item.transaction_type, result=item.result,
           finding_id=str(item.finding_id) if item.finding_id else "")
    details.pop("changes", None)
    previous = before["finding"] if before else ""
    if not creating and str(item.finding_id or "") != previous:
        record("periodic_review_finding_linked" if item.finding_id else "periodic_review_finding_unlinked",
               **details, finding_id=str(item.finding_id or previous))


@login_required
@require_permission("periodic_review.write")
def review_create(request):
    if request.method == "POST":
        form = PeriodicReviewForm(request.POST, user=request.user)
        if form.is_valid():
            save_review(request, form)
            messages.success(request, _("تم إنشاء قيد العمل الرقابي الدوري."))
            return saved(request, redirect("periodic_review:list"))
    else:
        form = PeriodicReviewForm(user=request.user)
    return render_editor(request, "periodic_review/review_form.html", {"form": form, "review": None})


@login_required
@require_permission("periodic_review.write")
def review_edit(request, pk):
    review = get_object_or_404(PeriodicReview, pk=pk)
    _require_can_edit(request.user, review)
    if review.transaction_type not in GENERAL:
        if not request.user.has_permission("advance.view"):
            raise PermissionDenied
        section = next(key for key, types in SECTIONS.items() if review.transaction_type in types)
        return finance_editor(request, section, TransactionType(review.transaction_type), review)
    before = _audited_values(review)
    if request.method == "POST":
        form = PeriodicReviewForm(request.POST, instance=review, user=request.user)
        if form.is_valid():
            save_review(request, form, before)
            messages.success(request, _("تم حفظ تعديلات القيد."))
            return saved(request, redirect("periodic_review:list"))
    else:
        form = PeriodicReviewForm(instance=review, user=request.user)
    return render_editor(request, "periodic_review/review_form.html", {"form": form, "review": review})


@login_required
@require_permission("dashboard.view")
def review_export(request, section="list"):
    if section != "list" and not request.user.has_permission("advance.view"):
        raise PermissionDenied
    reviews = apply_sort(request, _filtered_reviews(request, SECTIONS[section]), REVIEW_SORTS,
                         ("-transaction_date", "-created_at"))[:MAX_EXPORT_ROWS]
    financial = section != "list"
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = str(_("السلف والمعاملات المالية") if financial else _("سجل الأعمال الرقابية الدورية"))[:31]
    sheet.sheet_view.rightToLeft = True
    sheet.append(
        [
            str(_("تاريخ العملية")),
            str(_("نوع المعاملة")),
            str(_("الشعبة")),
            str(_("المدقق")),
            str(_("النتيجة")),
            str(_("الملاحظة المرتبطة")),
            str(_("آخر تعديل")),
        ] + ([str(_("المرجع")), str(_("سنة القيد")), str(_("المبلغ بالدينار العراقي")), str(_("العنوان"))]
             if financial else [])
    )
    column_count = sheet.max_column
    for row_index, review in enumerate(reviews, 2):
        sheet.append(
            [
                review.transaction_date,
                str(review.get_transaction_type_display()),
                review.entity.name_ar,
                review.auditor.full_name,
                str(review.get_result_display()),
                review.finding.title_ar if review.finding else "—",
                timezone.localtime(review.updated_at).strftime("%Y-%m-%d %H:%M"),
            ] + ([review.reference, review.entry_year, review.amount_iqd, review.title] if financial else [])
        )
        for column in range(1, column_count + 1):
            cell = sheet.cell(row_index, column)
            if cell.data_type == "f":
                cell.data_type = "s"
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    prefix = section if financial else "periodic-reviews"
    filename = f"{prefix}-{timezone.localdate().isoformat()}.xlsx"
    with transaction.atomic():
        record("periodic_review_exported", actor=request.user, ip=client_ip(request),
               object_type="PeriodicReview", section=section, rows=len(reviews))
    return FileResponse(buffer, as_attachment=True, filename=filename)


_AUDITED_FIELDS = [*PeriodicReviewForm.Meta.fields, "entry_year", "amount_iqd"]


def _audited_values(review):
    """قيم حقول القيد كنصوص لتسجيل «قبل/بعد» في حدث التعديل (م-34)."""
    values = {}
    for field in _AUDITED_FIELDS:
        value = getattr(review, f"{field}_id" if field in ("entity", "auditor", "finding") else field)
        values[field] = "" if value is None else str(value)
    return values


def _require_can_edit(user, review):
    """لا يعدّل القيد إلا منشئه أو مدققه أو صاحب صلاحية الاعتماد الإشرافي (م-34، PRD 9.3)."""
    if user.pk in (review.created_by_id, review.auditor_id):
        return
    if user.has_permission(PeriodicReviewForm.SUPERVISORY_PERMISSION):
        return
    raise PermissionDenied
