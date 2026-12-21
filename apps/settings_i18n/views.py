from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.core.editor import is_editor, render_editor, saved
from apps.settings_i18n.forms import OfficialHolidayForm, SystemSettingsForm
from apps.settings_i18n.models import WORKING_WEEKDAYS, OfficialHoliday, SystemSettings
from apps.settings_i18n.services import recompute_open_response_deadlines


def _holiday_year(request):
    raw = request.POST.get("year") if request.method == "POST" else request.GET.get("year")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return timezone.localdate().year


def _holidays_url(year):
    return f"{reverse('app_settings:page')}?year={year}"


@login_required
@require_permission("settings.edit")
def settings_page(request):
    settings_obj = SystemSettings.load()
    year = _holiday_year(request)
    if request.method == "GET" and is_editor(request):
        return render_editor(request, "settings_i18n/_holiday_editor.html", {
            "holiday_form": OfficialHolidayForm(), "year": year,
        })
    holidays = OfficialHoliday.objects.filter(date__year=year)
    if request.method == "POST":
        form = SystemSettingsForm(request.POST, instance=settings_obj)
        if form.is_valid():
            with transaction.atomic():
                obj = form.save(commit=False)
                obj.updated_by = request.user
                obj.save()
                record(
                    "settings_updated",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="SystemSettings",
                    object_id=str(obj.pk),
                    company_name=obj.company_name,
                    division_name=obj.division_name,
                    report_footer_text=obj.report_footer_text,
                )
            messages.success(request, _("تم حفظ الإعدادات."))
            return redirect("app_settings:page")
    else:
        form = SystemSettingsForm(instance=settings_obj)
    return render(
        request,
        "settings_i18n/settings_page.html",
        {
            "form": form,
            "holiday_form": OfficialHolidayForm(),
            "holidays": holidays,
            "year": year,
            "working_weekdays": "\u060c ".join(str(label) for _, label in WORKING_WEEKDAYS),
        },
    )


@login_required
@require_permission("settings.edit")
@require_http_methods(["POST"])
def holiday_create(request):
    year = _holiday_year(request)
    form = OfficialHolidayForm(request.POST)
    if form.is_valid():
        with transaction.atomic():
            holiday = form.save(commit=False)
            holiday.created_by = request.user
            holiday.save()
            record(
                "holiday_created",
                actor=request.user,
                ip=client_ip(request),
                object_type="OfficialHoliday",
                object_id=str(holiday.pk),
                date=holiday.date.isoformat(),
                name=holiday.name_ar,
            )
            for finding, old_deadline in recompute_open_response_deadlines(affected_date=holiday.date, added=True):
                record(
                    "response_deadline_recomputed",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="Finding",
                    object_id=str(finding.pk),
                    trigger="holiday_created",
                    holiday_date=holiday.date.isoformat(),
                    finding_number=finding.finding_number,
                    old_deadline=old_deadline.isoformat(),
                    new_deadline=finding.response_deadline.isoformat(),
                )
        messages.success(request, _("تمت إضافة العطلة الرسمية."))
        return saved(request, HttpResponseRedirect(_holidays_url(year)))
    if is_editor(request):
        return render_editor(request, "settings_i18n/_holiday_editor.html", {"holiday_form": form, "year": year})
    messages.error(request, _("تعذر حفظ العطلة الرسمية."))
    return HttpResponseRedirect(_holidays_url(year))


@login_required
@require_permission("settings.edit")
@require_http_methods(["POST"])
def holiday_delete(request, pk):
    holiday = get_object_or_404(OfficialHoliday, pk=pk)
    year = holiday.date.year
    with transaction.atomic():
        date = holiday.date
        holiday.delete()
        record(
            "holiday_deleted",
            actor=request.user,
            ip=client_ip(request),
            object_type="OfficialHoliday",
            object_id=str(pk),
            date=date.isoformat(),
        )
        for finding, old_deadline in recompute_open_response_deadlines(affected_date=date, added=False):
            record(
                "response_deadline_recomputed",
                actor=request.user,
                ip=client_ip(request),
                object_type="Finding",
                object_id=str(finding.pk),
                trigger="holiday_deleted",
                holiday_date=date.isoformat(),
                finding_number=finding.finding_number,
                old_deadline=old_deadline.isoformat(),
                new_deadline=finding.response_deadline.isoformat(),
            )
    messages.success(request, _("تم حذف العطلة الرسمية."))
    return HttpResponseRedirect(_holidays_url(year))
