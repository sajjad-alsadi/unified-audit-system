from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Prefetch
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.core.preview import preview_kind, preview_response
from apps.findings.models import AUDITEE_FINDING_STATUSES, Finding, Status
from apps.findings.views import visible_findings
from apps.notifications import service as notification_service
from apps.responses.evidence import validate_response_attachment
from apps.responses.forms import (
    ManagementResponseForm,
    ResponseAttachmentForm,
    ResponseReviewForm,
)
from apps.responses.models import (
    ManagementResponse,
    ResponseAttachment,
    ReviewDecision,
    decision_allowed_for_stance,
)
from apps.settings_i18n.services import working_deadline
from apps.workpapers.models import NON_TERMINAL_ENGAGEMENT_STATUSES

# المدة الافتراضية لمهلة الرد بأيام العمل (PRD 4.2.1؛ الافتراضية نفسها في الإرسال الرسمي).
DEFAULT_RESPONSE_DAYS = 3


def _record(request, event_code, finding, **detail):
    return record(
        event_code,
        actor=request.user,
        ip=client_ip(request),
        object_type="Finding",
        object_id=finding.id,
        engagement_number=finding.engagement.engagement_number,
        finding_number=finding.finding_number,
        **detail,
    )


def _require_auditee(request):
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    if not request.user.role or request.user.role.code != "auditee":
        raise PermissionDenied
    return None


def _auditee_view(view):
    """بوابة موحّدة: الزائر يُحوَّل للدخول بدل خطأ 500، وغير الـauditee يُمنع 403."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        gate = _require_auditee(request)
        if gate is not None:
            return gate
        return view(request, *args, **kwargs)

    return wrapper


def _auditee_response_url(finding):
    return redirect("responses:auditee_finding_detail", finding.pk)


def _get_auditee_finding(request, finding_pk):
    return get_object_or_404(
        Finding.objects.filter(is_deleted=False),
        pk=finding_pk,
        engagement__is_deleted=False,
        engagement__linked_entity=request.user.entity,
        status__in={Status.SENT_TO_AUDITEE, Status.AWAITING_RESPONSE},
    )


def _get_auditee_visible_finding(request, finding_pk):
    return get_object_or_404(
        Finding.objects.select_related("engagement", "engagement__linked_entity"),
        pk=finding_pk,
        is_deleted=False,
        engagement__is_deleted=False,
        engagement__linked_entity=request.user.entity,
        status__in=AUDITEE_FINDING_STATUSES,
    )


@_auditee_view
def my_findings(request):
    findings = (
        Finding.objects.filter(
            is_deleted=False,
            engagement__is_deleted=False,
            engagement__linked_entity=request.user.entity,
            status__in=AUDITEE_FINDING_STATUSES,
        )
        .select_related("engagement")
        .prefetch_related(
            Prefetch(
                "management_responses",
                queryset=ManagementResponse.objects.filter(is_deleted=False).order_by("-version"),
            )
        )
    )
    return render(request, "responses/my_findings.html", {"findings": findings})


@_auditee_view
def auditee_finding_detail(request, finding_pk):
    finding = _get_auditee_visible_finding(request, finding_pk)
    engagement = finding.engagement
    # ن-21: ما تعرضه قائمة «ملاحظاتي» يُفتح للاطلاع؛ إغلاق المهمة يوقف أفعال الرد فقط (PRD 4.2، س4.16).
    writable = engagement.status in NON_TERMINAL_ENGAGEMENT_STATUSES
    responses_list = finding.management_responses.filter(is_deleted=False).order_by("version")
    pending_response = finding.management_responses.filter(
        is_deleted=False, review_decision__isnull=True
    ).order_by("-version").first()
    can_respond = (
        writable and finding.status == Status.AWAITING_RESPONSE and pending_response is None
    )
    can_open_window = writable and finding.status == Status.SENT_TO_AUDITEE
    can_cancel = (
        writable
        and pending_response is not None
        and pending_response.submitted_by_id == request.user.id
        and finding.status in {Status.AWAITING_RESPONSE, Status.RESPONDED}
        and (
            finding.response_deadline is None
            or finding.response_deadline > timezone.now()
        )
    )
    return render(
        request,
        "responses/auditee_finding_detail.html",
        {
            "finding": finding,
            "engagement": engagement,
            "responses_list": responses_list,
            "pending_response": pending_response,
            "response_form": ManagementResponseForm(),
            "can_respond": can_respond,
            "can_open_window": can_open_window,
            "can_cancel": can_cancel,
        },
    )


def _reject_terminal_engagement(request, engagement):
    if engagement.status not in NON_TERMINAL_ENGAGEMENT_STATUSES:
        messages.error(request, _("مهمة التدقيق مغلقة ولا تُقبل ملاحظات أو ردود."))
        return True
    return False


def _locked_finding(finding):
    """يعيد نسخة الملاحظة مقفلة صفّياً داخل معاملة جارية لإعادة فحص الحالة قبل الحفظ."""
    return Finding.objects.select_for_update().get(pk=finding.pk)


@_auditee_view
@require_POST
def response_window_open(request, finding_pk):
    finding = _get_auditee_finding(request, finding_pk)
    engagement = finding.engagement
    if _reject_terminal_engagement(request, engagement):
        return _auditee_response_url(finding)
    with transaction.atomic():
        finding = _locked_finding(finding)
        if finding.status != Status.SENT_TO_AUDITEE:
            messages.info(request, _("النافذة مفتوحة أصلاً أو انتقلت الملاحظة إلى حالة أخرى."))
            return _auditee_response_url(finding)
        old_status = finding.status
        finding.status = Status.AWAITING_RESPONSE
        finding.save()
        _record(
            request,
            "response_window_opened",
            finding,
            from_status=old_status,
            to_status=finding.status,
        )
    messages.success(request, _("فُتحت نافذة الرد وبدأ احتساب المهلة."))
    return _auditee_response_url(finding)


@_auditee_view
def response_create(request, finding_pk):
    finding = _get_auditee_finding(request, finding_pk)
    engagement = finding.engagement
    if _reject_terminal_engagement(request, engagement):
        return _auditee_response_url(finding)
    if request.method == "POST" and finding.status == Status.SENT_TO_AUDITEE:
        messages.error(request, _("لا يُقدَّم الرد قبل الانتقال إلى حالة «بانتظار الرد»."))
        return _auditee_response_url(finding)
    form = ManagementResponseForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            finding = _locked_finding(finding)
            if finding.status == Status.SENT_TO_AUDITEE:
                messages.error(request, _("لا يُقدَّم الرد قبل الانتقال إلى حالة «بانتظار الرد».",))
                return _auditee_response_url(finding)
            if finding.status != Status.AWAITING_RESPONSE:
                messages.error(request, _("قُدِّم رد آخر للتوّ؛ لا تُقدَّم نسخة جديدة إلا بعد طلب استيضاح."))
                return _auditee_response_url(finding)
            response = form.save(commit=False)
            response.finding = finding
            response.submitted_by = request.user
            response.response_deadline = finding.response_deadline or timezone.now()
            response.deadline_reason = finding.response_deadline_reason or ""
            try:
                response.save()
            except ValidationError as error:
                form.add_error(None, error)
            else:
                old_status = finding.status
                finding.status = Status.RESPONDED
                finding.save()
                _record(
                    request,
                    "response_submitted",
                    finding,
                    from_status=old_status,
                    response_id=str(response.id),
                    version=response.version,
                    stance=response.stance,
                )
        if form.errors:
            return render(
                request,
                "responses/response_form.html",
                {"form": form, "finding": finding, "engagement": engagement},
            )
        messages.success(
            request,
            _("قُدِّم رد الإدارة بنسخة مرقمة غير قابلة للتعديل مع لقطة المهلة الفعلية."),
        )
        if request.user.role and request.user.role.code == "auditee":
            return _auditee_response_url(finding)
        return redirect("findings:finding_detail", finding.pk)
    return render(
        request,
        "responses/response_form.html",
        {"form": form, "finding": finding, "engagement": engagement},
    )


@_auditee_view
@require_POST
def response_cancel(request, pk):
    response = _get_reviewable_response(request, pk)
    finding = response.finding
    if response.submitted_by_id != request.user.id:
        raise PermissionDenied
    if _reject_terminal_engagement(request, finding.engagement):
        return _auditee_response_url(finding)
    try:
        with transaction.atomic():
            response = get_object_or_404(ManagementResponse.objects.select_for_update(), pk=response.pk)
            finding = _locked_finding(finding)
            if response.review_decision is not None:
                messages.error(request, _("لا يُلغى الرد بعد تسجيل قرار مراجعته."))
                return _auditee_response_url(finding)
            if finding.status not in {Status.AWAITING_RESPONSE, Status.RESPONDED}:
                messages.error(request, _("لا يُلغى الرد إلا في نافذة الرد قبل مراجعة المدقق."))
                return _auditee_response_url(finding)
            if finding.response_deadline is not None and finding.response_deadline <= timezone.now():
                messages.error(request, _("انقضت مهلة الرد ولا يُلغى الرد بعدها."))
                return _auditee_response_url(finding)
            version = response.version
            old_status = finding.status
            response.cancel(request.user)
            if finding.status == Status.RESPONDED:
                finding.status = Status.AWAITING_RESPONSE
                finding.save()
            _record(
                request,
                "response_deleted",
                finding,
                response_id=str(response.id),
                version=version,
                from_status=old_status,
                to_status=finding.status,
            )
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _auditee_response_url(finding)
    messages.success(
        request,
        _("أُلغي رد الإدارة إلغاءً منطقياً مسجَّلاً في السجل دون حذف النسخة."),
    )
    return _auditee_response_url(finding)


@require_POST
@require_permission("finding.approve")
def response_review(request, pk):
    response = get_object_or_404(
        ManagementResponse.objects.select_related("finding", "finding__engagement"),
        pk=pk,
        is_deleted=False,
    )
    finding = response.finding
    get_object_or_404(visible_findings(request.user), pk=finding.pk)
    engagement = finding.engagement
    if _reject_terminal_engagement(request, engagement):
        return redirect("findings:finding_detail", finding.pk)
    form = ResponseReviewForm(request.POST, stance=response.stance)
    if not form.is_valid():
        messages.error(request, "; ".join(form.non_field_errors() or [str(form.errors)]))
        return redirect("findings:finding_detail", finding.pk)
    decision = form.cleaned_data["decision"]
    comment = form.cleaned_data["comment"]
    try:
        with transaction.atomic():
            response = get_object_or_404(ManagementResponse.objects.select_for_update(), pk=response.pk)
            finding = _locked_finding(finding)
            if finding.status != Status.RESPONDED:
                messages.error(request, _("تُراجَع الردود على الملاحظة في حالة «تم الرد» وحدها."))
                return redirect("findings:finding_detail", finding.pk)
            if response.review_decision is not None:
                messages.error(request, _("سجل المراجعة يُكتب مرة واحدة ولا يُعَدَّل."))
                return redirect("findings:finding_detail", finding.pk)
            if not decision_allowed_for_stance(response.stance, decision):
                messages.error(request, _("قرار المراجعة لا يتوافق مع موقف عميل التدقيق من الملاحظة."))
                return redirect("findings:finding_detail", finding.pk)
            old_status = finding.status
            celebrate = False
            deadline_detail = {}
            response.record_review(request.user, decision, comment)
            if decision == ReviewDecision.ACCEPTED:
                finding.status = Status.IN_TREATMENT
                event_code = "response_accepted"
                message = _("قُبل رد الإدارة وانتقلت الملاحظة إلى «قيد المعالجة».")
            elif decision == ReviewDecision.CLARIFICATION_REQUESTED:
                finding.status = Status.AWAITING_RESPONSE
                # م-15: طلب الاستيضاح يفتح نسخة رد جديدة بمهلة جديدة (المدة الافتراضية) لا بالمهلة المنقضية.
                previous_deadline = finding.response_deadline
                finding.response_deadline = working_deadline(timezone.now(), DEFAULT_RESPONSE_DAYS)
                deadline_detail = {
                    "old_deadline": previous_deadline.isoformat() if previous_deadline else None,
                    "new_deadline": finding.response_deadline.isoformat(),
                }
                event_code = "response_clarification_requested"
                message = _("طُلب استيضاح الرد وعادت الملاحظة إلى «بانتظار الرد» مع فتح نسخة جديدة.")
            else:
                finding.status = Status.CLOSED
                event_code = "response_objection_kept"
                message = _("أُبقيت الملاحظة مع تسجيل اعتراض الكيان وأُغلقت.")
                celebrate = True
            finding.save()
            event = _record(
                request,
                event_code,
                finding,
                from_status=old_status,
                response_id=str(response.id),
                version=response.version,
                comment=comment,
                **deadline_detail,
            )
            notification_service.notify_response_decision(finding, actor=request.user, audit_event=event)
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return redirect("findings:finding_detail", finding.pk)
    messages.success(request, message, extra_tags="celebrate" if celebrate else "")
    return redirect("findings:finding_detail", finding.pk)


def _can_manage_response(user, response):
    return (
        user.role
        and user.role.code == "auditee"
        and user.entity_id == response.finding.engagement.linked_entity_id
    )


def _get_reviewable_response(request, pk):
    response = get_object_or_404(
        ManagementResponse.objects.select_related(
            "finding", "finding__engagement"
        ),
        pk=pk,
        is_deleted=False,
    )
    if not _can_manage_response(request.user, response):
        raise PermissionDenied
    return response


@login_required
def response_detail(request, pk):
    response = get_object_or_404(
        ManagementResponse.objects.select_related(
            "finding", "finding__engagement", "submitted_by", "reviewed_by"
        ),
        pk=pk,
        is_deleted=False,
    )
    finding = response.finding
    can_manage = _can_manage_response(request.user, response)
    if not can_manage:
        get_object_or_404(visible_findings(request.user), pk=finding.pk)
    return render(
        request,
        "responses/response_detail.html",
        {
            "response": response,
            "finding": finding,
            "engagement": finding.engagement,
            "attachments": response.attachments.filter(is_deleted=False).select_related("uploaded_by"),
            "attachment_form": ResponseAttachmentForm(),
            "can_manage": (
                can_manage
                and response.review_decision is None
                and response.submitted_by_id == request.user.id
                and not (finding.response_deadline and finding.response_deadline <= timezone.now())
            ),
        },
    )


def _reject_deadline_passed(request, finding):
    """ن-20: لا تتغيّر مرفقات الرد بعد انقضاء مهلته، اتساقاً مع منع إلغاء الرد بعدها."""
    if finding.response_deadline is not None and finding.response_deadline <= timezone.now():
        messages.error(request, _("انقضت مهلة الرد ولا تُعدَّل مرفقاته بعدها."))
        return True
    return False


def _discard_stored_file(attachment):
    name = attachment.file.name if attachment.file else ""
    if name and getattr(attachment.file, "_committed", False):
        attachment.file.storage.delete(name)


@_auditee_view
@require_POST
def attachment_upload(request, response_pk):
    response = _get_reviewable_response(request, response_pk)
    finding = response.finding
    if response.submitted_by_id != request.user.id:
        # ن-20: مرفقات النسخة جزء من الرد؛ يديرها مقدّمه وحده لا زملاؤه في الجهة.
        raise PermissionDenied
    if _reject_terminal_engagement(request, finding.engagement):
        return redirect("responses:response_detail", response.pk)
    if _reject_deadline_passed(request, finding):
        return redirect("responses:response_detail", response.pk)
    if response.review_decision is not None:
        messages.error(request, _("لا يُرفَق دليل على نسخة رد سُجّل قرار مراجعتها؛ ارفع الأدلة على النسخة الجديدة."))
        return redirect("responses:response_detail", response.pk)
    if finding.status not in {Status.AWAITING_RESPONSE, Status.RESPONDED}:
        messages.error(request, _("تُرفق الأدلة على الرد قبل تسجيل قرار المراجعة وحده."))
        return redirect("responses:response_detail", response.pk)
    form = ResponseAttachmentForm(request.POST, request.FILES)
    if not form.is_valid():
        if "pan_attestation" in form.errors:
            messages.error(request, _("يجب الإقرار بخلو الملف من أرقام البطاقات الكاملة قبل الرفع."))
        else:
            messages.error(request, _("يرجى اختيار ملف دليل صالح للرفع."))
        return redirect("responses:response_detail", response.pk)
    uploaded_file = form.cleaned_data["file"]
    try:
        metadata = validate_response_attachment(uploaded_file)
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))
        return redirect("responses:response_detail", response.pk)
    attachment = ResponseAttachment(
        file=uploaded_file,
        uploaded_by=request.user,
        **metadata,
    )
    try:
        with transaction.atomic():
            response = ManagementResponse.objects.select_for_update().get(pk=response.pk)
            finding = _locked_finding(finding)
            if response.is_deleted or response.review_decision is not None:
                messages.error(request, _("لا يُرفَق دليل على نسخة رد سُجّل قرار مراجعتها؛ ارفع الأدلة على النسخة الجديدة."))
                return redirect("responses:response_detail", response.pk)
            if finding.status not in {Status.AWAITING_RESPONSE, Status.RESPONDED}:
                messages.error(request, _("تُرفق الأدلة على الرد قبل تسجيل قرار المراجعة وحده."))
                return redirect("responses:response_detail", response.pk)
            if _reject_deadline_passed(request, finding):
                return redirect("responses:response_detail", response.pk)
            attachment.response = response
            attachment.save()
            record(
                "response_attachment_uploaded",
                actor=request.user,
                ip=client_ip(request),
                object_type="ResponseAttachment",
                object_id=attachment.id,
                engagement_number=finding.engagement.engagement_number,
                finding_number=finding.finding_number,
                response_id=str(response.id),
                version=response.version,
                original_name=attachment.original_name,
                size_bytes=attachment.size_bytes,
                sha256=attachment.sha256,
            )
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return redirect("responses:response_detail", response.pk)
    except Exception:
        # تراجعت المعاملة؛ يُحذف الملف المخزَّن حتى لا يبقى دليل يتيم بلا سجل ولا أثر تدقيق.
        _discard_stored_file(attachment)
        raise
    messages.success(request, _("رُفع دليل المعالجة ببصمة SHA-256 ومسار غير قابل للتخمين."))
    return redirect("responses:response_detail", response.pk)


@_auditee_view
@require_POST
def attachment_delete(request, pk):
    attachment = get_object_or_404(
        ResponseAttachment.objects.select_related(
            "response", "response__finding", "response__finding__engagement"
        ),
        pk=pk,
        is_deleted=False,
    )
    response = attachment.response
    if not _can_manage_response(request.user, response) or response.submitted_by_id != request.user.id:
        raise PermissionDenied
    finding = response.finding
    if _reject_terminal_engagement(request, finding.engagement):
        return redirect("responses:response_detail", response.pk)
    if _reject_deadline_passed(request, finding):
        return redirect("responses:response_detail", response.pk)
    if response.review_decision is not None:
        messages.error(request, _("لا يُلغى مرفق بعد تسجيل قرار مراجعة الرد."))
        return redirect("responses:response_detail", response.pk)
    try:
        with transaction.atomic():
            response = ManagementResponse.objects.select_for_update().get(pk=response.pk)
            if response.review_decision is not None:
                messages.error(request, _("لا يُلغى مرفق بعد تسجيل قرار مراجعة الرد."))
                return redirect("responses:response_detail", response.pk)
            finding = _locked_finding(finding)
            if _reject_deadline_passed(request, finding):
                return redirect("responses:response_detail", response.pk)
            attachment = ResponseAttachment.objects.select_for_update().get(pk=attachment.pk)
            attachment.archive(request.user)
            record(
                "response_attachment_deleted",
                actor=request.user,
                ip=client_ip(request),
                object_type="ResponseAttachment",
                object_id=attachment.id,
                engagement_number=finding.engagement.engagement_number,
                finding_number=finding.finding_number,
                response_id=str(response.id),
                original_name=attachment.original_name,
            )
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return redirect("responses:response_detail", response.pk)
    messages.success(request, _("أُلغي المرفق إلغاءً منطقياً مسجَّلاً في السجل."))
    return redirect("responses:response_detail", response.pk)


def _visible_attachment(request, pk):
    """المرفق المرئي للمستخدم: يُستعمل للتنزيل والمعاينة معاً فلا يتباعد فحص الرؤية (وعزل auditee) بينهما."""
    attachment = get_object_or_404(
        ResponseAttachment.objects.select_related(
            "response",
            "response__finding",
            "response__finding__engagement",
            "response__finding__engagement__linked_entity",
        ),
        pk=pk,
        is_deleted=False,
    )
    response = attachment.response
    finding = response.finding
    if not _can_manage_response(request.user, response):
        if not visible_findings(request.user).filter(pk=finding.pk).exists():
            raise PermissionDenied
    return attachment, response, finding


@login_required
def attachment_preview(request, pk):
    """معاينة مرفق الرد داخل النظام: الرؤية نفسها للتنزيل، وحدث تدقيق قبل الإرجاع (فشل التسجيل يفشل الطلب)."""
    attachment, response, finding = _visible_attachment(request, pk)
    if not preview_kind(attachment.original_name, attachment.size_bytes):
        return HttpResponse(status=415)
    record(
        "response_attachment_previewed",
        actor=request.user,
        ip=client_ip(request),
        object_type="ResponseAttachment",
        object_id=attachment.id,
        engagement_number=finding.engagement.engagement_number,
        finding_number=finding.finding_number,
        response_id=str(response.id),
        original_name=attachment.original_name,
        sha256=attachment.sha256,
    )
    return preview_response(attachment.file, attachment.original_name, attachment.size_bytes)


@login_required
def attachment_download(request, pk):
    attachment, response, finding = _visible_attachment(request, pk)
    record(
        "response_attachment_downloaded",
        actor=request.user,
        ip=client_ip(request),
        object_type="ResponseAttachment",
        object_id=attachment.id,
        engagement_number=finding.engagement.engagement_number,
        finding_number=finding.finding_number,
        response_id=str(response.id),
        original_name=attachment.original_name,
        sha256=attachment.sha256,
    )
    return FileResponse(
        attachment.file.open("rb"),
        as_attachment=True,
        filename=attachment.original_name,
    )
