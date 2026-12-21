from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from . import advance_report
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_http_methods

from apps.core.editor import is_editor, render_editor, saved
from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.labels import event_label
from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record
from apps.core.pagination import paginate
from apps.responses.views import _auditee_view
from .forms import AdvanceForm, MessageForm, NoteForm, ReviewForm, SettlementForm
from .models import Advance, AdvanceMessage, AdvanceNote, NoteStatus

WRITE = "periodic_review.write"


def log(request, advance, event, **detail):
    record(event, actor=request.user, ip=client_ip(request), object_type="Advance",
           object_id=str(advance.pk), **detail)


def form_page(request, form, title, advance=None):
    return render_editor(request, "periodic_review/advance_form.html", {
        "form": form, "heading": title, "advance": advance,
    })


@require_permission("advance.view")
@require_permission(WRITE)
@require_http_methods(["GET", "POST"])
def create(request):
    form = AdvanceForm(request.POST if request.method == "POST" else None, auto_id="advance_%s")
    if form.is_valid():
        advance = form.save(commit=False)
        advance.currency = "IQD"
        advance.created_by = request.user
        with transaction.atomic():
            try:
                with transaction.atomic():
                    advance.save(force_insert=True)
            except IntegrityError:
                if not Advance.objects.filter(entity=advance.entity, year=advance.year, number=advance.number).exists():
                    raise
                form.add_error(None, _("القيد مسجّل سابقًا لهذه الجهة والسنة."))
            else:
                log(request, advance, "advance_created")
                if request.POST.get("from_register"):
                    request.session["created_advance"] = str(advance.pk)
                    return saved(request, redirect(reverse("periodic_review:advances", query=request.GET)))
                return redirect("periodic_review:advance", advance.pk)
    if is_editor(request):
        return render_editor(request, "periodic_review/_finance_dialog.html", {"form": form, "heading": _("تسجيل السلفة")})
    return advance_report.register(request, form)


@require_permission("advance.view")
def detail(request, pk):
    advance = get_object_or_404(Advance, pk=pk)
    events = AuditEvent.objects.filter(object_type="Advance", object_id=str(pk)).select_related("actor")
    return render(request, "periodic_review/advance.html", {
        "advance": advance, "can_write": request.user.has_permission(WRITE),
        "ready": advance.ready_to_close(),
        "can_close": request.user.has_permission("advance.approve_closure"),
        "notes": advance.notes.prefetch_related("messages"),
        "can_approve": request.user.has_permission("advance.approve_note"),
        "can_send": request.user.has_permission("advance.send_note"),
        "history": [(event_label(e.event_code), e) for e in events],
    })


@require_permission("advance.view")
@require_http_methods(["GET", "POST"])
@transaction.atomic
def action(request, pk, action):
    permission = "advance.approve_closure" if action == "approve_closure" else WRITE
    if not request.user.has_permission(permission):
        raise PermissionDenied
    advance = get_object_or_404(Advance.objects.select_for_update(), pk=pk)
    if advance.approved_by_id:
        return unavailable()
    if action in ("settle", "close", "approve_closure"):
        return settlement(request, advance, action)
    if action == "note":
        form = NoteForm(request.POST if request.method == "POST" else None)
        if not form.is_valid():
            return form_page(request, form, event_label("advance_note"), advance)
        note = form.save(commit=False)
        note.advance = advance
        note.author = request.user
        note.status = NoteStatus.INTERNAL if note.kind == AdvanceNote.Kind.INTERNAL else NoteStatus.DRAFT
        note.save()
        log(request, advance, "advance_note", note_id=str(note.pk))
        return saved(request, redirect("periodic_review:advance", pk))
    if action != "review":
        raise Http404
    if advance.auditor_id:
        return HttpResponseBadRequest(_("الإجراء غير متاح في الحالة الحالية."))
    form = ReviewForm(request.POST if request.method == "POST" else None)
    if not form.is_valid():
        return form_page(request, form, event_label("advance_review"), advance)
    advance.auditor = request.user
    advance.reviewed_on = form.cleaned_data["reviewed_on"]
    advance.result = form.cleaned_data["result"]
    advance.save()
    log(request, advance, "advance_review")
    return saved(request, redirect("periodic_review:advance", pk))


def visible_notes(user):
    if not user.entity_id or user.entity.is_deleted:
        raise PermissionDenied
    return AdvanceNote.objects.filter(
        advance__entity_id=user.entity_id, approved_by__isnull=False, sent_at__isnull=False,
        status__in=[NoteStatus.SENT, NoteStatus.REQUESTED, NoteStatus.REPLIED, NoteStatus.ACCEPTED],
    ).exclude(kind=AdvanceNote.Kind.INTERNAL)


@_auditee_view
def inbox(request):
    notes = visible_notes(request.user).select_related("advance").prefetch_related("messages").order_by("-sent_at", "pk")
    page, qs = paginate(request, notes)
    return render(request, "periodic_review/inbox.html", {"page_obj": page, "querystring": qs})


TRANSITIONS = {
    "approve": ("advance.approve_note", [NoteStatus.DRAFT], NoteStatus.APPROVED),
    "send": ("advance.send_note", [NoteStatus.APPROVED], NoteStatus.SENT),
    "request": (WRITE, [NoteStatus.REPLIED], NoteStatus.REQUESTED),
    "accept": (WRITE, [NoteStatus.REPLIED], NoteStatus.ACCEPTED),
    "reply": (None, [NoteStatus.SENT, NoteStatus.REQUESTED], NoteStatus.REPLIED),
}


@_auditee_view
def reply(request, pk):
    return change_note(request, visible_notes(request.user), pk, "reply")


@require_http_methods(["POST"])
def note_action(request, pk, action):
    if action == "reply":
        return reply(request, pk)
    if action not in TRANSITIONS:
        raise Http404
    if not request.user.is_authenticated or not request.user.has_permission("advance.view"):
        raise PermissionDenied
    if not request.user.has_permission(TRANSITIONS[action][0]):
        raise PermissionDenied
    return change_note(request, AdvanceNote.objects.all(), pk, action)


@transaction.atomic
def change_note(request, scope, pk, action):
    parent = get_object_or_404(scope.only("advance_id"), pk=pk)
    advance = Advance.objects.select_for_update().get(pk=parent.advance_id)
    note = get_object_or_404(scope.select_for_update(), pk=pk, advance=advance)
    allowed, target = TRANSITIONS[action][1:]
    if advance.approved_by_id or note.status not in allowed:
        return HttpResponseBadRequest(_("الإجراء غير متاح في الحالة الحالية."))
    if action == "approve":
        if request.user.pk == note.author_id:
            raise PermissionDenied
        note.approved_by = request.user
    elif action == "send":
        note.sent_at = timezone.now()
    elif action in ("request", "reply"):
        form = MessageForm(request.POST)
        if not form.is_valid():
            return HttpResponseBadRequest(_("أدخل رسالة من 1 إلى 4000 حرف."))
        AdvanceMessage.objects.create(note=note, author=request.user, is_reply=action == "reply",
                                      text=form.cleaned_data["text"])
    note.status = target
    note.save()
    log(request, advance, "advance_" + action, note_id=str(pk))
    if action == "reply":
        return redirect("periodic_review:inbox")
    return redirect("periodic_review:advance", advance.pk)


def unavailable():
    return HttpResponseBadRequest(_("الإجراء غير متاح في الحالة الحالية."))


@transaction.atomic
def settlement(request, advance, action):
    if action == "settle":
        if advance.settled_on or set(request.POST) - {"settlement_number", "settled_on", "csrfmiddlewaretoken"}:
            return unavailable()
        form = SettlementForm(request.POST if request.method == "POST" else None)
        if not form.is_valid():
            return form_page(request, form, event_label("advance_settle"), advance)
        advance.settlement_number = form.cleaned_data["settlement_number"]
        advance.settled_on = form.cleaned_data["settled_on"]
    elif request.method != "POST" or not advance.ready_to_close():
        return unavailable()
    elif action == "close":
        if advance.requested_by_id:
            return unavailable()
        advance.requested_by = request.user
        advance.requested_at = timezone.now()
    else:
        if not advance.requested_by_id:
            return unavailable()
        if advance.requested_by_id == request.user.pk:
            raise PermissionDenied
        advance.approved_by = request.user
        advance.approved_at = timezone.now()
    advance.save()
    log(request, advance, "advance_" + action)
    return saved(request, redirect("periodic_review:advance", advance.pk))
