from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.middleware import client_ip
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.engagements.models import Engagement
from apps.findings.forms import FindingForm
from apps.findings.forms import FindingMaterialityForm
from apps.findings.forms import FindingReturnForm
from apps.findings.forms import RecommendationForm
from apps.findings.forms import ToleranceBreachForm
from apps.findings.models import MATERIAL_SEVERITIES
from apps.findings.models import NON_TERMINAL_ENGAGEMENT_STATUSES
from apps.findings.models import Finding
from apps.findings.models import Recommendation
from apps.findings.models import Status
from apps.workpapers.models import Workpaper


def visible_findings(user):
    role = user.role.code if user.role else ""
    filters = Q(is_deleted=False) & Q(engagement__is_deleted=False)
    if role == "head":
        return Finding.objects.filter(filters)
    if role == "supervisor":
        return Finding.objects.filter(
            filters
            & (
                Q(engagement__division=user.division)
                | Q(engagement__members__user=user)
            )
        ).distinct()
    if role in {"auditor", "viewer"}:
        return Finding.objects.filter(filters)
    return Finding.objects.none()


def _get_visible_finding(request, pk):
    return get_object_or_404(
        visible_findings(request.user).select_related(
            "engagement", "prepared_by", "approved_by", "workpaper"
        ),
        pk=pk,
    )


def _can_write(user, engagement):
    role = user.role.code if user.role else ""
    if role == "head":
        return True
    if role == "supervisor":
        return (
            engagement.division == user.division
            or engagement.members.filter(user=user).exists()
        )
    if role == "auditor":
        return engagement.members.filter(user=user).exists()
    return False


def _detail_url(finding):
    return redirect("findings:finding_detail", finding.pk)


def _reject_no_write(request, engagement):
    if not _can_write(request.user, engagement):
        messages.error(request, _("كتابة الملاحظات والتوصيات لفريق المهمة المُسند ضمن نطاقه حصراً (§9.3)."))
        return True
    return False


def _reject_terminal(request, engagement):
    if engagement.status not in NON_TERMINAL_ENGAGEMENT_STATUSES:
        messages.error(request, _("مهمة التدقيق مغلقة ولا تقبل ملاحظات."))
        return True
    return False


def _reject_writer(request, finding):
    if finding.prepared_by_id == request.user.id:
        messages.error(request, _("لا يستطيع أحد اعتماد عمل أنجزه بنفسه (فصل المهام §9.3)."))
        return True
    return False


def _reject_not_preparer(request, finding):
    if finding.prepared_by_id != request.user.id:
        messages.error(request, _("إدارة الملاحظة يفعلها كاتبها وحده."))
        return True
    return False


def _reject_draft(request, finding, message):
    if finding.is_deleted or finding.status != Status.DRAFT:
        messages.error(request, message)
        return True
    return False


def _get_editable_recommendation(request, finding, recommendation_pk):
    return get_object_or_404(
        finding.recommendations.filter(is_deleted=False),
        pk=recommendation_pk,
    )


def _limit_workpaper_choices(form, engagement):
    form.fields["workpaper"].queryset = Workpaper.objects.filter(
        procedure__work_program__engagement=engagement,
        is_deleted=False,
    )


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


def _save_transition(request, finding, *, event_code, **detail):
    finding.save()
    record(
        event_code,
        actor=request.user,
        ip=client_ip(request),
        object_type="Finding",
        object_id=finding.id,
        engagement_number=finding.engagement.engagement_number,
        finding_number=finding.finding_number,
        from_status=detail.pop("from_status", None),
        to_status=finding.status,
        **detail,
    )


@require_permission("finding.write")
def finding_create(request, engagement_pk):
    engagement = get_object_or_404(Engagement, pk=engagement_pk, is_deleted=False)
    if _reject_terminal(request, engagement) or _reject_no_write(request, engagement):
        return redirect("engagements:engagement_detail", engagement.pk)
    form = FindingForm(request.POST or None)
    _limit_workpaper_choices(form, engagement)
    if request.method == "POST" and form.is_valid():
        finding = form.save(commit=False)
        finding.engagement = engagement
        finding.prepared_by = request.user
        try:
            finding.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            _record(request, "finding_created", finding, title=finding.title_ar)
            messages.success(request, _("أُنشئت الملاحظة كمسودة."))
            return _detail_url(finding)
    return render(
        request,
        "findings/finding_form.html",
        {"form": form, "engagement": engagement},
    )


@require_permission("engagement.view_all")
def finding_detail(request, pk):
    finding = _get_visible_finding(request, pk)
    context = {
        "finding": finding,
        "engagement": finding.engagement,
        "recommendations": finding.recommendations.filter(is_deleted=False),
        "return_form": FindingReturnForm(),
        "recommendation_form": RecommendationForm(),
        "materiality_form": FindingMaterialityForm(),
        "tolerance_form": ToleranceBreachForm(),
        "can_write_finding": _can_write(request.user, finding.engagement),
        "can_approve_finding": request.user.has_permission("finding.approve"),
        "can_override_finding": request.user.has_permission("tolerance.approve"),
    }
    return render(request, "findings/finding_detail.html", context)


@require_permission("finding.write")
def finding_edit(request, pk):
    finding = _get_visible_finding(request, pk)
    engagement = finding.engagement
    if _reject_terminal(request, engagement) or _reject_not_preparer(request, finding):
        return _detail_url(finding)
    if _reject_draft(request, finding, _("لا يُعدَّل إلا مسودة ملاحظة؛ بعد الاعتماد تُدار بالإعادة للتعديل (ف4).")):
        return _detail_url(finding)
    form = FindingForm(request.POST or None, instance=finding)
    _limit_workpaper_choices(form, engagement)
    if request.method == "POST" and form.is_valid():
        finding = form.save(commit=False)
        try:
            finding.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            _record(request, "finding_updated", finding)
            messages.success(request, _("حُدِّثت الملاحظة."))
            return _detail_url(finding)
    return render(
        request,
        "findings/finding_form.html",
        {"form": form, "engagement": engagement, "finding": finding},
    )


@require_POST
@require_permission("finding.write")
def finding_submit(request, pk):
    finding = _get_visible_finding(request, pk)
    if _reject_not_preparer(request, finding):
        return _detail_url(finding)
    if _reject_draft(request, finding, _("التقديم للاعتماد من المسودة وحدها.")):
        return _detail_url(finding)
    _record(request, "finding_submitted", finding)
    messages.success(request, _("قُدِّمت الملاحظة للاعتماد."))
    return _detail_url(finding)


@require_POST
@require_permission("finding.approve")
def finding_approve(request, pk):
    finding = _get_visible_finding(request, pk)
    if _reject_writer(request, finding):
        return _detail_url(finding)
    if finding.is_deleted or finding.status != Status.DRAFT:
        messages.error(request, _("الاعتماد من المسودة وحدها."))
        return _detail_url(finding)
    old_status = finding.status
    finding.status = Status.APPROVED
    finding.approved_by = request.user
    finding.approved_at = timezone.now()
    try:
        _save_transition(request, finding, event_code="finding_approved", from_status=old_status)
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(finding)
    messages.success(request, _("اعتُمدت الملاحظة من ذي finding.approve غير الكاتب (فصل المهام §9.3)."))
    return _detail_url(finding)


@require_POST
@require_permission("finding.approve")
def finding_return(request, pk):
    finding = _get_visible_finding(request, pk)
    if _reject_writer(request, finding):
        return _detail_url(finding)
    if finding.is_deleted or finding.status != Status.APPROVED:
        messages.error(request, _("تُعاد للتعديل الملاحظة المعتمدة حصراً."))
        return _detail_url(finding)
    form = FindingReturnForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("سبب إعادة الملاحظة للتعديل إلزامي (نمط §9.6)."))
        return _detail_url(finding)
    old_status = finding.status
    finding.status = Status.DRAFT
    finding.return_reason = form.cleaned_data["return_reason"]
    try:
        _save_transition(
            request,
            finding,
            event_code="finding_returned",
            from_status=old_status,
            reason=finding.return_reason,
        )
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(finding)
    messages.success(request, _("أُعيدت الملاحظة للتعديل بسبب مُسجَّل."))
    return _detail_url(finding)


@require_POST
@require_permission("finding.write")
def finding_archive(request, pk):
    finding = _get_visible_finding(request, pk)
    try:
        finding.archive(request.user)
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(finding)
    _record(request, "finding_archived", finding)
    messages.success(request, _("أُلغيت الملاحظة إلغاءً منطقياً من الكاتب في المسودة."))
    return _detail_url(finding)


@require_POST
@require_permission("finding.write")
def recommendation_create(request, pk):
    finding = _get_visible_finding(request, pk)
    if _reject_terminal(request, finding.engagement) or _reject_not_preparer(request, finding):
        return _detail_url(finding)
    if _reject_draft(request, finding, _("لا تُضاف توصيات إلا في مسودة ملاحظة.")):
        return _detail_url(finding)
    form = RecommendationForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("عنوان التوصية ونصها العربي إلزاميان."))
        return _detail_url(finding)
    recommendation = form.save(commit=False)
    recommendation.finding = finding
    try:
        recommendation.save()
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(finding)
    record(
        "recommendation_created",
        actor=request.user,
        ip=client_ip(request),
        object_type="Recommendation",
        object_id=recommendation.id,
        engagement_number=finding.engagement.engagement_number,
        finding_number=finding.finding_number,
        title=recommendation.title_ar,
    )
    messages.success(request, _("أُضيفت التوصية إلى الملاحظة."))
    return _detail_url(finding)


@require_permission("finding.write")
def recommendation_edit(request, pk, recommendation_pk):
    finding = _get_visible_finding(request, pk)
    recommendation = _get_editable_recommendation(request, finding, recommendation_pk)
    if _reject_not_preparer(request, finding):
        return _detail_url(finding)
    if _reject_draft(request, finding, _("لا تُعدَّل توصيات إلا في مسودة ملاحظة.")):
        return _detail_url(finding)
    form = RecommendationForm(request.POST or None, instance=recommendation)
    if request.method == "POST" and form.is_valid():
        recommendation = form.save(commit=False)
        try:
            recommendation.save()
        except ValidationError as error:
            form.add_error(None, error)
        else:
            record(
                "recommendation_updated",
                actor=request.user,
                ip=client_ip(request),
                object_type="Recommendation",
                object_id=recommendation.id,
                engagement_number=finding.engagement.engagement_number,
                finding_number=finding.finding_number,
                title=recommendation.title_ar,
            )
            messages.success(request, _("حُدِّثت التوصية."))
            return _detail_url(finding)
    return render(
        request,
        "findings/recommendation_form.html",
        {"form": form, "finding": finding, "recommendation": recommendation},
    )


@require_POST
@require_permission("finding.write")
def recommendation_archive(request, pk, recommendation_pk):
    finding = _get_visible_finding(request, pk)
    recommendation = _get_editable_recommendation(request, finding, recommendation_pk)
    try:
        recommendation.archive(request.user)
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(finding)
    record(
        "recommendation_archived",
        actor=request.user,
        ip=client_ip(request),
        object_type="Recommendation",
        object_id=recommendation.id,
        engagement_number=finding.engagement.engagement_number,
        finding_number=finding.finding_number,
        title=recommendation.title_ar,
    )
    messages.success(request, _("أُلغيت التوصية إلغاءً منطقياً من كاتب الملاحظة في المسودة."))
    return _detail_url(finding)


@require_POST
@require_permission("tolerance.approve")
def finding_materiality(request, pk):
    finding = _get_visible_finding(request, pk)
    if finding.severity in MATERIAL_SEVERITIES:
        messages.error(request, _("الجوهرية تلقائية لدرجتي «حرج» و«عالٍ» (D20)."))
        return _detail_url(finding)
    form = FindingMaterialityForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("سبب وسم الجوهرية اليدوي إلزامي مسجَّل (D20)."))
        return _detail_url(finding)
    material = form.cleaned_data["is_material"]
    reason = form.cleaned_data["materiality_override_reason"].strip()
    if material and not reason:
        messages.error(request, _("سبب وسم الجوهرية اليدوي إلزامي مسجَّل (D20)."))
        return _detail_url(finding)
    finding.is_material = material
    finding.materiality_override_reason = reason if material else ""
    finding.materiality_overridden_by = request.user if material else None
    finding.materiality_overridden_at = timezone.now() if material else None
    try:
        finding.save()
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(finding)
    record(
        "finding_materiality_overridden",
        actor=request.user,
        ip=client_ip(request),
        object_type="Finding",
        object_id=finding.id,
        engagement_number=finding.engagement.engagement_number,
        finding_number=finding.finding_number,
        material=finding.is_material,
        reason=finding.materiality_override_reason,
    )
    messages.success(request, _("سُجِّل قرار الجوهرية اليدوي (D20)."))
    return _detail_url(finding)


@require_POST
@require_permission("tolerance.approve")
def finding_tolerance(request, pk):
    finding = _get_visible_finding(request, pk)
    form = ToleranceBreachForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("سبب قرار تجاوز حد التحمّل إلزامي مسجَّل (§4.6)."))
        return _detail_url(finding)
    breach = form.cleaned_data["tolerance_breach"]
    if breach == finding.tolerance_breach:
        messages.error(request, _("لا تغيير في علامة تجاوز حد التحمّل."))
        return _detail_url(finding)
    old_value = finding.tolerance_breach
    finding.tolerance_breach = breach
    if breach:
        finding.regulatory_hold_lifted_at = None
        finding.regulatory_hold_lifted_by = None
    try:
        finding.save()
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(finding)
    record(
        "finding_tolerance_breach_changed",
        actor=request.user,
        ip=client_ip(request),
        object_type="Finding",
        object_id=finding.id,
        engagement_number=finding.engagement.engagement_number,
        finding_number=finding.finding_number,
        from_value=old_value,
        to_value=finding.tolerance_breach,
        reason=form.cleaned_data["reason"],
    )
    messages.success(request, _("سُجِّل قرار تجاوز حد التحمّل (§4.6)."))
    return _detail_url(finding)


@require_POST
@require_permission("tolerance.approve")
def finding_hold_lift(request, pk):
    finding = _get_visible_finding(request, pk)
    if not finding.regulatory_hold:
        messages.error(request, _("لا حجز رقابي على الملاحظة لرفعه."))
        return _detail_url(finding)
    finding.regulatory_hold = False
    finding.regulatory_hold_lifted_by = request.user
    finding.regulatory_hold_lifted_at = timezone.now()
    try:
        finding.save()
    except ValidationError as error:
        messages.error(request, "; ".join(str(message) for message in error.messages))
        return _detail_url(finding)
    record(
        "finding_regulatory_hold_lifted",
        actor=request.user,
        ip=client_ip(request),
        object_type="Finding",
        object_id=finding.id,
        engagement_number=finding.engagement.engagement_number,
        finding_number=finding.finding_number,
    )
    messages.success(request, _("رُفع الحجز الرقابي بقرار مدير القسم المسجَّل (§8.2)."))
    return _detail_url(finding)
