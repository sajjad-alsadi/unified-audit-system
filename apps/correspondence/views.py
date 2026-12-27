"""شاشات سجل البريد (docs/specs/correspondence.md §11). القواعد في الخدمات، والنطاق من `visible_entries` وحده."""
import re
from collections import Counter
from datetime import timedelta
from io import BytesIO
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Count, F, Prefetch, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.labels import event_label
from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record
from apps.core.editor import is_editor, rejected, render_editor, saved
from apps.core.htmx import is_partial_request
from apps.core.pagination import paginate
from apps.core.parsing import clean_date_range, normalize_digits
from apps.core.preview import preview_kind, preview_response
from apps.core.sorting import apply_sort
from apps.correspondence import entries, files, incoming, outgoing, referrals, template_versions
from apps.correspondence.access import hidden_event_ids, linkable_engagements, visible_entries
from apps.correspondence.common import archived_message
from apps.correspondence.engagement_letters import CancelOutcome, engagement_cancelled, request_letter
from apps.correspondence.forms import (
    CloseForm,
    IncomingForm,
    LetterForm,
    LinkForm,
    OpeningForm,
    ReadyForm,
    ReasonForm,
    ReclassifyForm,
    ReferForm,
    RegisterForm,
    ReopenForm,
    ReplyForm,
    SignedForm,
    SubmitForm,
    TemplateForm,
    UploadForm,
    WithdrawForm,
)
from apps.correspondence.gaps import dismiss_gap, dismissal_problem, has_gap_list, listed_engagement, missing_letters
from apps.correspondence.letters import LetterPdfError, print_warning
from apps.correspondence.models import (
    COMPOSED_KINDS,
    DEPARTMENT_CODE,
    Direction,
    GapKind,
    Issuer,
    Kind,
    LetterTemplate,
    PartyType,
    Purpose,
    Status,
    TemplateStatus,
    TemplateVersion,
)
from apps.correspondence.numbering import may_set_opening, opening_required, opening_state, set_opening_numbers, today
from apps.correspondence.register_pdf import MAX_ROWS, render_register_pdf
from apps.correspondence.templating import COMMISSION_REF, FIELDS, REGISTER_FIELDS, REQUIRED, available_fields, deferred_values
from apps.engagements.tabs import tab_url
from apps.workpapers.evidence import MAX_FILE_SIZE_BYTES

UPLOADS_NOTICE_DAYS = 30
FIRST_YEAR = 2000  # ما قبلها ليس سنة سجل
PREVIOUS_ROWS = 10  # أقدم من ذلك في صفحة المجموعة وحدها، كي لا تدفع سجل السنة الجارية إلى أسفل
DETAIL_RELATIONS = (
    "party_entity", "engagement", "created_by", "closed_by", "signatory", "submitted_by", "review_requested_from",
    "reviewed_by", "approved_by", "cancelled_by", "report", "template_version__template", "current_referral__assignee",
)
SORTS = {"number": "number", "date": "dated_on", "subject": "subject", "status": "status"}
DEFAULT_ORDER = (F("dated_on").desc(nulls_first=True), "-number", "-created_at")
TEXT_SEARCH = ("subject", "addressee", "party_name", "party_unit", "party_entity__name_en", "their_number")
# أطوال تتسع لأعمدة القاعدة ولحد int(): ما زاد عليها ليس رقم قيد
NUMBER = re.compile(r"[0-9]{1,9}")
OUTGOING_REFERENCE = re.compile(rf"{DEPARTMENT_CODE}/([0-9]{{1,4}})/([0-9]{{1,9}})")
INCOMING_REFERENCE = re.compile(r"([0-9]{1,9})/([0-9]{4})")
# قراءة الكتاب وملفاته في سجل التدقيق، لا في السجل الزمني للقيد
READ_EVENTS = ("correspondence_file_previewed", "correspondence_file_downloaded", "letter_previewed")
WITHOUT_FILE_HINT = gettext_lazy("صحّح الملف، أو سجّل الوارد بلا ملف: اكتب سبب غيابه ومكان الأصل.")


@require_GET
@require_permission("correspondence.view")
def entry_list(request):
    """سجل السنة الجارية، ومعه «مفتوح من سنوات سابقة»؛ و`previous=1` يعرض هذه المجموعة وحدها كاملة.

    و`referred=1` تبويب «المحال إليّ»: ما لم يُغلق مما أُحيل إلى المستخدم، من المجموعتين معاً.
    """
    year = today().year
    visible = visible_entries(request.user)
    current, previous, archived = visible.current(year), visible.open_from_previous(year), visible.archived(year)
    narrow, direction, date_error = _filters(request)
    only_previous, only_mine = request.GET.get("previous") == "1", request.GET.get("referred") == "1"

    def found(group):
        return narrow(_referred_now(group, request.user) if only_mine else group)

    found_previous = found(previous)
    page, querystring = _page(request, found_previous if only_previous else found(current))
    on_top = not only_previous and page.number == 1
    query = request.GET.get("q", "").strip()
    context = {
        "page_obj": page,
        "querystring": querystring,
        "date_error": date_error,
        "filtered": only_previous or _is_filtered(request),
        "clear_url": reverse("correspondence:entry_list"),
        "year": year,
        "only_previous": only_previous,
        "only_mine": only_mine,
        "previous": found_previous.order_by(*DEFAULT_ORDER)[:PREVIOUS_ROWS] if on_top else [],
        "previous_total": found_previous.count() if on_top else 0,
        "previous_url": _with_params(request, previous="1"),
        "current_url": _with_params(request, previous=None),
        # ضمن نطاق المستخدم وحده، فلا يكشف العدد قيداً لا يراه
        "archived_matches": _narrowed(archived, direction, query).count() if query and not only_mine else 0,
        "archive_search_url": f"{reverse('correspondence:archive')}?{urlencode({'q': query, 'direction': direction})}",
        "can_register": request.user.has_permission("correspondence.register"),
        "can_prepare": request.user.has_permission("correspondence.prepare"),
        "uploads_open": files.uploads_open(),
        "opening_missing": opening_required(Direction.INCOMING),
        "empty_text": _("لا وارد محال إليك الآن.") if only_mine else _("لا قيود في سجل سنة %(year)s بعد.") % {"year": year},
    }
    if is_partial_request(request):
        return render(request, "correspondence/_entry_results.html", context)
    return render(
        request,
        "correspondence/entry_list.html",
        {
            **context,
            "tabs": _register_tabs(request.user, current, previous, archived, "referred" if only_mine else direction),
            "direction": direction,
            "statuses": Status.choices,
            "party_types": PartyType.choices,
            "issuers": Issuer.choices,
            "can_manage_templates": request.user.has_permission(template_versions.PERMISSION),
            "show_opening": may_set_opening(request.user) and any(opening_state(value)[1] is None for value in Direction.values),
            "uploads_notice": _uploads_notice(request.user),
        },
    )


@require_GET
@require_permission("correspondence.view")
def archive(request):
    """السنوات المنتهية بسجليها، أو نتائج بحث فيها كلها."""
    year = today().year
    visible = visible_entries(request.user)
    archived = visible.archived(year)
    direction = _choice(request, "direction", Direction.values)
    query = request.GET.get("q", "").strip()
    context = {"year": year, "searching": bool(query or direction), "clear_url": reverse("correspondence:archive")}
    if context["searching"]:
        page, querystring = _page(request, _narrowed(archived, direction, query))
        context |= {"page_obj": page, "querystring": querystring, "filtered": True}
    else:
        context["years"] = _archive_years(archived)
    if is_partial_request(request):
        return render(request, "correspondence/_archive_results.html", context)
    return render(
        request,
        "correspondence/archive.html",
        {
            **context,
            "tabs": _tabs_of(request.user, "archive"),
            "directions": Direction.choices,
        },
    )


@require_GET
@require_permission("correspondence.view")
def archive_year(request, year):
    if not FIRST_YEAR <= year < today().year:
        raise Http404
    archived = visible_entries(request.user).archived(today().year).filter(year=year)
    narrow, direction, date_error = _filters(request)
    page, querystring = _page(request, narrow(archived))
    context = {
        "page_obj": page,
        "querystring": querystring,
        "date_error": date_error,
        "filtered": _is_filtered(request),
        "clear_url": reverse("correspondence:archive_year", args=[year]),
        "archive_year": year,
        "empty_text": _("لا قيود مؤرشفة من سنة %(year)s.") % {"year": year},
    }
    if is_partial_request(request):
        return render(request, "correspondence/_entry_results.html", context)
    return render(
        request,
        "correspondence/archive_year.html",
        {
            **context,
            "tabs": _direction_tabs(context["clear_url"], _direction_counts(archived), direction),
            "direction": direction,
            "statuses": [(value, label) for value, label in Status.choices if value in (Status.ISSUED, Status.CANCELLED, Status.CLOSED)],
            "party_types": PartyType.choices,
            "issuers": Issuer.choices,
        },
    )


@require_GET
@require_permission("correspondence.view")
def entry_detail(request, pk):
    user = request.user
    entry = get_object_or_404(visible_entries(user).select_related(*DETAIL_RELATIONS), pk=pk)
    service = _service(entry)
    linked = _linked_entries(user, entry)
    # قبل قراءة الملفات: ما تغيّر بعدها يُبطل البصمة، فلا يُختم ملف لم يُعرض
    can = service.allowed_actions(user, entry)
    letter = _letter_context(user, entry, can, linked) if service is outgoing else {}
    rows = incoming.visible_files(user).filter(entry=entry)
    rows = list(rows.select_related("report_version") if entry.report_id else rows)
    active = [row for row in rows if not _is_withdrawn(row)]
    for row in rows:
        row.entry = entry
        row.is_withdrawn = _is_withdrawn(row)
    withdrawable = service.withdrawable(user, entry, active)
    for row in withdrawable:
        is_last = service is incoming and len(active) == 1
        row.withdraw_form = WithdrawForm(is_last=is_last, auto_id=f"withdraw_{row.pk}_%s")
    approve, archived = user.has_permission("correspondence.approve"), entry.is_archived
    reclassify_form = None
    if can["reclassify"]:
        reclassify_form = ReclassifyForm(entry=entry, can_lower=approve and not archived, auto_id="classification_%s")
    return render(
        request,
        "correspondence/entry_detail.html",
        {
            "entry": entry,
            "can": can,
            "archived": archived,
            "files": rows,
            "withdrawable": withdrawable,
            "has_active_file": bool(active),
            "uploads_open": files.uploads_open(),
            "max_upload_bytes": MAX_FILE_SIZE_BYTES,
            "engagement_in_scope": entry.engagement_id and linkable_engagements(user).filter(pk=entry.engagement_id).exists(),
            # صلاحية التقرير نفسها: القيد لا يفتح باباً إلى تقرير لا يراه المستخدم
            "report_in_scope": entry.report_id and user.has_permission("reports.view_all"),
            "referrals": entry.referrals.select_related("assignee", "referred_by") if entry.current_referral_id else [],
            "linked": linked,
            "closed_by_reply": next((row for row in linked if row.pk == entry.closed_by_reply_id), None),
            "timeline": _timeline(user, entry, rows),
            "close_form": CloseForm(auto_id="close_%s") if can.get("close") else None,
            "reopen_form": ReopenForm(auto_id="reopen_%s") if can.get("reopen") else None,
            # مؤرشف بأشد تصنيف لا يُرفع، فلا يُعرض نموذج بلا اختيار
            "reclassify_form": None if archived and reclassify_form and not reclassify_form.has_choice else reclassify_form,
            "link_form": LinkForm(user=user, entry=entry, auto_id="link_%s") if can["link"] else None,
            "upload_form": UploadForm(auto_id="upload_%s") if can["add_file"] else None,
            **letter,
            **(_letter_forms(user, entry, can, letter["reply_to"]) if letter else {}),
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
    if entry.is_archived:
        if request.method == "GET":
            messages.error(request, archived_message())
            return redirect("correspondence:entry_detail", pk)
        # الإرسال ترفضه الخدمة، فيبقى ما كُتب في النموذج مع السبب
    elif not incoming.can_edit_record(request.user, entry):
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


@require_http_methods(["GET", "POST"])
@require_permission("correspondence.view")
def incoming_refer(request, pk):
    rows = visible_entries(request.user).select_related("current_referral__assignee")
    entry = get_object_or_404(rows, pk=pk, direction=Direction.INCOMING)
    if not referrals.is_referrer(request.user):
        raise PermissionDenied
    if request.method == "GET" and not referrals.can_refer(request.user, entry):
        messages.error(request, archived_message() if entry.is_archived else referrals.closed_message())
        return redirect("correspondence:entry_detail", pk)
    form = ReferForm(request.POST or None, user=request.user, entry=entry, auto_id="refer_%s")
    if request.method == "POST" and form.is_valid():
        try:
            referral = referrals.refer(pk, **form.cleaned_data, actor=request.user, ip=client_ip(request))
        except ValidationError as error:
            form.add_error(None, error)
            if getattr(error, "code", None) == referrals.STALE:  # يُعرض من أُحيل إليه الآن مع ما كُتب
                entry = get_object_or_404(rows, pk=pk)
                form.show_as_current(entry.current_referral_id)
        else:
            name = referral.assignee.full_name or referral.assignee.username
            messages.success(request, _("أُحيل الوارد إلى %(name)s.") % {"name": name})
            # من كان يراه بالإحالة إليه وحدها تسقط رؤيته بإحالته إلى غيره
            still_seen = visible_entries(request.user).filter(pk=pk).exists()
            return saved(request, redirect("correspondence:entry_detail", pk) if still_seen else redirect("correspondence:entry_list"))
    return render_editor(request, "correspondence/refer_form.html", {"form": form, "entry": entry})


@require_POST
@require_permission("correspondence.view")
def incoming_close(request, pk):
    reason = CloseForm(request.POST).full_reason()
    return _act(request, pk, lambda who: incoming.close_incoming(pk, reason, **who), _("أُغلق الوارد."))


@require_POST
@require_permission("correspondence.view")
def entry_reopen(request, pk):
    def message(entry):
        done, referral = _("أُعيد فتح القيد."), entry.current_referral
        if entry.status != Status.REFERRED or referral.assignee_id == request.user.pk:
            return done
        name = referral.assignee.full_name or referral.assignee.username
        again = _("عاد محالاً إلى %(name)s ولم يُرسل إليه تنبيه؛ لتنبيهه أحِل الوارد إليه من جديد.") % {"name": name}
        return f"{done} {again}"

    return _act(request, pk, lambda who: entries.reopen(pk, request.POST.get("reason"), **who), message)


@require_POST
@require_permission("correspondence.view")
def entry_rearchive(request, pk):
    return _act(request, pk, lambda who: entries.rearchive(pk, **who), _("انتهى العمل على القيد."))


@require_POST
@require_permission("correspondence.view")
def entry_reclassify(request, pk):
    values = request.POST.get("classification"), request.POST.get("circulation_scope")
    return _act(request, pk, lambda who: entries.reclassify(pk, *values, **who), _reclassified_message)


def _reclassified_message(entry):
    """ومعها أعداد ما ارتفع معه لأن مرجع تكليفه مطبوع فيه، مما كان الفاعل يراه وحده."""
    message = _("حُفظ تصنيف القيد.")
    if not entry.raised_letters:
        return message
    raised = _("ورُفع إلى «سري للغاية» ما طُبع فيه مرجع التكليف من كتب: %(letters)s.")
    return f"{message} {raised % {'letters': '، '.join(entry.raised_letters)}}"


@require_POST
@require_permission("correspondence.view")
def entry_link(request, pk):
    engagement = request.POST.get("engagement") or None
    return _act(request, pk, lambda who: entries.link_engagement(pk, engagement, **who), _linked_message)


def _linked_message(entry):
    message = _("حُفظت مهمة القيد.")
    if not entry.reference_removed:
        return message
    return f"{message} {_('أُزيل مرجع التكليف من مهمته السابقة ومسودات كتبها.')}"


@require_POST
@require_permission("correspondence.view")
def entry_reply(request, pk):
    """تغيير الوارد الذي يرد عليه الكتاب، من صفحته."""
    chosen, closes = request.POST.get("reply_to") or None, "closes_transaction" in request.POST
    seen = request.POST.get("seen_reply", "")
    return _act(request, pk, lambda who: outgoing.set_reply(pk, chosen, closes, seen_reply=seen, **who), _("حُفظ الوارد الذي يرد عليه الكتاب."))


@require_http_methods(["GET", "POST"])
@require_permission("correspondence.prepare")
def ready_create(request):
    if not files.uploads_open():
        messages.error(request, _("رفع الملفات متوقف حالياً، ولا يُنشأ كتاب جاهز بلا ملفه."))
        return redirect("correspondence:entry_list")
    form = ReadyForm(request.POST or None, request.FILES or None, user=request.user, auto_id="ready_%s")
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            entry = outgoing.create_ready(
                data, data["file"], actor=request.user, ip=client_ip(request), pan_attestation=data["pan_attestation"]
            )
        except ValidationError as error:
            if response := _refused_letter(request, form, error):
                return response
        else:
            messages.success(request, _("حُفظت مسودة الكتاب. راجعها ثم قدّمها للاعتماد."))
            return saved(request, redirect("correspondence:entry_detail", entry.pk))
    return render_editor(request, "correspondence/ready_form.html", {"form": form})


@require_http_methods(["GET", "POST"])
@require_permission("correspondence.view")
def ready_edit(request, pk):
    return _edit_letter(request, pk, [Kind.READY], ReadyForm, "correspondence/ready_form.html", "ready_%s")


@require_http_methods(["GET", "POST"])
@require_permission("correspondence.prepare")
def letter_create(request):
    form = LetterForm(request.POST or None, user=request.user, reply_to=_received_to_answer(request), auto_id="letter_%s")
    if request.method == "POST" and form.is_valid():
        try:
            entry = outgoing.create_general(form.cleaned_data, actor=request.user, ip=client_ip(request))
        except ValidationError as error:
            _refused_letter(request, form, error)
        else:
            messages.success(request, _("حُفظت مسودة الكتاب. راجعها ثم قدّمها للاعتماد."))
            return saved(request, redirect("correspondence:entry_detail", entry.pk))
    return render_editor(request, "correspondence/letter_form.html", {"form": form})


def _received_to_answer(request):
    """الوارد الذي فُتح النموذج من زر «رد» في صفحته. وعند الإرسال يفحص النموذج ما اختير فيه."""
    received_id = request.GET.get("reply_to")
    if request.method != "GET" or not received_id:
        return None
    try:
        return get_object_or_404(outgoing.replyable(request.user), pk=received_id)
    except ValidationError:  # معرّف ليس UUID
        raise Http404


@require_http_methods(["GET", "POST"])
@require_permission("correspondence.view")
def letter_edit(request, pk):
    return _edit_letter(request, pk, COMPOSED_KINDS, LetterForm, "correspondence/letter_form.html", "letter_%s")


@require_GET
@require_permission("correspondence.view")
def letter_preview(request, pk):
    try:
        content = outgoing.preview_letter(pk, actor=request.user, ip=client_ip(request))
    except LetterPdfError:
        messages.error(request, _("تعذر توليد ملف المعاينة. أبلغ مدير النظام."))
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        return preview_response(ContentFile(content), "letter.pdf", None)
    return redirect("correspondence:entry_detail", pk)


@require_POST
@require_permission("correspondence.view")
def letter_refill(request, pk):
    return _act(
        request, pk, lambda who: outgoing.refill(pk, **_seen(request), **who), _("أُعيد ملء الكتاب من القالب الحالي. راجع نصه قبل تقديمه.")
    )


@require_POST
@require_permission("correspondence.view")
def letter_request(request, pk, kind):
    """زر الكتاب الناقص في صفحة المهمة."""
    try:
        entry = request_letter(pk, kind, actor=request.user, ip=client_ip(request))
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
        return redirect(tab_url(pk, "letters"))
    if entry.kind == Kind.START:
        messages.success(request, _("أُنشئت مسودة كتاب البدء. راجعها ثم قدّمها للاعتماد."))
    elif entry.kind == Kind.END:
        messages.success(request, _("أُنشئت مسودة كتاب الانتهاء. راجعها ثم قدّمها للاعتماد."))
    else:
        messages.success(request, _("أُنشئت مسودة كتاب الإلغاء. راجعها ثم قدّمها للاعتماد."))
    return redirect("correspondence:entry_detail", entry.pk)


@require_POST
@require_permission("correspondence.approve")
def cancellation_retry(request, pk):
    """«أعد المحاولة» في صفحة مهمة ملغاة لم يُعالج كتاب بدئها."""
    engagement = get_object_or_404(linkable_engagements(request.user), pk=pk)
    try:
        outcome = engagement_cancelled(engagement.pk, actor=request.user, ip=client_ip(request))
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        show = messages.info if outcome == CancelOutcome.NOTHING else messages.success
        show(request, outcome.label)
    return redirect(tab_url(pk, "letters"))


@require_GET
@require_permission("correspondence.view")
def gap_list(request):
    """ما يلزم من كتب المهام ولم يُعتمد بعد (§6.4)."""
    if not has_gap_list(request.user):
        raise PermissionDenied
    rows = missing_letters(request.user)
    page, querystring = paginate(request, rows)
    return render(
        request,
        "correspondence/gap_list.html",
        {
            "page_obj": page,
            "querystring": querystring,
            "tabs": _tabs_of(request.user, "gaps", rows),
            "can_prepare": request.user.has_permission("correspondence.prepare"),
            "can_dismiss": request.user.has_permission("correspondence.approve"),
        },
    )


@require_http_methods(["GET", "POST"])
@require_permission("correspondence.approve")
def gap_dismiss(request, pk, kind):
    engagement = listed_engagement(request.user, pk, kind)
    back = redirect("correspondence:gap_list")
    if problem := dismissal_problem(request.user, engagement, kind):  # تغيّر البند بعد عرض القائمة
        messages.error(request, problem)
        return back
    form = ReasonForm(request.POST if request.method == "POST" else None, label=_("سبب إغلاق البند"), auto_id="dismiss_%s")
    if request.method == "POST" and form.is_valid():
        try:
            dismiss_gap(pk, kind, form.cleaned_data["reason"], actor=request.user, ip=client_ip(request))
        except ValidationError as error:
            form.add_error("reason", error)
        else:
            messages.success(request, _("أُغلق البند، ولن يُطلب كتابه بعد الآن."))
            return saved(request, back)
    context = {"form": form, "engagement": engagement, "kind_label": GapKind(kind).label}
    return render_editor(request, "correspondence/gap_dismiss.html", context)


@require_POST
@require_permission("correspondence.view")
def draft_delete(request, pk):
    return _act(
        request, pk, lambda who: outgoing.delete_draft(pk, **who), _("حُذفت المسودة."), done=redirect("correspondence:entry_list")
    )


@require_POST
@require_permission("correspondence.view")
def letter_submit(request, pk):
    form = SubmitForm(request.POST, entry=_letter_or_404(request, pk))
    form.is_valid()  # مراجع لا يصلح كأنه لم يُختر: الخدمة تقول من يلزم
    reviewer = form.cleaned_data.get("reviewer")
    return _act(request, pk, lambda who: outgoing.submit(pk, reviewer=reviewer, **_seen_with_reply(request), **who), _("قُدِّم الكتاب للاعتماد."))


@require_POST
@require_permission("correspondence.view")
def letter_review(request, pk):
    return _act(request, pk, lambda who: outgoing.review(pk, **_seen_with_reply(request), **who), _("سُجّلت مراجعتك للكتاب."))


@require_POST
@require_permission("correspondence.view")
def letter_return(request, pk):
    reason = request.POST.get("reason")
    return _act(request, pk, lambda who: outgoing.return_to_draft(pk, reason, **who), _("أُعيد الكتاب إلى مسودة."))


@require_POST
@require_permission("correspondence.view")
def letter_approve(request, pk):
    def success(entry):
        return _("اعتُمد الكتاب بالرقم %(number)s. دوّن الرقم والتاريخ على النسخة الورقية.") % {"number": entry.reference}

    return _act(request, pk, lambda who: outgoing.approve(pk, **_seen_with_reply(request), **who), success)


@require_POST
@require_permission("correspondence.view")
def letter_cancel(request, pk):
    reason = request.POST.get("reason")
    return _act(request, pk, lambda who: outgoing.cancel(pk, reason, **who), _("أُلغي الكتاب، وبقي رقمه في السجل."))


@require_POST
@require_permission("correspondence.view")
def signed_upload(request, pk):
    entry = get_object_or_404(visible_entries(request.user), pk=pk, direction=Direction.OUTGOING)
    form = SignedForm(request.POST, request.FILES, entry=entry)
    if not form.is_valid():
        return _invalid_upload(request, pk, form)
    data = form.cleaned_data
    version = data.get("report_version")
    return _act(
        request,
        pk,
        lambda who: outgoing.attach_signed(
            pk,
            data["file"],
            pan_attestation=data["pan_attestation"],
            match_attested=data["match_attested"],
            report_version_id=version and version.pk,
            **who,
        ),
        _("رُفعت النسخة الموقّعة."),
    )


@require_POST
@require_permission("correspondence.view")
def file_upload(request, pk):
    entry = get_object_or_404(visible_entries(request.user), pk=pk)
    form = UploadForm(request.POST, request.FILES)
    if not form.is_valid():
        return _invalid_upload(request, pk, form)
    data = form.cleaned_data
    add = incoming.add_file if _service(entry) is incoming else outgoing.add_attachment
    return _act(
        request,
        pk,
        lambda who: add(pk, data["file"], pan_attestation=data["pan_attestation"], **who),
        _("رُفع الملف إلى القيد."),
    )


@require_POST
@require_permission("correspondence.view")
def file_withdraw(request, pk):
    entry_file = get_object_or_404(incoming.visible_files(request.user), pk=pk)
    service, extra = _service(entry_file.entry), {}
    if service is incoming:
        extra["no_file_reason"] = request.POST.get("no_file_reason")
    return _act(
        request,
        entry_file.entry_id,
        lambda who: service.withdraw_file(pk, request.POST.get("reason"), **extra, **who),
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
    if not may_set_opening(request.user):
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


@require_GET
@require_permission("correspondence.view")
def register_form(request):
    return _register_form(request, RegisterForm(auto_id="register_%s"))


@require_POST
@require_permission("correspondence.view")
def register_export(request):
    """كشف السجل PDF. لا يُحفظ، والحدث قبل إرساله: فشل تسجيله يمنع الملف."""
    form = RegisterForm(request.POST, auto_id="register_%s")
    if not form.is_valid():
        return _register_form(request, form)
    data = form.cleaned_data
    try:
        content, count = render_register_pdf(request.user, **data)
    except LetterPdfError:
        return rejected(request, _("تعذر توليد ملف الكشف. أبلغ مدير النظام."), redirect("correspondence:entry_list"))
    except ValidationError as error:
        form.add_error(None, error)
        return _register_form(request, form)
    period = {name: data[name].isoformat() for name in ("date_from", "date_to")}
    with transaction.atomic():
        record(
            "register_exported", actor=request.user, ip=client_ip(request), object_type="Register",
            direction=data["direction"], **period, rows=count,
        )
    return preview_response(ContentFile(content), "register-{date_from}-{date_to}.pdf".format(**period), None)


def _register_form(request, form):
    return render_editor(
        request,
        "correspondence/register_form.html",
        {"form": form, "limit": MAX_ROWS, "form_action": reverse("correspondence:register_pdf")},
    )


@require_GET
@require_permission(template_versions.PERMISSION)
def template_list(request):
    current = TemplateVersion.objects.filter(status__in=(TemplateStatus.ACTIVE, TemplateStatus.DRAFT)).select_related("activated_by")
    templates = LetterTemplate.objects.order_by("pk").prefetch_related(Prefetch("versions", current, to_attr="current"))
    rows = [{"template": template, **{version.status: version for version in template.current}} for template in templates]
    return render(request, "correspondence/template_list.html", {"rows": rows})


@require_GET
@require_permission(template_versions.PERMISSION)
def template_detail(request, pk):
    version = _version_or_404(pk)
    can = template_versions.allowed_actions(request.user, version)
    history = version.template.versions.select_related("created_by", "activated_by")
    return render(
        request,
        "correspondence/template_detail.html",
        {
            "version": version,
            "can": can,
            "fingerprint": template_versions.content_fingerprint(version),
            "editors": [row.user for row in version.editors.select_related("user").order_by("pk")],
            "history": history,
            "activation_problem": template_versions.activation_problem(version, request.user) if can["edit"] else None,
        },
    )


@require_POST
@require_permission(template_versions.PERMISSION)
def template_clone(request, pk):
    version = _version_or_404(pk)
    try:
        draft = template_versions.start_draft(version.template_id, pk, actor=request.user, ip=client_ip(request))
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
        return redirect("correspondence:template_detail", pk)
    messages.success(request, _("أُنشئت مسودة النسخة %(number)s.") % {"number": draft.version_no})
    return redirect("correspondence:template_detail", draft.pk)


@require_http_methods(["GET", "POST"])
@require_permission(template_versions.PERMISSION)
def template_edit(request, pk):
    version = _version_or_404(pk)
    if request.method == "GET" and version.status != TemplateStatus.DRAFT:
        messages.error(request, template_versions.not_draft_message())
        return redirect("correspondence:template_detail", pk)
    initial = {**template_versions.texts_of(version), "seen_fingerprint": template_versions.content_fingerprint(version)}
    form = TemplateForm(request.POST or None, initial=initial, auto_id="template_%s")
    is_stale = False
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            template_versions.edit_draft(
                pk, data, seen_fingerprint=data["seen_fingerprint"], actor=request.user, ip=client_ip(request)
            )
        except ValidationError as error:
            if is_stale := _is_stale(error):
                version = _version_or_404(pk)
                form.show_as_current(template_versions.content_fingerprint(version))
            else:
                form.add_error(None, error)
        else:
            messages.success(request, _("حُفظت المسودة. عاينها قبل تفعيلها."))
            return saved(request, redirect("correspondence:template_detail", pk))
    key = version.template.key
    return render_editor(
        request,
        "correspondence/template_form.html",
        {
            "form": form,
            "version": version,
            "is_stale": is_stale,
            "edited_by_other": version.editors.exists() and not template_versions.is_editor(version, request.user),
            "fields": [
                {"name": name, "label": FIELDS[name], "is_required": name in REQUIRED[key]} for name in available_fields(key)
            ],
        },
    )


@require_GET
@require_permission(template_versions.PERMISSION)
def template_preview(request, pk):
    try:
        content = template_versions.preview(pk, actor=request.user, ip=client_ip(request))
    except LetterPdfError:
        messages.error(request, _("تعذر توليد ملف المعاينة. أبلغ مدير النظام."))
        return redirect("correspondence:template_detail", pk)
    return preview_response(ContentFile(content), "template.pdf", None)


@require_POST
@require_permission(template_versions.PERMISSION)
def template_activate(request, pk):
    return _act_on_template(request, pk, template_versions.activate, _("فُعّلت النسخة، فتُعدّ منها الكتب التالية. وأُرشفت النسخة السابقة."))


@require_POST
@require_permission(template_versions.PERMISSION)
def template_discard(request, pk):
    return _act_on_template(request, pk, template_versions.discard, _("أُهملت المسودة. يمكن بدء مسودة جديدة من النسخة المفعّلة."))


def _version_or_404(pk):
    return get_object_or_404(TemplateVersion.objects.select_related("template", "created_by", "activated_by"), pk=pk)


def _act_on_template(request, pk, action, success):
    try:
        action(pk, **_seen(request), actor=request.user, ip=client_ip(request))
    except ValidationError as error:
        stale = _("تغيّرت النسخة بعد فتح الصفحة، فلم يُنفَّذ الإجراء. هذا نصها الآن؛ راجعه قبل المتابعة.")
        messages.error(request, stale if _is_stale(error) else " ".join(error.messages))
    else:
        messages.success(request, success)
    return redirect("correspondence:template_detail", pk)


def _choice(request, name, allowed):
    value = request.GET.get(name, "")
    return value if value in allowed else ""


def _is_filtered(request):
    return any(value for key, value in request.GET.items() if key not in ("page", "sort", "dir", "referred"))


def _filters(request):
    """(دالة تضيّق القيود بمرشحات الطلب، الاتجاه المختار، خطأ التاريخ)."""
    date_from, date_to, date_error = clean_date_range(request)
    direction = _choice(request, "direction", Direction.values)
    conditions = {
        "status": _choice(request, "status", Status.values),
        "party_type": _choice(request, "party_type", PartyType.values),
        "issuer": _choice(request, "issuer", [str(value) for value in Issuer.values]),
        "dated_on__gte": date_from,
        "dated_on__lte": date_to,
    }
    conditions = {lookup: value for lookup, value in conditions.items() if value}

    def narrow(entries):
        entries = _narrowed(entries, direction, request.GET.get("q", "").strip()).filter(**conditions)
        if request.GET.get("overdue") == "1":
            entries = entries.overdue(today())
        return entries.awaiting_signed() if request.GET.get("awaiting_signed") == "1" else entries

    return narrow, direction, date_error


def _narrowed(entries, direction, query):
    """بالاتجاه ونص البحث، بما يحتاجه صف القائمة."""
    if direction:
        entries = entries.filter(direction=direction)
    if query:
        entries = entries.filter(_search(query))
    return entries.select_related("party_entity", "current_referral", "engagement").with_awaiting()


def _referred_now(entries, user):
    """المحال إلى المستخدم ولم يُغلق."""
    return entries.referred_to(user).filter(status=Status.REFERRED)


def _page(request, entries):
    return paginate(request, apply_sort(request, entries, SORTS, DEFAULT_ORDER))


def _with_params(request, **changes):
    """رابط الصفحة نفسها بمرشحاتها بعد تغيير معاملات؛ None يحذف المعامل."""
    params = request.GET.copy()
    for name in ("page", "sort", "dir", *changes):
        params.pop(name, None)
    params.update({name: value for name, value in changes.items() if value is not None})
    return f"{request.path}?{params.urlencode()}" if params else request.path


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


def _direction_counts(entries):
    return Counter(dict(entries.order_by().values_list("direction").annotate(Count("pk"))))


def _direction_tabs(url, counts, current):
    labels = [("", _("الكل"), counts.total())] + [(value, label, counts[value]) for value, label in Direction.choices]
    return [
        {"url": f"{url}?direction={key}" if key else url, "label": label, "count": count, "active": key == current}
        for key, label, count in labels
    ]


def _tabs_of(user, active, gaps=None):
    year, visible = today().year, visible_entries(user)
    return _register_tabs(user, visible.current(year), visible.open_from_previous(year), visible.archived(year), active, gaps)


def _register_tabs(user, current, previous, archived, active, gaps=None):
    """تبويبات السجل: المفتوح من سنوات سابقة يُعدّ مع السنة الجارية لأنه يظهر معها. والنواقص لمن له قائمتها."""
    mine = _referred_now(current, user).count() + _referred_now(previous, user).count()
    mine_tab = {
        "url": f"{reverse('correspondence:entry_list')}?referred=1", "label": _("المحال إليّ"), "count": mine, "active": active == "referred",
    }
    counts = _direction_counts(current) + _direction_counts(previous)
    archive_tab = {
        "url": reverse("correspondence:archive"), "label": _("الأرشيف"), "count": archived.count(), "active": active == "archive",
    }
    tabs = [*_direction_tabs(reverse("correspondence:entry_list"), counts, active), mine_tab, archive_tab]
    if has_gap_list(user):
        gaps = missing_letters(user) if gaps is None else gaps
        tabs.append(
            {"url": reverse("correspondence:gap_list"), "label": _("النواقص"), "count": len(gaps), "active": active == "gaps"}
        )
    return tabs


def _archive_years(archived):
    """[{السنة، عدد الصادر، عدد الوارد}] من الأحدث، بحسب ما يراه المستخدم."""
    counts = archived.order_by().values_list("year", "direction").annotate(Count("pk"))
    years = {}
    for year, direction, count in counts:
        years.setdefault(year, {"year": year, **dict.fromkeys(Direction.values, 0)})[direction] = count
    return [years[year] for year in sorted(years, reverse=True)]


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


def _linked_entries(user, entry):
    """ما يتصل بالقيد من وارد وردوده وكتاب بدء وإلغائه وانتهائه وقيد تقريره، من الأقدم، ولكل صف صلته في `relation`.

    السير خطوة خطوة عبر القيود المرئية وحدها: ما لا يُبلغ إلا من قيد محجوب لا يظهر، ولا الصلة به.
    وثلاث خطوات تبلغ من كتاب الإلغاء بقية ردود الوارد؛ فعدد الاستعلامات لا يتبع عدد القيود.
    """
    found, frontier = {entry.pk: entry}, [entry]
    for _step in range(3):
        above = {pk for row in frontier for pk in (row.reply_to_id, row.refers_to_id) if pk}
        pks = [row.pk for row in frontier]
        near = Q(pk__in=above) | Q(reply_to__in=pks) | Q(refers_to__in=pks)
        near |= Q(report__in={row.about_report_id for row in frontier} - {None})
        near |= Q(about_report__in={row.report_id for row in frontier} - {None})
        frontier = list(visible_entries(user).filter(near).exclude(pk__in=found).select_related("engagement"))
        if not frontier:
            break
        found.update((row.pk, row) for row in frontier)
    del found[entry.pk]
    for row in found.values():
        if row.reply_to_id and (row.reply_to_id in found or row.reply_to_id == entry.pk):
            row.relation = _("رد نهائي") if row.closes_transaction else _("رد جزئي")
        else:
            row.relation = _linked_relation(row)
    return sorted(found.values(), key=lambda row: row.created_at)


def _linked_relation(row):
    if row.direction == Direction.INCOMING:
        return _("الوارد")
    return row.get_kind_display() if row.kind in (Kind.START, Kind.END, Kind.REPORT) else row.get_purpose_display()


def _timeline(user, entry, rows):
    events = AuditEvent.objects.filter(
        Q(object_type="Entry", object_id=str(entry.pk))
        | Q(object_type="EntryFile", object_id__in=[str(row.pk) for row in rows])
    ).exclude(event_code__in=READ_EVENTS)
    events = list(events.select_related("actor").order_by("-created_at"))
    # تسمية الحدث وحدها تقول إن للكتاب وارداً، فلا تُعرض لمن لا يراه
    hidden = hidden_event_ids(user, [event for event in events if event.event_code == "outgoing_reply_set"])
    return [{"label": event_label(event.event_code), "event": event} for event in events if event.pk not in hidden]


def _incoming_form(request, form, entry=None, duplicates=()):
    return render_editor(
        request, "correspondence/incoming_form.html", {"form": form, "entry": entry, "duplicates": duplicates}
    )


def _act(request, entry_pk, action, success, done=None):
    """ينفّذ خدمة على القيد ويعود إليه (أو إلى `done` بعد النجاح) برسالة النجاح، نصاً أو دالة في ناتجها، أو سبب الرفض."""
    before = get_object_or_404(visible_entries(request.user), pk=entry_pk)  # 404 قبل أي رسالة رفض
    was_archived = before.is_archived
    detail = redirect("correspondence:entry_detail", entry_pk)
    try:
        result = action({"actor": request.user, "ip": client_ip(request)})
    except ValidationError as error:
        # الصفحة التي يعود إليها تعرض المحتوى الحالي
        stale = _("تغيّر الكتاب بعد فتح الصفحة، فلم يُنفَّذ الإجراء. هذا محتواه الآن؛ راجعه قبل المتابعة.")
        messages.error(request, stale if _is_stale(error) else " ".join(error.messages))
        return detail
    message = success(result) if callable(success) else success
    if not was_archived and before.is_archived:  # يُقرأ من القاعدة: اكتمل فغادر السجل الجاري
        message = _("%(message)s انتقل القيد إلى أرشيف سنة %(year)s.") % {"message": message, "year": before.year}
    messages.success(request, message)
    if done is None and not visible_entries(request.user).filter(pk=entry_pk).exists():
        return redirect("correspondence:entry_list")  # رفع التصنيف قد يُسقط رؤية من رفعه
    return done or detail


def _service(entry):
    """وحدة الخدمات لاتجاه القيد: منها الإجراءات المسموحة وخدمات الملفات."""
    return incoming if entry.direction == Direction.INCOMING else outgoing


def _seen(request):
    """بصمة المحتوى كما أرسلتها الصفحة. لا تُحسب هنا: حسابها عند الإرسال يعتمد ما لم يره المستخدم."""
    return {"seen_fingerprint": request.POST.get("seen_fingerprint", "")}


def _seen_with_reply(request):
    """ومعها رمز الوارد المردود عليه وعلامته، لمن يقدّم الكتاب أو يراجعه أو يعتمده."""
    return {**_seen(request), "seen_reply": request.POST.get("seen_reply", "")}


def _file_ids(rows):
    return [str(row.pk) for row in rows]


def _files_since(entry, seen):
    """ملفات الكتاب الآن، وما أُضيف منها بعد فتح الصفحة (قد يحمل البديل اسم سابقه نفسه)، وهل سُحب شيء.
    ولا يُسمّى المسحوب: لا يراه كل من يعدّل."""
    seen = set(filter(None, seen.split(",")))
    rows = list(files.active_files(entry))
    for row in rows:
        row.is_new = bool(seen) and str(row.pk) not in seen
    return {"current_files": rows, "file_withdrawn": bool(seen - set(_file_ids(rows)))}


def _is_stale(error):
    return getattr(error, "code", None) == outgoing.STALE


def _letter_or_404(request, pk, kinds=outgoing.LETTER_KINDS):
    return get_object_or_404(visible_entries(request.user), pk=pk, direction=Direction.OUTGOING, kind__in=kinds)


def _edit_letter(request, pk, kinds, form_class, template, auto_id):
    """تعديل كتاب من هذه الأنواع وحدها: لكل نوع محرّره، وغيره كأنه غير موجود."""
    entry = _letter_or_404(request, pk, kinds)
    if not request.user.has_permission("correspondence.prepare"):
        raise PermissionDenied
    if request.method == "GET" and entry.status not in outgoing.EDITABLE_STATUSES:
        messages.error(request, outgoing.numbered_message())
        return redirect("correspondence:entry_detail", pk)
    file_ids = _file_ids(files.active_files(entry))
    form = form_class(
        request.POST or None,
        request.FILES or None,
        user=request.user,
        entry=entry,
        fingerprint=outgoing.content_fingerprint(entry),
        file_ids=file_ids,
        auto_id=auto_id,
    )
    current = {}
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            outgoing.update_draft(
                pk,
                data,
                seen_fingerprint=data["seen_fingerprint"],
                actor=request.user,
                ip=client_ip(request),
                upload=data.get("file"),
                pan_attestation=data.get("pan_attestation", False),
            )
        except ValidationError as error:
            if _is_stale(error):
                entry = _letter_or_404(request, pk, kinds)
                fingerprint = outgoing.content_fingerprint(entry)
                current = _files_since(entry, data["seen_files"])
                form.show_as_current(fingerprint, _file_ids(current["current_files"]))
            elif response := _refused_letter(request, form, error):
                return response
        else:
            messages.success(request, _("حُفظت تعديلات الكتاب."))
            return saved(request, redirect("correspondence:entry_detail", pk))
    deferred = {}
    if entry.defers_commission_ref:
        deferred = deferred_values(entry)
    if deferred.get(COMMISSION_REF, "") is None:  # المجدولة بلا تكليف
        del deferred[COMMISSION_REF]
    context = {"form": form, "entry": entry, "is_stale": bool(current), "deferred": deferred, "commission_field": COMMISSION_REF}
    if entry.kind == Kind.END and not entry.refers_to_id:
        context["unregistered_fields"] = REGISTER_FIELDS[:2]  # قيمتاهما من المرجع اليدوي لا من السجل
    return render_editor(request, template, {**context, **current})


def _letter_context(user, entry, can, linked):
    """ما تزيده صفحة الصادر على صفحة الوارد. والوارد وكتاب البدء من `linked`، فلا يُذكر محجوب."""
    is_letter = entry.kind in outgoing.LETTER_KINDS
    approver = user.has_permission("correspondence.approve")
    preparer = user.has_permission("correspondence.prepare")
    shown = {row.pk: row for row in linked}
    return {
        "fingerprint": outgoing.content_fingerprint(entry),
        "reply_seen": outgoing.reply_token(entry),
        "reply_to": shown.get(entry.reply_to_id),
        "is_letter": is_letter,
        # من طُلبت منه المراجعة يبدأ بها؛ ومن يعتمد وحده تكون عنده خياراً في «المزيد»
        "review_in_more": can["review"] and can["approve"] and entry.review_requested_from_id != user.pk,
        "paper_marks": _paper_marks(entry) if entries.awaiting_signed_copy(entry) else [],
        "stages": _stages(entry) if is_letter else [],
        # ومنهم المنشئ إن شارك: مسودة النظام ينشئها المدير ويعتمدها ما لم يعدّلها
        "participants": [row.user for row in entry.participants.select_related("user").order_by("pk")],
        "refers_to": shown.get(entry.refers_to_id),
        "about": next((row for row in linked if row.report_id and row.report_id == entry.about_report_id), None),
        # السبب لمن ينتظر أن يملك الإجراء، لا لكل من يرى الكتاب
        "approval_problem": outgoing.approval_obstacle(entry, user)
        if is_letter and approver and entry.status == Status.PENDING
        else None,
        # المعتمد وحده يُلغى، فما عداه لا ينتظر زراً
        "cancel_problem": outgoing.cancel_problem(entry, user) if is_letter and approver and entry.status == Status.APPROVED else None,
        "reason_reminder": entry.purpose == Purpose.CANCELLATION and entry.status == Status.DRAFT and can["edit"],
        # لمن يقدّم أو يعتمد: الملف المعتمد لا يُعدَّل بعدها
        "print_warning": print_warning(outgoing.letter_content(entry))
        if entry.is_composed and (can["submit"] or can["approve"])
        else None,
        "submit_problem": outgoing.submit_problem(entry, user) if is_letter and preparer and entry.status == Status.DRAFT else None,
    }


def _paper_marks(entry):
    """الرقم والتاريخ كما يُكتبان على الورق، من اليسار في اللغتين."""
    marks = (_("رقم القيد"), entry.reference), (_("تاريخ القيد"), f"{entry.dated_on:%Y/%m/%d}")
    return [(label, format_html('<bdi dir="ltr">{}</bdi>', value)) for label, value in marks]


def _stages(entry):
    """مراحل الكتاب لمؤشر الخطوات؛ والملغى خارجها."""
    path = [Status.DRAFT, Status.PENDING, Status.APPROVED, Status.ISSUED]
    if entry.status not in path:
        return []
    current = path.index(entry.status)
    stages = []
    for index, status in enumerate(path):
        state = "is-done" if index < current or entry.status == Status.ISSUED else "is-current" if index == current else ""
        if status == Status.DRAFT == entry.status and entry.return_reason:
            state = "is-current is-returned"
        stages.append({"label": status.label, "state": state, "is_current": index == current})
    return stages


def _letter_forms(user, entry, can, reply_to):
    return {
        "reply_form": ReplyForm(user=user, entry=entry, current=reply_to, auto_id="reply_%s") if can["reply"] else None,
        "submit_form": SubmitForm(entry=entry, auto_id="submit_%s") if can["submit"] and outgoing.needs_reviewer(entry) else None,
        "return_form": ReasonForm(label=_("سبب الإعادة"), auto_id="return_%s") if can["return"] else None,
        "cancel_form": ReasonForm(label=_("سبب الإلغاء"), auto_id="cancel_%s") if can["cancel"] else None,
        "signed_form": SignedForm(entry=entry, auto_id="signed_%s") if can["sign"] else None,
    }


def _refused_letter(request, form, error):
    """يضع خطأ الخدمة على حقله. وخطأ الملف داخل النافذة يعود وحده، فتبقى القيم والملف المختار."""
    by_field = getattr(error, "error_dict", {})
    if "file" in by_field and is_editor(request):
        return rejected(request, " ".join(ValidationError(by_field["file"]).messages), None)
    form.add_error(None, error if set(by_field) <= set(form.fields) else error.messages)
    return None


def _invalid_upload(request, entry_pk, form):
    """أخطاء النموذج في رسالة واحدة، وكل خطأ باسم حقله لأن الصفحة التي تعرضها لا تعيد النموذج."""
    messages.error(request, " ".join(f"{form[name].label}: {message}" for name, errors in form.errors.items() for message in errors))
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
