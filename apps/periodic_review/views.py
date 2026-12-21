from io import BytesIO

import openpyxl
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.htmx import is_partial_request
from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.core.pagination import paginate
from apps.core.parsing import clean_date_range
from apps.core.sorting import apply_sort
from apps.periodic_review.forms import PeriodicReviewForm
from apps.periodic_review.models import PeriodicReview, Result, TransactionType
from apps.universe.models import AuditableEntity

PAGE_SIZE = 20
MAX_EXPORT_ROWS = 50000


def _filtered_reviews(request):
    reviews = PeriodicReview.objects.select_related("entity", "auditor", "finding")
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
    reviews = _filtered_reviews(request)
    reviews = apply_sort(request, reviews, REVIEW_SORTS, ("-transaction_date", "-id"))
    page, querystring = paginate(request, reviews)
    context = {
        "page_obj": page,
        "can_view_advances": request.user.has_permission("advance.view"),
        "can_write": request.user.has_permission("periodic_review.write"),
        "transaction_type_choices": TransactionType.choices,
        "result_choices": Result.choices,
        "entity_choices": AuditableEntity.objects.filter(is_deleted=False),
        "auditor_choices": PeriodicReview.objects.values("auditor_id", "auditor__full_name").distinct(),
        "filter_error": _date_filter_error(request),
        "querystring": querystring,
    }
    if is_partial_request(request):
        return render(request, "periodic_review/_review_results.html", context)
    return render(request, "periodic_review/review_list.html", context)


@login_required
@require_permission("periodic_review.write")
def review_create(request):
    if request.method == "POST":
        form = PeriodicReviewForm(request.POST, user=request.user)
        if form.is_valid():
            review = form.save(commit=False)
            review.created_by = request.user
            with transaction.atomic():
                review.save()
                record(
                    "periodic_review_created",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="PeriodicReview",
                    object_id=review.id,
                    transaction_type=review.transaction_type,
                    result=review.result,
                    finding_id=str(review.finding_id) if review.finding_id else "",
                )
            messages.success(request, _("تم إنشاء قيد العمل الرقابي الدوري."))
            return redirect("periodic_review:list")
    else:
        form = PeriodicReviewForm(user=request.user)
    return render(request, "periodic_review/review_form.html", {"form": form, "review": None})


@login_required
@require_permission("periodic_review.write")
def review_edit(request, pk):
    review = get_object_or_404(PeriodicReview, pk=pk)
    _require_can_edit(request.user, review)
    previous_finding_id = review.finding_id
    if request.method == "POST":
        before = _audited_values(review)
        form = PeriodicReviewForm(request.POST, instance=review, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                review = form.save()
                after = _audited_values(review)
                record(
                    "periodic_review_updated",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="PeriodicReview",
                    object_id=review.id,
                    transaction_type=review.transaction_type,
                    result=review.result,
                    finding_id=str(review.finding_id) if review.finding_id else "",
                    changes={
                        field: [before[field], after[field]] for field in after if before[field] != after[field]
                    },
                )
                if review.finding_id != previous_finding_id:
                    if review.finding_id:
                        record(
                            "periodic_review_finding_linked",
                            actor=request.user,
                            ip=client_ip(request),
                            object_type="PeriodicReview",
                            object_id=review.id,
                            finding_id=str(review.finding_id),
                        )
                    else:
                        record(
                            "periodic_review_finding_unlinked",
                            actor=request.user,
                            ip=client_ip(request),
                            object_type="PeriodicReview",
                            object_id=review.id,
                            finding_id=str(previous_finding_id),
                        )
            messages.success(request, _("تم حفظ تعديلات القيد."))
            return redirect("periodic_review:list")
    else:
        form = PeriodicReviewForm(instance=review, user=request.user)
    return render(request, "periodic_review/review_form.html", {"form": form, "review": review})


_AUDITED_FIELDS = PeriodicReviewForm.Meta.fields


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


@login_required
@require_permission("dashboard.view")
def review_export(request):
    reviews = _filtered_reviews(request)[:MAX_EXPORT_ROWS]
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = str(_("سجل الأعمال الرقابية الدورية"))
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
        ]
    )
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
            ]
        )
        for column in range(1, 8):
            cell = sheet.cell(row_index, column)
            if cell.data_type == "f":
                cell.data_type = "s"
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    filename = f"periodic-reviews-{timezone.localdate().isoformat()}.xlsx"
    with transaction.atomic():
        record("periodic_review_exported", actor=request.user, ip=client_ip(request),
               object_type="PeriodicReview", rows=len(reviews))
    return FileResponse(buffer, as_attachment=True, filename=filename)
