from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.engagements.access import is_working_member
from apps.engagements.tabs import tab_url
from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record
from apps.core.preview import preview_kind, preview_response
from apps.engagements.models import WorkProgramProcedure
from apps.notifications import service as notification_service
from apps.workpapers.evidence import MAX_FILE_SIZE_BYTES, content_type_for, validate_upload
from apps.workpapers.forms import (
    EvidenceUploadForm,
    WorkpaperForm,
    WorkpaperReturnForm,
    WorkpaperReviewForm,
)
from apps.workpapers.models import (
    NON_TERMINAL_ENGAGEMENT_STATUSES,
    EvidenceFile,
    Status,
    Workpaper,
)


def _engagement(workpaper):
    return workpaper.procedure.work_program.engagement


def engagement_workpapers(user, engagement):
    return (
        visible_workpapers(user)
        .filter(procedure__work_program__engagement=engagement)
        .select_related("procedure", "prepared_by")
        # ن-32: ضمّ الأعضاء في نطاق مسؤول الشعبة يكرّر الصفوف؛ العدّ المميَّز يمنع تضخيم أعداد الأدلة.
        .annotate(evidence_count=Count("evidence_files", filter=Q(evidence_files__is_deleted=False), distinct=True))
    )


def _detail_url(workpaper):
    return redirect("workpapers:workpaper_detail", workpaper.pk)


def visible_workpapers(user):
    role = user.role.code if user.role else ""
    filters = Q(is_deleted=False) & Q(procedure__is_deleted=False) & Q(
        procedure__work_program__engagement__is_deleted=False
    )
    if role == "head":
        return Workpaper.objects.filter(filters)
    if role == "supervisor":
        return Workpaper.objects.filter(
            filters
            & (
                Q(procedure__work_program__engagement__division=user.division)
                | Q(procedure__work_program__engagement__members__user=user)
            )
        ).distinct()
    if role == "auditor":
        return Workpaper.objects.filter(filters & Q(procedure__work_program__engagement__members__user=user)).distinct()
    return Workpaper.objects.none()


def _get_visible_workpaper(request, pk):
    return get_object_or_404(
        visible_workpapers(request.user).select_related(
            "procedure__work_program__engagement", "prepared_by", "reviewed_by"
        ),
        pk=pk,
    )


def _reject_preparer(request, workpaper):
    if workpaper.prepared_by_id != request.user.id:
        messages.error(request, _("إدارة ورقة العمل يفعلها المُعِد وحده."))
        return True
    return False


def _reject_not_member(request, engagement):
    if not engagement.members.filter(user=request.user).exists():
        messages.error(request, _("إنشاء أوراق العمل وأدلتها لفريق المهمة المُسند حصراً."))
        return True
    if not is_working_member(request.user, engagement):
        # م-20: العضو المُسند بعد بدء التنفيذ يوقّع إقرار استقلاليته قبل العمل.
        messages.error(request, _("وقّع إقرار الاستقلالية قبل العمل في هذه المهمة."))
        return True
    return False


def _reject_terminal(request, engagement):
    if engagement.status not in NON_TERMINAL_ENGAGEMENT_STATUSES:
        messages.error(request, _("مهمة التدقيق مغلقة ولا تقبل أوراق عمل."))
        return True
    return False


def _reject_not_draft_evidence(request, workpaper):
    if workpaper.status != Status.DRAFT:
        messages.error(request, _("تُرفع الأدلة وتُسحب على مسودة ورقة العمل وحدها؛ بعد التقديم تُعاد للتعديل أولاً."))
        return True
    return False


def _reject_reviewer(request, workpaper):
    if workpaper.prepared_by_id == request.user.id:
        messages.error(request, _("لا يستطيع أحد اعتماد عمل أنجزه بنفسه (فصل المهام)."))
        return True
    return False


WORKPAPER_NOTIFIERS = {
    "workpaper_submitted": notification_service.notify_workpaper_submitted,
    "workpaper_reviewed": notification_service.notify_workpaper_decision,
    "workpaper_returned": notification_service.notify_workpaper_decision,
}


class _Rejected(Exception):
    """رفض انتقال بعد إعادة فحص الصف المقفل؛ رسالته تُعرض للمستخدم ولا يُحفظ شيء."""


def _locked_workpaper(workpaper):
    """يقفل صف ورقة العمل داخل المعاملة الجارية لإعادة فحص الحالة قبل الحفظ (ع-01)."""
    return Workpaper.objects.select_for_update().get(pk=workpaper.pk)


def _locked_transition(request, workpaper, *, allowed_from, rejected_message, event_code, apply, check=None, **detail):
    """انتقال ذرّي: قفل الصف ← إعادة فحص الحالة ← الحفظ ← حدث التدقيق، في معاملة واحدة.

    فشل كتابة الحدث يتراجع عن الانتقال كله (فشل مغلق، PRD B7/D4). يعيد الورقة المحدَّثة أو يرفع
    _Rejected/ValidationError دون حفظ.
    """
    with transaction.atomic():
        locked = _locked_workpaper(workpaper)
        if _engagement(locked).status not in NON_TERMINAL_ENGAGEMENT_STATUSES:
            # م-26: لا تقديم ولا مراجعة ولا إرجاع ولا استئناف في مهمة مغلقة.
            raise _Rejected(_("مهمة التدقيق مغلقة ولا تقبل أوراق عمل."))
        if locked.status not in allowed_from:
            raise _Rejected(rejected_message)
        if check is not None:
            check(locked)
        old_status = locked.status
        apply(locked)
        detail = {key: value(locked) if callable(value) else value for key, value in detail.items()}
        _save_transition(request, locked, event_code=event_code, from_status=old_status, **detail)
    return locked


def _save_transition(request, workpaper, *, event_code, **detail):
    # الحفظ وحدث التدقيق والتنبيه في معاملة واحدة: فشل أيٌّ منها يسحب الجميع (AGENTS §5)
    with transaction.atomic():
        workpaper.updated_by = request.user
        workpaper.save()
        event = record(
            event_code,
            actor=request.user,
            ip=client_ip(request),
            object_type="Workpaper",
            object_id=workpaper.id,
            engagement_number=_engagement(workpaper).engagement_number,
            from_status=detail.pop("from_status", None),
            to_status=workpaper.status,
            **detail,
        )
        notifier = WORKPAPER_NOTIFIERS.get(event_code)
        if notifier is not None:
            notifier(workpaper, actor=request.user, audit_event=event)


@require_permission("workpaper.execute")
def workpaper_create(request, procedure_pk):
    procedure = get_object_or_404(
        WorkProgramProcedure.objects.select_related("work_program__engagement"),
        pk=procedure_pk,
        is_deleted=False,
    )
    engagement = procedure.work_program.engagement
    if _reject_terminal(request, engagement) or _reject_not_member(request, engagement):
        return redirect(tab_url(engagement.pk, "workpapers"))
    form = WorkpaperForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        workpaper = form.save(commit=False)
        workpaper.procedure = procedure
        workpaper.prepared_by = request.user
        workpaper.created_by = request.user
        workpaper.updated_by = request.user
        try:
            with transaction.atomic():
                workpaper.save()
                record(
                    "workpaper_created",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="Workpaper",
                    object_id=workpaper.id,
                    engagement_number=engagement.engagement_number,
                    procedure_sequence=procedure.sequence,
                    title=workpaper.title_ar,
                )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, _("أُنشئت ورقة العمل كمسودة."))
            return _detail_url(workpaper)
    return render(
        request,
        "workpapers/workpaper_form.html",
        {"form": form, "procedure": procedure, "engagement": engagement},
    )


@require_permission("engagement.view_all")
def workpaper_detail(request, pk):
    workpaper = _get_visible_workpaper(request, pk)
    context = {
        "workpaper": workpaper,
        "engagement": _engagement(workpaper),
        "evidence_files": workpaper.evidence_files.filter(is_deleted=False).select_related("uploaded_by"),
        "evidence_form": EvidenceUploadForm(),
        "max_upload_bytes": MAX_FILE_SIZE_BYTES,
        "review_form": WorkpaperReviewForm(),
        "return_form": WorkpaperReturnForm(),
        "can_review_workpaper": request.user.has_permission("workpaper.review"),
    }
    return render(request, "workpapers/workpaper_detail.html", context)


@require_POST
@require_permission("workpaper.execute")
def evidence_upload(request, pk):
    workpaper = _get_visible_workpaper(request, pk)
    engagement = _engagement(workpaper)
    if _reject_terminal(request, engagement) or _reject_preparer(request, workpaper):
        return _detail_url(workpaper)
    if _reject_not_draft_evidence(request, workpaper):
        return _detail_url(workpaper)
    form = EvidenceUploadForm(request.POST, request.FILES)
    if not form.is_valid():
        messages.error(request, _("\u062a\u0639\u0630\u0651\u0631\u062a \u0642\u0631\u0627\u0621\u0629 \u0645\u0644\u0641 \u0627\u0644\u062f\u0644\u064a\u0644 \u0623\u0648 \u0627\u0644\u0625\u0642\u0631\u0627\u0631 \u0627\u0644\u0625\u0644\u0632\u0627\u0645\u064a."))
        return _detail_url(workpaper)
    try:
        metadata = validate_upload(workpaper, request.FILES["file"], form.cleaned_data["pan_attestation"])
    except ValidationError:
        record(
            "evidence_uploaded",
            actor=request.user,
            ip=client_ip(request),
            object_type="Workpaper",
            object_id=workpaper.id,
            engagement_number=engagement.engagement_number,
            result=AuditEvent.RESULT_FAILED,
            reason="validation_rejected",
        )
        messages.error(request, _("\u0631\u064f\u0641\u0636 \u0631\u0641\u0639 \u0627\u0644\u062f\u0644\u064a\u0644 \u0644\u0645\u062e\u0627\u0644\u0641\u0629 \u0642\u0648\u0627\u0639\u062f \u0627\u0644\u0631\u0641\u0639."))
        return _detail_url(workpaper)
    evidence = EvidenceFile(
        workpaper=workpaper,
        file=request.FILES["file"],
        original_filename=metadata["original_filename"],
        content_type=metadata["content_type"],
        size_bytes=metadata["size_bytes"],
        sha256=metadata["sha256"],
        pan_attestation=True,
        uploaded_by=request.user,
    )
    try:
        with transaction.atomic():
            locked = _locked_workpaper(workpaper)
            if locked.status != Status.DRAFT or locked.is_deleted:
                # م-25: محتوى الورقة المقدَّمة للمراجعة لا يتغيّر تحت يد المراجع.
                raise _Rejected(_("تُرفع الأدلة وتُسحب على مسودة ورقة العمل وحدها؛ بعد التقديم تُعاد للتعديل أولاً."))
            if _engagement(locked).status not in NON_TERMINAL_ENGAGEMENT_STATUSES:
                raise _Rejected(_("مهمة التدقيق مغلقة ولا تقبل أوراق عمل."))
            evidence.save()
            record(
                "evidence_uploaded",
                actor=request.user,
                ip=client_ip(request),
                object_type="EvidenceFile",
                object_id=evidence.id,
                engagement_number=engagement.engagement_number,
                original_filename=evidence.original_filename,
                size_bytes=evidence.size_bytes,
                sha256=evidence.sha256,
            )
    except _Rejected as rejection:
        messages.error(request, str(rejection))
        return _detail_url(workpaper)
    except ValidationError as error:
        _discard_stored_file(evidence)
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(workpaper)
    except Exception:
        # تراجعت المعاملة (ومنها فشل حدث التدقيق): لا يبقى ملف يتيم بلا صف ولا أثر في السجل
        _discard_stored_file(evidence)
        raise
    messages.success(request, _("\u0631\u064f\u0641\u0639 \u0627\u0644\u062f\u0644\u064a\u0644 \u0648\u0633\u064f\u062c\u0650\u0651\u0644\u062a \u0628\u0635\u0645\u062a\u0647."))
    return _detail_url(workpaper)


def _discard_stored_file(evidence):
    """يحذف الملف المحفوظ في التخزين إن كان الحفظ قد كتبه قبل تراجع المعاملة."""
    stored = evidence.file
    if stored and getattr(stored, "_committed", False) and stored.name:
        stored.storage.delete(stored.name)


def _visible_evidence(request, pk, evidence_pk):
    """الدليل المرئي للمستخدم: يُستعمل للتنزيل والمعاينة معاً فلا يتباعد فحص الرؤية بينهما."""
    workpaper = _get_visible_workpaper(request, pk)
    evidence = get_object_or_404(
        workpaper.evidence_files.filter(is_deleted=False),
        pk=evidence_pk,
    )
    return workpaper, evidence


@require_permission("engagement.view_all")
def evidence_download(request, pk, evidence_pk):
    workpaper, evidence = _visible_evidence(request, pk, evidence_pk)
    # تنزيل الدليل حدث تدقيق (كـ`response_attachment_downloaded`): يُسجَّل بعد فحص الرؤية وقبل إعادة الملف،
    # وفشل التسجيل يفشل الإجراء (AGENTS §5)؛ والرفض أو الدليل المسحوب لا يصل إلى هنا فلا يُسجَّل.
    record(
        "evidence_downloaded",
        actor=request.user,
        ip=client_ip(request),
        object_type="EvidenceFile",
        object_id=evidence.id,
        engagement_number=_engagement(workpaper).engagement_number,
        workpaper_id=str(workpaper.id),
        original_filename=evidence.original_filename,
        sha256=evidence.sha256,
    )
    return FileResponse(
        evidence.file.open("rb"),
        as_attachment=True,
        filename=evidence.original_filename,
        content_type=content_type_for(evidence.original_filename),
    )


@require_permission("engagement.view_all")
def evidence_preview(request, pk, evidence_pk):
    """معاينة الدليل داخل النظام: الرؤية نفسها للتنزيل، وحدث تدقيق قبل الإرجاع (فشل التسجيل يفشل الطلب)، والمرفوض لا يُسجَّل."""
    workpaper, evidence = _visible_evidence(request, pk, evidence_pk)
    if not preview_kind(evidence.original_filename, evidence.size_bytes):
        return HttpResponse(status=415)
    record(
        "evidence_previewed",
        actor=request.user,
        ip=client_ip(request),
        object_type="EvidenceFile",
        object_id=evidence.id,
        engagement_number=_engagement(workpaper).engagement_number,
        workpaper_id=str(workpaper.id),
        original_filename=evidence.original_filename,
        sha256=evidence.sha256,
    )
    return preview_response(evidence.file, evidence.original_filename, evidence.size_bytes)


@require_POST
@require_permission("workpaper.execute")
def evidence_withdraw(request, pk, evidence_pk):
    workpaper = _get_visible_workpaper(request, pk)
    evidence = get_object_or_404(
        workpaper.evidence_files.filter(is_deleted=False),
        pk=evidence_pk,
    )
    if _reject_terminal(request, _engagement(workpaper)) or _reject_preparer(request, workpaper):
        return _detail_url(workpaper)
    if _reject_not_draft_evidence(request, workpaper):
        return _detail_url(workpaper)
    try:
        with transaction.atomic():
            locked = _locked_workpaper(workpaper)
            if locked.status != Status.DRAFT or locked.is_deleted or locked.prepared_by_id != request.user.id:
                raise _Rejected(_("تُرفع الأدلة وتُسحب على مسودة ورقة العمل وحدها؛ بعد التقديم تُعاد للتعديل أولاً."))
            if _engagement(locked).status not in NON_TERMINAL_ENGAGEMENT_STATUSES:
                raise _Rejected(_("مهمة التدقيق مغلقة ولا تقبل أوراق عمل."))
            evidence = EvidenceFile.objects.select_for_update().get(pk=evidence.pk)
            evidence.withdraw(request.user)
            record(
                "evidence_withdrawn",
                actor=request.user,
                ip=client_ip(request),
                object_type="EvidenceFile",
                object_id=evidence.id,
                engagement_number=_engagement(workpaper).engagement_number,
                original_filename=evidence.original_filename,
            )
    except _Rejected as rejection:
        messages.error(request, str(rejection))
        return _detail_url(workpaper)
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(workpaper)
    messages.success(request, _("\u0633\u064f\u062d\u0628 \u0627\u0644\u062f\u0644\u064a\u0644 \u0633\u062d\u0628\u064b\u0627 \u0645\u0646\u0637\u0642\u064a\u064b\u0627 \u0645\u0633\u062c\u064e\u0651\u0644\u064b\u0627."))
    return _detail_url(workpaper)


@require_permission("workpaper.execute")
def workpaper_edit(request, pk):
    workpaper = _get_visible_workpaper(request, pk)
    engagement = _engagement(workpaper)
    if _reject_terminal(request, engagement) or _reject_preparer(request, workpaper):
        return _detail_url(workpaper)
    if workpaper.status != Status.DRAFT:
        messages.error(request, _("لا يُعدَّل إلا مسودة ورقة عمل."))
        return _detail_url(workpaper)
    form = WorkpaperForm(request.POST or None, instance=workpaper)
    if request.method == "POST" and form.is_valid():
        workpaper = form.save(commit=False)
        workpaper.updated_by = request.user
        try:
            with transaction.atomic():
                locked = _locked_workpaper(workpaper)
                if locked.status != Status.DRAFT or locked.prepared_by_id != request.user.id or locked.is_deleted:
                    raise _Rejected(_("لا يُعدَّل إلا مسودة ورقة عمل."))
                workpaper.save()
                record(
                    "workpaper_updated",
                    actor=request.user,
                    ip=client_ip(request),
                    object_type="Workpaper",
                    object_id=workpaper.id,
                    engagement_number=engagement.engagement_number,
                )
        except _Rejected as rejection:
            messages.error(request, str(rejection))
            return _detail_url(workpaper)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, _("حُدِّثت ورقة العمل."))
            return _detail_url(workpaper)
    return render(
        request,
        "workpapers/workpaper_form.html",
        {"form": form, "procedure": workpaper.procedure, "engagement": engagement, "workpaper": workpaper},
    )


@require_POST
@require_permission("workpaper.execute")
def workpaper_submit(request, pk):
    workpaper = _get_visible_workpaper(request, pk)
    if _reject_preparer(request, workpaper):
        return _detail_url(workpaper)
    try:
        _locked_transition(
            request,
            workpaper,
            allowed_from={Status.DRAFT},
            rejected_message=_("التقديم للمراجعة من المسودة وحدها."),
            event_code="workpaper_submitted",
            apply=lambda locked: setattr(locked, "status", Status.SUBMITTED_FOR_REVIEW),
        )
    except _Rejected as rejection:
        messages.error(request, str(rejection))
        return _detail_url(workpaper)
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(workpaper)
    messages.success(request, _("قُدِّمت ورقة العمل للمراجعة."))
    return _detail_url(workpaper)


@require_POST
@require_permission("workpaper.review")
def workpaper_review(request, pk):
    workpaper = _get_visible_workpaper(request, pk)
    if _reject_reviewer(request, workpaper):
        return _detail_url(workpaper)
    if workpaper.status != Status.SUBMITTED_FOR_REVIEW:
        messages.error(request, _("لا تُراجَع إلا ورقة عمل مُقدَّمة للمراجعة."))
        return _detail_url(workpaper)
    form = WorkpaperReviewForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("تعذَّرت قراءة ملاحظات المراجعة."))
        return _detail_url(workpaper)

    def _apply_review(locked):
        locked.status = Status.REVIEWED
        locked.reviewed_by = request.user
        locked.review_notes = form.cleaned_data["review_notes"]

    def _check_reviewer(locked):
        if locked.prepared_by_id == request.user.id:
            raise _Rejected(_("لا يستطيع أحد اعتماد عمل أنجزه بنفسه (فصل المهام)."))

    try:
        _locked_transition(
            request,
            workpaper,
            allowed_from={Status.SUBMITTED_FOR_REVIEW},
            rejected_message=_("لا تُراجَع إلا ورقة عمل مُقدَّمة للمراجعة."),
            event_code="workpaper_reviewed",
            apply=_apply_review,
            check=_check_reviewer,
            # م-25: يثبت الحدث قائمة الأدلة التي اعتمدها المراجع (المعرّف والبصمة).
            evidence=lambda locked: [
                {"id": str(evidence.id), "sha256": evidence.sha256}
                for evidence in locked.evidence_files.filter(is_deleted=False).order_by("uploaded_at")
            ],
        )
    except _Rejected as rejection:
        messages.error(request, str(rejection))
        return _detail_url(workpaper)
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(workpaper)
    messages.success(request, _("اعتُمدت ورقة العمل وسُجِّلت المراجعة."), extra_tags="celebrate")
    return _detail_url(workpaper)


@require_POST
@require_permission("workpaper.review")
def workpaper_return(request, pk):
    workpaper = _get_visible_workpaper(request, pk)
    if _reject_reviewer(request, workpaper):
        return _detail_url(workpaper)
    if workpaper.status not in {Status.SUBMITTED_FOR_REVIEW, Status.REVIEWED}:
        messages.error(request, _("تُعاد للتعديل الورقة المُقدَّمة أو المُراجَعة حصراً."))
        return _detail_url(workpaper)
    form = WorkpaperReturnForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("سبب إعادة الورقة للتعديل إلزامي."))
        return _detail_url(workpaper)
    return_reason = form.cleaned_data["return_reason"]

    def _apply_return(locked):
        locked.status = Status.RETURNED_FOR_REVISION
        locked.return_reason = return_reason

    try:
        _locked_transition(
            request,
            workpaper,
            allowed_from={Status.SUBMITTED_FOR_REVIEW, Status.REVIEWED},
            rejected_message=_("تُعاد للتعديل الورقة المُقدَّمة أو المُراجَعة حصراً."),
            event_code="workpaper_returned",
            apply=_apply_return,
            reason=return_reason,
        )
    except _Rejected as rejection:
        messages.error(request, str(rejection))
        return _detail_url(workpaper)
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(workpaper)
    messages.success(request, _("أُعيدت ورقة العمل للتعديل بسبب مُسجَّل."))
    return _detail_url(workpaper)


@require_POST
@require_permission("workpaper.execute")
def workpaper_resume(request, pk):
    workpaper = _get_visible_workpaper(request, pk)
    if _reject_preparer(request, workpaper):
        return _detail_url(workpaper)
    try:
        _locked_transition(
            request,
            workpaper,
            allowed_from={Status.RETURNED_FOR_REVISION},
            rejected_message=_("يُستأنف التعديل من الورقة المعادة للتعديل حصراً."),
            event_code="workpaper_updated",
            apply=lambda locked: setattr(locked, "status", Status.DRAFT),
        )
    except _Rejected as rejection:
        messages.error(request, str(rejection))
        return _detail_url(workpaper)
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(workpaper)
    messages.success(request, _("استُؤنف تعديل ورقة العمل."))
    return _detail_url(workpaper)


@require_POST
@require_permission("workpaper.execute")
def workpaper_archive(request, pk):
    workpaper = _get_visible_workpaper(request, pk)
    if _reject_preparer(request, workpaper):
        return _detail_url(workpaper)
    try:
        with transaction.atomic():
            locked = _locked_workpaper(workpaper)
            if _engagement(locked).status not in NON_TERMINAL_ENGAGEMENT_STATUSES:
                # م-26: لا أرشفة في مهمة مغلقة.
                messages.error(request, _("مهمة التدقيق مغلقة ولا تقبل أوراق عمل."))
                return _detail_url(workpaper)
            locked.archive(request.user)
            record(
                "workpaper_archived",
                actor=request.user,
                ip=client_ip(request),
                object_type="Workpaper",
                object_id=locked.id,
                engagement_number=_engagement(locked).engagement_number,
            )
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(workpaper)
    messages.success(request, _("أُلغيت ورقة العمل إلغاءً منطقياً."))
    return _detail_url(workpaper)
