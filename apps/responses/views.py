from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.findings.models import Finding
from apps.findings.models import Status
from apps.findings.views import visible_findings
from apps.responses.forms import ManagementResponseForm
from apps.responses.forms import ResponseReviewForm
from apps.responses.models import ManagementResponse
from apps.responses.models import ReviewDecision
from apps.workpapers.models import NON_TERMINAL_ENGAGEMENT_STATUSES


def _record(request, event_code, finding, **detail):
    record(
        event_code,
        actor=request.user,
        ip=client_ip(request),
        object_type="Finding",
        object_id=finding.id,
        engagement_number=finding.engagement.engagement_number,
        finding_number=finding.finding_number,
        **detail,
    )


def _get_auditee_finding(request, finding_pk):
    if not request.user.role or request.user.role.code != "auditee":
        raise PermissionDenied
    return get_object_or_404(
        Finding.objects.filter(is_deleted=False),
        pk=finding_pk,
        engagement__is_deleted=False,
        engagement__linked_entity=request.user.entity,
        status__in={Status.SENT_TO_AUDITEE, Status.AWAITING_RESPONSE},
    )


def _reject_terminal_engagement(request, engagement):
    if engagement.status not in NON_TERMINAL_ENGAGEMENT_STATUSES:
        messages.error(request, _("مهمة التدقيق مغلقة ولا تُقبل ملاحظات أو ردود."))
        return True
    return False


def response_create(request, finding_pk):
    finding = _get_auditee_finding(request, finding_pk)
    engagement = finding.engagement
    if _reject_terminal_engagement(request, engagement):
        return redirect("findings:finding_detail", finding.pk)
    if request.method == "POST" and finding.status == Status.SENT_TO_AUDITEE:
        messages.error(request, _("لا يُقدَّم الرد قبل الانتقال إلى حالة «بانتظار الرد» (§2.4)."))
        return redirect("findings:finding_detail", finding.pk)
    if request.method == "GET" and finding.status == Status.SENT_TO_AUDITEE:
        finding.status = Status.AWAITING_RESPONSE
        finding.save()
    form = ManagementResponseForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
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
            messages.success(
                request,
                _("قُدِّم رد الإدارة بنسخة مرقمة غير قابلة للتعديل مع لقطة المهلة الفعلية (§2.1 و§2.4)."),
            )
            return redirect("findings:finding_detail", finding.pk)
    return render(
        request,
        "responses/response_form.html",
        {"form": form, "finding": finding, "engagement": engagement},
    )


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
    if finding.status != Status.RESPONDED:
        messages.error(request, _("تُراجَع الردود على الملاحظة في حالة «تم الرد» وحدها (§2.4)."))
        return redirect("findings:finding_detail", finding.pk)
    if response.review_decision is not None:
        messages.error(request, _("سجل المراجعة يُكتب مرة واحدة ولا يُعَدَّل (4.2.1-5)."))
        return redirect("findings:finding_detail", finding.pk)
    form = ResponseReviewForm(request.POST)
    if not form.is_valid():
        messages.error(request, "; ".join(form.non_field_errors() or [str(form.errors)]))
        return redirect("findings:finding_detail", finding.pk)
    decision = form.cleaned_data["decision"]
    comment = form.cleaned_data["comment"]
    old_status = finding.status
    try:
        response.record_review(request.user, decision, comment)
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return redirect("findings:finding_detail", finding.pk)
    if decision == ReviewDecision.ACCEPTED:
        finding.status = Status.IN_TREATMENT
        event_code = "response_accepted"
        message = _("قُبل رد الإدارة وانتقلت الملاحظة إلى «قيد المعالجة» (§2.4).")
    elif decision == ReviewDecision.CLARIFICATION_REQUESTED:
        finding.status = Status.AWAITING_RESPONSE
        event_code = "response_clarification_requested"
        message = _("طُلب استيضاح الرد وعادت الملاحظة إلى «بانتظار الرد» مع فتح نسخة جديدة (§2.4).")
    else:
        finding.status = Status.CLOSED
        event_code = "response_objection_kept"
        message = _("أُبقيت الملاحظة مع تسجيل اعتراض الكيان وأُغلقت (§2.4).")
    finding.save()
    _record(
        request,
        event_code,
        finding,
        from_status=old_status,
        response_id=str(response.id),
        version=response.version,
        comment=comment,
    )
    messages.success(request, message)
    return redirect("findings:finding_detail", finding.pk)
