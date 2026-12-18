import json
from io import BytesIO

import openpyxl
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import FileResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.htmx import is_partial_request
from apps.accounts.permissions import require_permission
from apps.auditlog.labels import event_label
from apps.auditlog.models import AuditEvent
from apps.core.parsing import clean_date_range

PAGE_SIZE = 50
MAX_EXPORT_ROWS = 50000

SORT_FIELDS = ("created_at", "event_code", "username_snapshot", "object_type", "result")


def _filtered_events(request):
    events = AuditEvent.objects.all()
    if request.GET.get("event_code"):
        events = events.filter(event_code=request.GET["event_code"])
    if request.GET.get("username"):
        events = events.filter(username_snapshot__icontains=request.GET["username"])
    if request.GET.get("object_type"):
        events = events.filter(object_type=request.GET["object_type"])
    if request.GET.get("result"):
        events = events.filter(result=request.GET["result"])
    date_from, date_to, _error = clean_date_range(request)
    if date_from:
        events = events.filter(created_at__date__gte=date_from)
    if date_to:
        events = events.filter(created_at__date__lte=date_to)
    return events


def _date_filter_error(request):
    _from, _to, error = clean_date_range(request)
    return error


def _querystring(request):
    params = request.GET.copy()
    params.pop("page", None)
    return params.urlencode()


@login_required
@require_permission("auditlog.view")
def log_list(request):
    events = _filtered_events(request)
    sort = request.GET.get("sort")
    if sort not in SORT_FIELDS:
        sort = "created_at"
    direction = request.GET.get("dir")
    if direction not in {"asc", "desc"}:
        direction = "desc"
    events = events.order_by(f"-{sort}" if direction == "desc" else sort, "-created_at")
    page = Paginator(events, PAGE_SIZE).get_page(request.GET.get("page"))
    for event in page.object_list:
        event.label = event_label(event.event_code)
    context = {
        "page_obj": page,
        "event_code_choices": (
            AuditEvent.objects.values_list("event_code", flat=True).distinct().order_by("event_code")
        ),
        "object_type_choices": (
            AuditEvent.objects.exclude(object_type="")
            .values_list("object_type", flat=True)
            .distinct()
            .order_by("object_type")
        ),
        "result_choices": AuditEvent.RESULT_CHOICES,
        "filter_error": _date_filter_error(request),
        "querystring": _querystring(request),
    }
    if is_partial_request(request):
        return render(request, "auditlog/_log_results.html", context)
    return render(request, "auditlog/log_list.html", context)


@login_required
@require_permission("auditlog.view")
def log_detail(request, pk):
    event = get_object_or_404(AuditEvent, pk=pk)
    event.label = event_label(event.event_code)
    return render(request, "auditlog/log_detail.html", {"event": event})


@login_required
@require_permission("auditlog.view")
def object_history(request, object_type, object_id):
    events = (
        AuditEvent.objects.filter(object_type=object_type, object_id=object_id)
        .order_by("-created_at")[:200]
    )
    for event in events:
        event.label = event_label(event.event_code)
    return render(
        request,
        "auditlog/object_history.html",
        {"object_type": object_type, "object_id": object_id, "events": events},
    )


@login_required
@require_permission("auditlog.view")
def log_export(request):
    events = _filtered_events(request)[:MAX_EXPORT_ROWS]
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = str(_("سجل تدقيق النظام"))
    sheet.sheet_view.rightToLeft = True
    sheet.append(
        [
            str(_("الطابع الزمني")),
            str(_("الحدث")),
            str(_("الفاعل")),
            "IP",
            str(_("نوع الكائن")),
            str(_("المعرّف")),
            str(_("النتيجة")),
            str(_("التفاصيل")),
        ]
    )
    for event in events.iterator():
        sheet.append(
            [
                timezone.localtime(event.created_at).strftime("%Y-%m-%d %H:%M:%S"),
                str(event_label(event.event_code)),
                event.username_snapshot,
                event.ip_address or "—",
                event.object_type or "—",
                event.object_id or "—",
                str(event.get_result_display()),
                json.dumps(event.detail, ensure_ascii=False, default=str) if event.detail else "—",
            ]
        )
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    filename = f"audit-log-{timezone.localdate().isoformat()}.xlsx"
    return FileResponse(buffer, as_attachment=True, filename=filename)
