from collections import defaultdict
from decimal import Decimal
from tempfile import SpooledTemporaryFile

from django import forms
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Sum
from django.http import FileResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell

from apps.accounts.middleware import client_ip
from apps.accounts.models import User
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.core.pagination import paginate
from apps.core.templatetags.ui import display_name
from apps.core.widgets import UasDateInput
from apps.universe.models import AuditableEntity
from .models import Advance, AdvanceNote, NoteStatus

SHEET_LIMIT = 1048575
ALL = ("", _("الكل"))


class Filters(forms.Form):
    number = forms.CharField(label=_("رقم قيد الصرف"), required=False, max_length=64)
    entity = forms.ModelChoiceField(label=_("الجهة"), required=False,
                                    queryset=AuditableEntity.objects.filter(pk__in=Advance.objects.values("entity")))
    auditor = forms.ModelChoiceField(label=_("المدقق"), required=False,
                                     queryset=User.objects.filter(pk__in=Advance.objects.values("auditor")))
    reviewed = forms.ChoiceField(label=_("التدقيق"), required=False, choices=[
        ALL, ("yes", _("مدققة")), ("no", _("بانتظار التدقيق"))])
    closed = forms.ChoiceField(label=_("الإغلاق"), required=False, choices=[
        ALL, ("yes", _("مغلقة")), ("no", _("غير مغلقة"))])
    note = forms.ChoiceField(label=_("حالة الملاحظات"), required=False, choices=[
        ALL, ("none", _("بلا ملاحظات")), *NoteStatus.choices])
    paid_from = forms.DateField(label=_("الصرف من"), required=False, widget=UasDateInput())
    paid_to = forms.DateField(label=_("الصرف إلى"), required=False, widget=UasDateInput())
    review_from = forms.DateField(label=_("التدقيق من"), required=False, widget=UasDateInput())
    review_to = forms.DateField(label=_("التدقيق إلى"), required=False, widget=UasDateInput())

    def clean(self):
        data = super().clean()
        for prefix in ("paid", "review"):
            start, end = data.get(prefix + "_from"), data.get(prefix + "_to")
            if start and end and end < start:
                self.add_error(prefix + "_to", _("تاريخ النهاية يسبق البداية."))
        return data

    def rows(self):
        if not self.is_valid():
            return Advance.objects.none()
        data = self.cleaned_data
        qs = Advance.objects.select_related("entity", "auditor")
        for key, lookup in {
            "number": "number__icontains", "entity": "entity", "auditor": "auditor",
            "paid_from": "paid_on__gte", "paid_to": "paid_on__lte",
            "review_from": "reviewed_on__gte", "review_to": "reviewed_on__lte",
        }.items():
            if data[key]:
                qs = qs.filter(**{lookup: data[key]})
        if data["reviewed"]:
            qs = qs.filter(auditor__isnull=data["reviewed"] == "no")
        if data["closed"]:
            qs = qs.filter(approved_by__isnull=data["closed"] == "no")
        if data["note"]:
            notes = AdvanceNote.objects.filter(advance_id=OuterRef("pk"))
            if data["note"] == "none":
                qs = qs.filter(~Exists(notes))
            else:
                qs = qs.filter(Exists(notes.filter(status=data["note"])))
        return qs


@require_permission("advance.view")
def index(request):
    return register(request)


def finance_tabs(section):
    active = "advances" if section == "legacy" else section
    return [
        {"key": key, "label": label, "url": reverse("periodic_review:" + key), "active": key == active}
        for key, label in (("advances", _("السلف")), ("entries", _("القيود المحاسبية")),
                           ("transactions", _("المعاملات المالية")))
    ]


def register(request, editor=None):
    form = Filters(request.GET)
    rows = form.rows()
    page, qs = paginate(request, rows)
    totals = rows.order_by().values("currency").annotate(count=Count("pk"), total=Sum("amount")).order_by("currency")
    return render(request, "periodic_review/advances.html", {
        "page_obj": page, "querystring": qs, "can_write": request.user.has_permission("periodic_review.write"),
        "filters": form, "totals": totals, "form": editor, "section": "advances", "tabs": finance_tabs("advances"),
        "created": request.session.pop("created_advance", None) if editor is None else None,
    })


def append(sheet, values):
    cells = []
    for value in values:
        cell = WriteOnlyCell(sheet, value=value)
        if isinstance(value, str):
            cell.data_type = "s"
        cells.append(cell)
    sheet.append(cells)


def data_sheet(book):
    sheet = book.create_sheet(f"{_('السلف')} {len(book.worksheets) + 1}")
    sheet.sheet_view.rightToLeft = True
    append(sheet, [str(label) for label in (
        _("رقم قيد الصرف"), _("سنة القيد"), _("الجهة"), _("المستفيد"), _("الغرض"), _("المبلغ"),
        _("العملة"), _("تاريخ الصرف"), _("المدقق"), _("تاريخ التدقيق"), _("النتيجة"), _("قيد الإطفاء"),
        _("تاريخ الإطفاء"), _("الإغلاق"), _("المعرّف"),
    )])
    return sheet


def write_report(rows, output):
    book = Workbook(write_only=True)
    sheet = data_sheet(book)
    totals = defaultdict(lambda: [0, Decimal(0)])
    count = 0
    for a in rows:
        if count and count % SHEET_LIMIT == 0:
            sheet = data_sheet(book)
        append(sheet, [
            a.number, a.year, display_name(a.entity), a.beneficiary, a.purpose, a.amount, a.currency,
            a.paid_on.strftime("%Y/%m/%d"), a.auditor.full_name if a.auditor_id else "",
            a.reviewed_on.strftime("%Y/%m/%d") if a.reviewed_on else "", str(a.get_result_display()),
            a.settlement_number, a.settled_on.strftime("%Y/%m/%d") if a.settled_on else "",
            str(_("مغلقة") if a.approved_by_id else _("غير مغلقة")), str(a.pk),
        ])
        count += 1
        totals[a.currency][0] += 1
        totals[a.currency][1] += a.amount
    summary = book.create_sheet(str(_("المجاميع")))
    summary.sheet_view.rightToLeft = True
    append(summary, [str(_("العملة")), str(_("العدد")), str(_("المبلغ"))])
    for currency in sorted(totals):
        append(summary, [currency, *totals[currency]])
    append(summary, [str(_("الإجمالي")), count])
    book.save(output)
    return count


@require_permission("advance.view")
def export(request):
    form = Filters(request.GET)
    if not form.is_valid():
        return HttpResponseBadRequest(_("تحقق من مرشحات التقرير."))
    output = SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    try:
        count = write_report(form.rows().iterator(chunk_size=1000), output)
        output.seek(0)
        with transaction.atomic():
            record("advance_exported", actor=request.user, ip=client_ip(request), object_type="Advance", rows=count)
        return FileResponse(output, as_attachment=True, filename="advances.xlsx")
    except Exception:
        output.close()
        raise
