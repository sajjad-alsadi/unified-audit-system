"""شاشات سجل البريد (docs/specs/correspondence.md §11). القواعد في الخدمات، والنطاق من `visible_entries` وحده."""
import re
from datetime import timedelta
from io import BytesIO

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.db.models import Count, F, Q
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.middleware import client_ip
from apps.accounts.models import HeadTitle
from apps.accounts.permissions import require_permission
from apps.auditlog.labels import event_label
from apps.auditlog.models import AuditEvent
from apps.core.editor import is_editor, rejected, render_editor, saved
from apps.core.htmx import is_partial_request
from apps.core.pagination import paginate
from apps.core.parsing import clean_date_range, normalize_digits
from apps.core.preview import preview_kind, preview_response
from apps.core.sorting import apply_sort
from apps.correspondence import entries, files, incoming
from apps.correspondence.access import linkable_engagements, visible_entries
from apps.correspondence.forms import (
    CloseForm,
    IncomingForm,
    LinkForm,
    OpeningForm,
    ReclassifyForm,
    ReopenForm,
    UploadForm,
    WithdrawForm,
)
from apps.correspondence.models import DEPARTMENT_CODE, Direction, Issuer, PartyType, Status
from apps.correspondence.numbering import opening_required, opening_state, set_opening_numbers, today
from apps.workpapers.evidence import MAX_FILE_SIZE_BYTES

UPLOADS_NOTICE_DAYS = 30
SORTS = {"number": "number", "date": "dated_on", "subject": "subject", "status": "status"}
DEFAULT_ORDER = (F("dated_on").desc(nulls_first=True), "-number", "-created_at")
TEXT_SEARCH = ("subject", "addressee", "party_name", "party_unit", "party_entity__name_en", "their_number")
# أطوال تتسع لأعمدة القاعدة ولحد int(): ما زاد عليها ليس رقم قيد
NUMBER = re.compile(r"[0-9]{1,9}")
OUTGOING_REFERENCE = re.compile(rf"{DEPARTMENT_CODE}/([0-9]{{1,4}})/([0-9]{{1,9}})")
INCOMING_REFERENCE = re.compile(r"([0-9]{1,9})/([0-9]{4})")
# قراءة الملفات في سجل التدقيق، لا في السجل الزمني للقيد
READ_EVENTS = ("correspondence_file_previewed", "correspondence_file_downloaded")
WITHOUT_FILE_HINT = gettext_lazy("صحّح الملف، أو سجّل الوارد بلا ملف: اكتب سبب غيابه ومكان الأصل.")


@require_GET
@require_permission("correspondence.view")
def entry_list(request):
    visible = visible_entries(request.user)
    date_from, date_to, date_error = clean_date_range(request)
    direction = _choice(request, "direction", Direction.values)
    entries = _filtered(request, visible, direction, date_from, date_to)
    entries = apply_sort(request, entries.select_related("party_entity"), SORTS, DEFAULT_ORDER)
    page, querystring = paginate(request, entries)
    context = {
        "page_obj": page,
        "querystring": querystring,
        "date_error": date_error,
        "filtered": any(value for key, value in request.GET.items() if key not in ("page", "sort", "dir")),
        "can_register": request.user.has_permission("correspondence.register"),
        "opening_missing": opening_required(Direction.INCOMING),
    }
    if is_partial_request(request):
        return render(request, "correspondence/_entry_results.html", context)
    return render(
        request,
        "correspondence/entry_list.html",
        {
            **context,
            "tabs": _direction_tabs(visible, direction),
            "direction": direction,
            "statuses": Status.choices,
            "party_types": PartyType.choices,
            "issuers": Issuer.choices,
            "show_opening": _sets_opening(request.user) and any(opening_state(value)[1] is None for value in Direction.values),
            "uploads_notice": _uploads_notice(request.user),
        },
    )


@require_GET
@require_permission("correspondence.view")
def entry_detail(request, pk):
    user = request.user
    entry = get_object_or_404(
        visible_entries(user).select_related("party_entity", "engagement", "created_by", "closed_by"), pk=pk
    )
    can = incoming.allowed_actions(user, entry)
    rows = list(incoming.visible_files(user).filter(entry=entry))
    active = [row for row in rows if not _is_withdrawn(row)]
    for row in rows:
        row.entry = entry
        row.is_withdrawn = _is_withdrawn(row)
        if not row.is_withdrawn and incoming.can_withdraw(user, row):
            row.withdraw_form = WithdrawForm(is_last=len(active) == 1, auto_id=f"withdraw_{row.pk}_%s")
    approve = user.has_permission("correspondence.approve")
    return render(
        request,
        "correspondence/entry_detail.html",
        {
            "entry": entry,
            "can": can,
            "files": rows,
            "withdrawable": [row for row in rows if hasattr(row, "withdraw_form")],
            "has_active_file": bool(active),
            "uploads_open": files.uploads_open(),
            "max_upload_bytes": MAX_FILE_SIZE_BYTES,
            "engagement_in_scope": entry.engagement_id and linkable_engagements(user).filter(pk=entry.engagement_id).exists(),
            "timeline": _timeline(entry, rows),
            "close_form": CloseForm(auto_id="close_%s") if can["close"] else None,
            "reopen_form": ReopenForm(auto_id="reopen_%s") if can["reopen"] else None,
            "reclassify_form": ReclassifyForm(entry=entry, can_lower=approve, auto_id="classification_%s")
            if can["reclassify"]
            else None,
            "link_form": LinkForm(user=user, entry=entry, auto_id="link_%s") if can["link"] else None,
            "upload_form": UploadForm(auto_id="upload_%s") if can["add_file"] else None,
        },
    )


@require_http_methods(["GET", "POST"])
@require_permission("correspondence.register")
def incoming_create(request):
    if opening_required(Direction.INCOMING):
        messages.error(request, _("لا يُسجَّل وارد قبل أن يضبط مدير القسم رقم افتتاح سجل الوارد."))
        return redirect("correspondence:entry_list")
    form = IncomingForm(request.POST or None, request.FILES or None, user=request.user, auto_id="incoming_%s")
    duplicates = []
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        if not form.is_confirmed():
            duplicates = list(incoming.possible_duplicates(request.user, data)[:5])
        if duplicates:
            form.ask_to_confirm()
        else:
            try:
                entry = incoming.register_incoming(
                    data,
                    data.get("files", []),
                    actor=request.user,
                    ip=client_ip(request),
                    pan_attestation=data.get("pan_attestation", False),
                )
            except ValidationError as error:
                file_errors = getattr(error, "error_dict", {}).get("files")
                if file_errors:
                    message = " ".join([*ValidationError(file_errors).messages, str(WITHOUT_FILE_HINT)])
                    if is_editor(request):  # النافذة تُبقي القيم والملف المختار
                        return rejected(request, message, None)
                    error = ValidationError({"files": message})
                form.add_error(None, error)
            else:
                messages.success(
                    request, _("سُجّل الوارد بالرقم %(number)s. دوّن الرقم والتاريخ على الأصل.") % {"number": entry.reference}
                )
                return saved(request, redirect("correspondence:entry_detail", entry.pk))
    return _incoming_form(request, form, duplicates=duplicates)


@require_http_methods(["GET", "POST"])
@require_permission("correspondence.view")
def incoming_edit(request, pk):
    entry = get_object_or_404(visible_entries(request.user), pk=pk)
    if not incoming.can_edit_record(request.user, entry):
        raise PermissionDenied
    form = IncomingForm(request.POST or None, user=request.user, entry=entry, auto_id="incoming_%s")
    if request.method == "POST" and form.is_valid():
        try:
            incoming.update_incoming(pk, form.cleaned_data, actor=request.user, ip=client_ip(request))
        except ValidationError as error:
            # ما لا حقل له في النموذج (كملف سُحب أثناء التعبئة) خطأ عام
            in_form = set(getattr(error, "error_dict", {})) <= set(form.fields)
            form.add_error(None, error if in_form else error.messages)
        else:
            messages.success(request, _("حُفظت تعديلات الوارد."))
            return saved(request, redirect("correspondence:entry_detail", pk))
    return _incoming_form(request, form, entry=entry)


@require_POST
@require_permission("correspondence.view")
def incoming_close(request, pk):
    reason = CloseForm(request.POST).full_reason()
    return _act(request, pk, lambda who: incoming.close_incoming(pk, reason, **who), _("أُغلق الوارد."))


@require_POST
@require_permission("correspondence.view")
def entry_reopen(request, pk):
    return _act(request, pk, lambda who: incoming.reopen(pk, request.POST.get("reason"), **who), _("أُعيد فتح القيد."))


@require_POST
@require_permission("correspondence.view")
def entry_reclassify(request, pk):
    values = request.POST.get("classification"), request.POST.get("circulation_scope")
    return _act(request, pk, lambda who: entries.reclassify(pk, *values, **who), _("حُفظ تصنيف القيد."))


@require_POST
@require_permission("correspondence.view")
def entry_link(request, pk):
    engagement = request.POST.get("engagement") or None
    return _act(request, pk, lambda who: entries.link_engagement(pk, engagement, **who), _("حُفظت مهمة القيد."))


@require_POST
@require_permission("correspondence.view")
def file_upload(request, pk):
    form = UploadForm(request.POST, request.FILES)
    if not form.is_valid():
        get_object_or_404(visible_entries(request.user), pk=pk)
        messages.error(request, " ".join(message for errors in form.errors.values() for message in errors))
        return redirect("correspondence:entry_detail", pk)
    data = form.cleaned_data
    return _act(
        request,
        pk,
        lambda who: incoming.add_file(pk, data["file"], pan_attestation=data["pan_attestation"], **who),
        _("رُفع الملف إلى القيد."),
    )


@require_POST
@require_permission("correspondence.view")
def file_withdraw(request, pk):
    entry_file = get_object_or_404(incoming.visible_files(request.user), pk=pk)
    return _act(
        request,
        entry_file.entry_id,
        lambda who: incoming.withdraw_file(
            pk, request.POST.get("reason"), no_file_reason=request.POST.get("no_file_reason"), **who
        ),
        _("سُحب الملف."),
    )


@require_GET
@require_permission("correspondence.view")
def file_download(request, pk):
    entry_file = get_object_or_404(incoming.visible_files(request.user), pk=pk)
    content = _verified_content(request, entry_file)
    if content is None:
        return redirect("correspondence:entry_detail", entry_file.entry_id)
    files.record_access("correspondence_file_downloaded", entry_file, actor=request.user, ip=client_ip(request))
    response = FileResponse(
        BytesIO(content), as_attachment=True, filename=entry_file.original_filename, content_type=entry_file.content_type
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "no-store, private"
    return response


@require_GET
@require_permission("correspondence.view")
def file_preview(request, pk):
    entry_file = get_object_or_404(incoming.visible_files(request.user), pk=pk)
    if not preview_kind(entry_file.original_filename, entry_file.size_bytes):
        return HttpResponse(status=415)
    framed = request.headers.get("Sec-Fetch-Dest") in ("iframe", "image")
    content = _verified_content(request, entry_file, notify=not framed)
    if content is not None:
        files.record_access("correspondence_file_previewed", entry_file, actor=request.user, ip=client_ip(request))
        return preview_response(ContentFile(content), entry_file.original_filename, entry_file.size_bytes)
    if not framed:
        return redirect("correspondence:entry_detail", entry_file.entry_id)
    # صفحة القيد لا تُعرض داخل إطار المعاينة (X-Frame-Options)، فتُعرض الرسالة وحدها فيه
    message = _damaged_message().encode()
    response = preview_response(ContentFile(message), "message.txt", len(message))
    response.status_code = 409
    return response


@require_http_methods(["GET", "POST"])
@require_permission("correspondence.approve")
def opening(request):
    if not _sets_opening(request.user):
        raise PermissionDenied
    form = OpeningForm(request.POST if request.method == "POST" else None, auto_id="opening_%s")
    if request.method == "POST" and form.is_valid():
        try:
            set_opening_numbers(form.changes(), actor=request.user, ip=client_ip(request))
        except ValidationError as error:  # مُنح رقم بين عرض الصفحة وإرسالها
            form.add_error(None, error)
        else:
            messages.success(request, _("حُفظ رقم الافتتاح."))
            return saved(request, redirect("correspondence:entry_list"))
    return render_editor(request, "correspondence/opening_form.html", {"form": form, "year": today().year})


def _choice(request, name, allowed):
    value = request.GET.get(name, "")
    return value if value in allowed else ""


def _filtered(request, entries, direction, date_from, date_to):
    status = _choice(request, "status", Status.values)
    party_type = _choice(request, "party_type", PartyType.values)
    issuer = _choice(request, "issuer", [str(value) for value in Issuer.values])
    conditions = {
        "direction": direction,
        "status": status,
        "party_type": party_type,
        "issuer": issuer,
        "dated_on__gte": date_from,
        "dated_on__lte": date_to,
    }
    entries = entries.filter(**{lookup: value for lookup, value in conditions.items() if value})
    if request.GET.get("awaiting_signed") == "1":
        entries = entries.filter(direction=Direction.OUTGOING, status=Status.APPROVED)
    query = request.GET.get("q", "").strip()
    return entries.filter(_search(query)) if query else entries


def _search(text):
    """العدد الكامل بصيغتيه، أو الرقم وحده، أو نص في الموضوع والجهة ورقم كتابهم؛ بأرقام لاتينية أو عربية."""
    if "\x00" in text:  # لا يُحفظ في PostgreSQL ولا يُقبل في الاستعلام
        return Q(pk__in=[])
    latin = normalize_digits(text)
    found = Q()
    for field in TEXT_SEARCH:
        found |= Q(**{f"{field}__icontains": text}) | Q(**{f"{field}__icontains": latin})
    compact = re.sub(r"\s*/\s*", "/", latin)
    if match := OUTGOING_REFERENCE.fullmatch(compact):
        found |= Q(direction=Direction.OUTGOING, issuer=int(match[1]), number=int(match[2]))
    if match := INCOMING_REFERENCE.fullmatch(compact):
        found |= Q(direction=Direction.INCOMING, number=int(match[1]), year=int(match[2]))
    if NUMBER.fullmatch(compact):
        found |= Q(number=int(compact))
    return found


def _direction_tabs(visible, current):
    counts = dict(visible.order_by().values_list("direction").annotate(Count("pk")))
    labels = [("", _("الكل"), sum(counts.values()))]
    labels += [(value, label, counts.get(value, 0)) for value, label in Direction.choices]
    return [{"key": key, "label": label, "count": count, "active": key == current} for key, label, count in labels]


def _sets_opening(user):
    return user.has_permission("correspondence.approve") and user.head_title == HeadTitle.DIRECTOR


def _uploads_notice(user):
    """تنبيه المدير ومعاونه إلى قرب انتهاء مدة الرفع قبل الفحص أو انتهائها (المواصفة §9)."""
    if not user.has_permission("correspondence.approve"):
        return None
    until = settings.CORRESPONDENCE_UPLOADS_UNTIL
    if not files.uploads_open():
        return _("رفع الملفات إلى سجل البريد متوقف لأن مدته المسموح بها غير سارية. يُسجَّل الوارد بلا ملف مع ذكر السبب إلى أن تُجدَّد.")
    if until - today() > timedelta(days=UPLOADS_NOTICE_DAYS):
        return None
    return _("ينتهي السماح برفع الملفات قبل فحصها من البرمجيات الخبيثة في %(date)s، ثم يتوقف الرفع ما لم يُجدَّد.") % {
        "date": until.strftime("%Y/%m/%d")
    }


def _is_withdrawn(entry_file):
    return hasattr(entry_file, "withdrawal")


def _timeline(entry, rows):
    events = AuditEvent.objects.filter(
        Q(object_type="Entry", object_id=str(entry.pk))
        | Q(object_type="EntryFile", object_id__in=[str(row.pk) for row in rows])
    ).exclude(event_code__in=READ_EVENTS)
    return [{"label": event_label(event.event_code), "event": event} for event in events.select_related("actor").order_by("-created_at")]


def _incoming_form(request, form, entry=None, duplicates=()):
    return render_editor(
        request, "correspondence/incoming_form.html", {"form": form, "entry": entry, "duplicates": duplicates}
    )


def _act(request, entry_pk, action, success):
    """ينفّذ خدمة على القيد ويعود إليه برسالة النجاح أو سبب الرفض."""
    get_object_or_404(visible_entries(request.user), pk=entry_pk)  # 404 قبل أي رسالة رفض
    try:
        action({"actor": request.user, "ip": client_ip(request)})
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, success)
    return redirect("correspondence:entry_detail", entry_pk)


def _damaged_message():
    return _("تعذر فتح الملف: هو مفقود من التخزين أو لا يطابق بصمته المسجّلة. سُجّلت الواقعة؛ أبلغ مدير النظام.")


def _verified_content(request, entry_file, notify=True):
    """البايتات المتحقق منها، أو None بعد تسجيل فشل التحقق."""
    try:
        return files.read_verified(entry_file)
    except files.FileIntegrityError as error:
        files.record_access(
            "correspondence_file_integrity_failed",
            entry_file,
            actor=request.user,
            ip=client_ip(request),
            reason=error.reason,
        )
        if notify:
            messages.error(request, _damaged_message())
        return None
