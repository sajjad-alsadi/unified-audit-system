from datetime import date
from functools import partial

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core.editor import is_editor, render_editor, saved
from apps.engagements.tabs import tab_url
from apps.accounts.middleware import client_ip
from apps.accounts.models import User
from apps.accounts.permissions import require_permission
from apps.auditlog.service import record
from apps.core.export import xlsx_response
from apps.core.pagination import paginate
from apps.engagements.access import can_write_engagement
from apps.engagements.models import Engagement
from apps.findings.forms import (
    DeadlineExtendForm,
    FindingCloseForm,
    FindingForm,
    FindingMaterialityForm,
    FindingRepeatForm,
    FindingReturnForm,
    FindingSendForm,
    FollowupRoundForm,
    RecommendationForm,
    RegulatoryHoldLiftForm,
    ToleranceBreachForm,
)
from apps.findings.models import (
    MATERIAL_SEVERITIES,
    NON_TERMINAL_ENGAGEMENT_STATUSES,
    ROUND_ALLOWED_FINDING_STATUSES,
    Finding,
    FollowupRound,
    FollowupRoundStatus,
    Recommendation,
    Severity,
    Status,
)
from apps.notifications import service as notification_service
from apps.notifications.models import Event
from apps.notifications.service import notify
from apps.responses.forms import ResponseReviewForm
from apps.settings_i18n.services import working_deadline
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
    """نطاق الكتابة على ملاحظات المهمة: الدالة الموحّدة لنطاق الكتابة (PRD 9.1)."""
    return can_write_engagement(user, engagement)


def _detail_url(finding):
    return redirect("findings:finding_detail", finding.pk)


def _locked_finding(finding):
    """يعيد نسخة الملاحظة مقفلة صفّياً داخل معاملة جارية لإعادة فحص الانتقال قبل الحفظ."""
    return Finding.objects.select_for_update().select_related("engagement").get(pk=finding.pk)


def _error_messages(error):
    return "; ".join(str(message) for message in error.messages)


def _add_model_error(form, error):
    """يلحق أخطاء التحقق على مستوى النموذج بالحقل إن كان في النموذج، وإلا كخطأ عام (م-12).

    form.add_error(None, error) يرفع ValueError حين يسمّي الخطأ حقلاً ليس في النموذج، فيصير الرفض خطأ 500.
    """
    if hasattr(error, "error_dict"):
        for field, field_errors in error.error_dict.items():
            target = field if field in form.fields else None
            for field_error in field_errors:
                form.add_error(target, field_error.messages)
    else:
        form.add_error(None, error)


def _reject_no_write(request, engagement):
    if not _can_write(request.user, engagement):
        messages.error(request, _("كتابة الملاحظات والتوصيات لفريق المهمة المُسند ضمن نطاقه حصراً."))
        return True
    return False


def _reject_terminal(request, engagement):
    if engagement.status not in NON_TERMINAL_ENGAGEMENT_STATUSES:
        messages.error(request, _("مهمة التدقيق مغلقة ولا تقبل ملاحظات."))
        return True
    return False


def _reject_writer(request, finding):
    if finding.prepared_by_id == request.user.id:
        messages.error(request, _("لا يستطيع أحد اعتماد عمل أنجزه بنفسه (فصل المهام)."))
        return True
    return False


def _reject_not_preparer(request, finding):
    if finding.prepared_by_id != request.user.id:
        messages.error(request, _("إدارة الملاحظة يفعلها كاتبها وحده."))
        return True
    return False


def _withdraw_submission(finding):
    """ن-22: تعديل مسودة مقدَّمة للاعتماد يسحب التقديم، فلا يعتمد المعتمِد نصاً غير الذي قُدِّم إليه.

    يُستدعى على الصف المقفل؛ يعيد True إن سُحب تقديم قائم (ويحفظ الحقلين إن لم يُطلب غير ذلك).
    """
    if finding.submitted_at is None:
        return False
    finding.submitted_at = None
    finding.submitted_by = None
    return True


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


def _record_recommendation(request, event_code, finding, recommendation):
    record(
        event_code,
        actor=request.user,
        ip=client_ip(request),
        object_type="Recommendation",
        object_id=recommendation.id,
        engagement_number=finding.engagement.engagement_number,
        finding_number=finding.finding_number,
        title=recommendation.title_ar,
    )


def _notify_on_commit(event_code, recipients, finding):
    """التنبيه يرسل بريداً لا يُتراجع عنه، فيُسجَّل بعد تثبيت التغيير وحدث التدقيق معاً (ع-01)."""
    transaction.on_commit(
        partial(
            notify,
            event_code,
            recipients=recipients,
            target_type="finding",
            target_id=finding.id,
            reference=finding.finding_number,
        )
    )


def _notify_critical_alert(finding):
    if finding.severity != Severity.CRITICAL and not finding.tolerance_breach:
        return
    recipients = User.objects.filter(role__code="head", is_active=True, is_deleted=False)
    _notify_on_commit(Event.CRITICAL_FINDING_ALERT, recipients, finding)


def _save_transition(request, finding, *, event_code, **detail):
    # الحفظ وحدث التدقيق (وتنبيه معدّ الملاحظة عند الاعتماد/الإرجاع) في معاملة واحدة (AGENTS §5)
    with transaction.atomic():
        finding.save()
        event = record(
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
        if event_code in {"finding_approved", "finding_returned"}:
            notification_service.notify_finding_decision(finding, actor=request.user, audit_event=event)


@require_permission("finding.write")
def finding_create(request, engagement_pk):
    engagement = get_object_or_404(Engagement, pk=engagement_pk, is_deleted=False)
    if _reject_terminal(request, engagement) or _reject_no_write(request, engagement):
        return redirect(tab_url(engagement.pk, "findings"))
    form = FindingForm(request.POST or None)
    _limit_workpaper_choices(form, engagement)
    if request.method == "POST" and form.is_valid():
        finding = form.save(commit=False)
        finding.engagement = engagement
        finding.prepared_by = request.user
        try:
            with transaction.atomic():
                # ن-29: قفل صف المهمة يسلسل توليد رقم الملاحظة فلا يتكرر الرقم عند الإنشاء المتزامن.
                finding.engagement = Engagement.objects.select_for_update().get(pk=engagement.pk)
                finding.save()
                _record(request, "finding_created", finding, title=finding.title_ar)
        except ValidationError as error:
            _add_model_error(form, error)
        else:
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
        "responses_list": finding.management_responses.filter(is_deleted=False).order_by("version"),
        "pending_response": finding.management_responses.filter(is_deleted=False, review_decision__isnull=True).order_by("-version").first(),
        "return_form": FindingReturnForm(),
        "recommendation_form": RecommendationForm(),
        "materiality_form": FindingMaterialityForm(),
        "tolerance_form": ToleranceBreachForm(),
        "hold_lift_form": RegulatoryHoldLiftForm(),
        "review_form": _review_form(finding),
        "can_write_finding": _can_write(request.user, finding.engagement),
        "can_approve_finding": request.user.has_permission("finding.approve"),
        "can_override_finding": request.user.has_permission("tolerance.approve"),
        "can_send_finding": request.user.has_permission("finding.send_to_auditee"),
        "can_review_response": request.user.has_permission("finding.approve"),
        "can_respond": (
            request.user.role and request.user.role.code == "auditee"
            and request.user.entity_id == finding.engagement.linked_entity_id
            and finding.status in {Status.SENT_TO_AUDITEE, Status.AWAITING_RESPONSE}
        ),
        "send_form": FindingSendForm(),
        "extend_form": DeadlineExtendForm(),
        "recommendation_rounds": _recommendation_rounds(finding),
        "round_form": FollowupRoundForm(),
        "repeat_form": _repeat_form(request, finding),
        "can_add_rounds": (
            not finding.is_deleted
            and finding.status in ROUND_ALLOWED_FINDING_STATUSES
        ),
        "can_update_followup": (
            request.user.has_permission("followup.update")
            and _can_write(request.user, finding.engagement)
        ),
        "close_form": FindingCloseForm(),
        "can_close_finding": (
            finding.status == Status.IN_TREATMENT
            and request.user.has_permission("finding.approve")
            and _can_write(request.user, finding.engagement)
            and finding.prepared_by_id != request.user.id
        ),
    }
    return render(request, "findings/finding_detail.html", context)


def _review_form(finding):
    """نموذج قرار المراجعة مقيّد بقرارات موقف الرد المعلّق (ع-13)."""
    pending = (
        finding.management_responses.filter(is_deleted=False, review_decision__isnull=True)
        .order_by("-version")
        .first()
    )
    return ResponseReviewForm(stance=pending.stance if pending else None)


def _recommendation_rounds(finding):
    rounds = FollowupRound.objects.filter(
        recommendation__finding=finding,
        is_deleted=False,
    ).order_by("recommendation_id", "round_number")
    rounds_by_recommendation = {}
    for followup_round in rounds:
        rounds_by_recommendation.setdefault(followup_round.recommendation_id, []).append(
            followup_round
        )
    return [
        (recommendation, rounds_by_recommendation.get(recommendation.pk, []))
        for recommendation in finding.recommendations.filter(is_deleted=False)
    ]


def _repeat_candidates(request, finding):
    # ن-23: قائمة «الملاحظة السابقة» لا تكشف عناوين ملاحظات لا يملك المستخدم فتحها.
    return (
        visible_findings(request.user).filter(
            engagement__linked_entity_id=finding.engagement.linked_entity_id,
            is_deleted=False,
            is_repeat=False,
        )
        .exclude(status=Status.DRAFT)
        .exclude(pk=finding.pk)
    )


def _repeat_form(request, finding):
    form = FindingRepeatForm(previous_finding_queryset=_repeat_candidates(request, finding))
    return form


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
        try:
            with transaction.atomic():
                locked = _locked_finding(finding)
                if locked.is_deleted or locked.status != Status.DRAFT or locked.prepared_by_id != request.user.id:
                    messages.error(request, _("لا يُعدَّل إلا مسودة ملاحظة؛ بعد الاعتماد تُدار بالإعادة للتعديل (ف4)."))
                    return _detail_url(locked)
                # تُنقل حقول النموذج وحدها إلى الصف المقفل فلا تُكتب حالة أو تقديم قديم فوق تغيير متزامن.
                for name in form._meta.fields:
                    setattr(locked, name, getattr(form.instance, name))
                submission_withdrawn = _withdraw_submission(locked)
                locked.save()
                _record(request, "finding_updated", locked, submission_withdrawn=submission_withdrawn)
        except ValidationError as error:
            _add_model_error(form, error)
        else:
            messages.success(request, _("حُدِّثت الملاحظة."))
            return _detail_url(locked)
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
    if finding.engagement.status not in NON_TERMINAL_ENGAGEMENT_STATUSES:
        messages.error(request, _("لا يُقدَّم للاعتماد في مهمة مكتملة أو ملغاة."))
        return _detail_url(finding)
    with transaction.atomic():
        finding = _locked_finding(finding)
        if finding.status != Status.DRAFT or finding.submitted_at is not None:
            messages.error(request, _("التقديم للاعتماد من المسودة وحدها."))
            return _detail_url(finding)
        finding.submitted_at = timezone.now()
        finding.submitted_by = request.user
        finding.save(update_fields=["submitted_at", "submitted_by", "updated_at"])
        _record(request, "finding_submitted", finding)
    messages.success(request, _("قُدِّمت الملاحظة للاعتماد."))
    return _detail_url(finding)


@require_POST
@require_permission("finding.approve")
def finding_approve(request, pk):
    finding = _get_visible_finding(request, pk)
    with transaction.atomic():
        finding = _locked_finding(finding)
        if _reject_writer(request, finding):
            return _detail_url(finding)
        if finding.is_deleted or finding.status != Status.DRAFT:
            messages.error(request, _("الاعتماد من المسودة وحدها."))
            return _detail_url(finding)
        if finding.submitted_at is None:
            messages.error(request, _("لا تُعتمد الملاحظة دون تقديم سابق للاعتماد."))
            return _detail_url(finding)
        if finding.engagement.status not in NON_TERMINAL_ENGAGEMENT_STATUSES:
            messages.error(request, _("لا تُعتمد ملاحظات في مهمة مكتملة أو ملغاة."))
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
        _notify_critical_alert(finding)
        messages.success(request, _("اعتُمدت الملاحظة من ذي صلاحية الاعتماد غير الكاتب (فصل المهام)."))
        return _detail_url(finding)


@require_POST
@require_permission("finding.approve")
def finding_return(request, pk):
    finding = _get_visible_finding(request, pk)
    with transaction.atomic():
        finding = _locked_finding(finding)
        if _reject_writer(request, finding):
            return _detail_url(finding)
        if finding.is_deleted or finding.status != Status.APPROVED:
            messages.error(request, _("تُعاد للتعديل الملاحظة المعتمدة حصراً."))
            return _detail_url(finding)
        form = FindingReturnForm(request.POST)
        if not form.is_valid():
            messages.error(request, _("سبب إعادة الملاحظة للتعديل إلزامي."))
            return _detail_url(finding)
        old_status = finding.status
        finding.status = Status.DRAFT
        finding.submitted_at = None
        finding.submitted_by = None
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
    with transaction.atomic():
        finding = _locked_finding(finding)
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
    try:
        with transaction.atomic():
            finding = _locked_finding(finding)
            if finding.prepared_by_id != request.user.id or _reject_draft(
                request, finding, _("لا تُضاف توصيات إلا في مسودة ملاحظة.")
            ):
                return _detail_url(finding)
            recommendation.finding = finding
            recommendation.save()
            if _withdraw_submission(finding):
                finding.save(update_fields=["submitted_at", "submitted_by", "updated_at"])
            _record_recommendation(request, "recommendation_created", finding, recommendation)
    except ValidationError as error:
        messages.error(request, _error_messages(error))
        return _detail_url(finding)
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
    form = RecommendationForm(
        request.POST or None, instance=recommendation,
        auto_id="editor_%s" if is_editor(request) else "id_%s",
    )
    if request.method == "POST" and form.is_valid():
        recommendation = form.save(commit=False)
        try:
            with transaction.atomic():
                locked = _locked_finding(finding)
                if locked.prepared_by_id != request.user.id or _reject_draft(
                    request, locked, _("لا تُعدَّل توصيات إلا في مسودة ملاحظة.")
                ):
                    return _detail_url(locked)
                recommendation.finding = locked
                recommendation.save()
                if _withdraw_submission(locked):
                    locked.save(update_fields=["submitted_at", "submitted_by", "updated_at"])
                _record_recommendation(request, "recommendation_updated", locked, recommendation)
        except ValidationError as error:
            _add_model_error(form, error)
        else:
            messages.success(request, _("حُدِّثت التوصية."))
            return saved(request, _detail_url(finding))
    return render_editor(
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
        with transaction.atomic():
            finding = _locked_finding(finding)
            recommendation = Recommendation.objects.select_for_update().get(pk=recommendation.pk)
            recommendation.finding = finding
            recommendation.archive(request.user)
            if _withdraw_submission(finding):
                finding.save(update_fields=["submitted_at", "submitted_by", "updated_at"])
            _record_recommendation(request, "recommendation_archived", finding, recommendation)
    except ValidationError as error:
        messages.error(request, _error_messages(error))
        return _detail_url(finding)
    messages.success(request, _("أُلغيت التوصية إلغاءً منطقياً من كاتب الملاحظة في المسودة."))
    return _detail_url(finding)


# م-16: قرارات الجوهرية وتجاوز حد التحمّل تُتخذ قبل الإرسال الرسمي؛ بعده تصبح جزءاً مما استلمته الجهة.
HEAD_DECISION_STATUSES = frozenset({Status.DRAFT, Status.APPROVED})


def _reject_decision_state(request, finding):
    if finding.is_deleted or finding.status not in HEAD_DECISION_STATUSES:
        messages.error(request, _("قرارات الجوهرية وتجاوز حد التحمّل تُتخذ قبل الإرسال الرسمي لعميل التدقيق فقط."))
        return True
    return False


def _return_for_reapproval(finding, reason):
    """م-16: تغيير قرار على ملاحظة معتمدة يُسقط اعتمادها فتُعاد مسودة تُقدَّم وتُعتمد من جديد.

    يعيد True إن أُعيدت؛ يُستدعى على الصف المقفل قبل الحفظ.
    """
    if finding.status != Status.APPROVED:
        return False
    finding.status = Status.DRAFT
    finding.submitted_at = None
    finding.submitted_by = None
    finding.return_reason = reason[:300]
    return True


@require_POST
@require_permission("tolerance.approve")
def finding_materiality(request, pk):
    finding = _get_visible_finding(request, pk)
    if _reject_decision_state(request, finding) or _reject_writer(request, finding):
        return _detail_url(finding)
    if finding.severity in MATERIAL_SEVERITIES:
        messages.error(request, _("الجوهرية تلقائية لدرجتي «حرج» و«عالٍ»."))
        return _detail_url(finding)
    form = FindingMaterialityForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("سبب وسم الجوهرية اليدوي إلزامي مسجَّل."))
        return _detail_url(finding)
    material = form.cleaned_data["is_material"]
    reason = form.cleaned_data["materiality_override_reason"].strip()
    if material and not reason:
        messages.error(request, _("سبب وسم الجوهرية اليدوي إلزامي مسجَّل."))
        return _detail_url(finding)
    try:
        with transaction.atomic():
            finding = _locked_finding(finding)
            if _reject_decision_state(request, finding) or _reject_writer(request, finding):
                return _detail_url(finding)
            if finding.severity in MATERIAL_SEVERITIES:
                messages.error(request, _("الجوهرية تلقائية لدرجتي «حرج» و«عالٍ»."))
                return _detail_url(finding)
            old_status = finding.status
            finding.is_material = material
            finding.materiality_override_reason = reason if material else ""
            finding.materiality_overridden_by = request.user if material else None
            finding.materiality_overridden_at = timezone.now() if material else None
            returned = _return_for_reapproval(finding, reason)
            finding.save()
            _record(
                request,
                "finding_materiality_overridden",
                finding,
                material=finding.is_material,
                # ن-24: سبب الإزالة يُحفظ في الحدث أيضاً لا سبب الوسم وحده.
                reason=reason,
                from_status=old_status,
                to_status=finding.status,
                returned_for_reapproval=returned,
            )
    except ValidationError as error:
        messages.error(request, _error_messages(error))
        return _detail_url(finding)
    messages.success(request, _("سُجِّل قرار الجوهرية اليدوي."))
    return _detail_url(finding)


@require_POST
@require_permission("tolerance.approve")
def finding_tolerance(request, pk):
    finding = _get_visible_finding(request, pk)
    if _reject_decision_state(request, finding):
        return _detail_url(finding)
    form = ToleranceBreachForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("سبب قرار تجاوز حد التحمّل إلزامي مسجَّل."))
        return _detail_url(finding)
    breach = form.cleaned_data["tolerance_breach"]
    try:
        with transaction.atomic():
            finding = _locked_finding(finding)
            if _reject_decision_state(request, finding):
                return _detail_url(finding)
            if breach == finding.tolerance_breach:
                messages.error(request, _("لا تغيير في علامة تجاوز حد التحمّل."))
                return _detail_url(finding)
            old_value = finding.tolerance_breach
            old_status = finding.status
            finding.tolerance_breach = breach
            if breach:
                finding.regulatory_hold_lifted_at = None
                finding.regulatory_hold_lifted_by = None
            returned = _return_for_reapproval(finding, form.cleaned_data["reason"])
            finding.save()
            _record(
                request,
                "finding_tolerance_breach_changed",
                finding,
                from_value=old_value,
                to_value=finding.tolerance_breach,
                reason=form.cleaned_data["reason"],
                from_status=old_status,
                to_status=finding.status,
                returned_for_reapproval=returned,
            )
            if breach:
                _notify_critical_alert(finding)
    except ValidationError as error:
        messages.error(request, _error_messages(error))
        return _detail_url(finding)
    messages.success(request, _("سُجِّل قرار تجاوز حد التحمّل."))
    return _detail_url(finding)


@require_POST
@require_permission("tolerance.approve")
def finding_hold_lift(request, pk):
    finding = _get_visible_finding(request, pk)
    form = RegulatoryHoldLiftForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("سبب رفع الحجز الرقابي إلزامي مسجَّل."))
        return _detail_url(finding)
    try:
        with transaction.atomic():
            finding = _locked_finding(finding)
            if not finding.regulatory_hold:
                messages.error(request, _("لا حجز رقابي على الملاحظة لرفعه."))
                return _detail_url(finding)
            finding.regulatory_hold = False
            finding.regulatory_hold_lifted_by = request.user
            finding.regulatory_hold_lifted_at = timezone.now()
            finding.save()
            _record(request, "finding_regulatory_hold_lifted", finding, reason=form.cleaned_data["reason"])
    except ValidationError as error:
        messages.error(request, _error_messages(error))
        return _detail_url(finding)
    messages.success(request, _("رُفع الحجز الرقابي بقرار مدير القسم المسجَّل."))
    return _detail_url(finding)


@require_POST
@require_permission("finding.send_to_auditee")
def finding_send_to_auditee(request, pk):
    finding = _get_visible_finding(request, pk)
    with transaction.atomic():
        finding = _locked_finding(finding)
        engagement = finding.engagement
        if _reject_terminal(request, engagement):
            return _detail_url(finding)
        if finding.is_deleted or finding.status != Status.APPROVED:
            messages.error(request, _("الإرسال الرسمي لعميل التدقيق من الملاحظة المعتمدة وحدها."))
            return _detail_url(finding)
        form = FindingSendForm(request.POST)
        if not form.is_valid():
            messages.error(request, "; ".join(form.non_field_errors() or [str(form.errors)]))
            return _detail_url(finding)
        auditee_recipients = User.objects.filter(
            entity=finding.engagement.linked_entity,
            role__code="auditee",
            is_active=True,
            is_deleted=False,
        )
        if not auditee_recipients.exists():
            # ن-19: لا يبدأ احتساب مهلة رد لا يستطيع أحد في الجهة استلامها.
            messages.error(request, _("لا يوجد حساب عميل تدقيق نشط للجهة؛ لا تُرسل الملاحظة قبل تفعيله."))
            return _detail_url(finding)
        days = form.cleaned_data.get("deadline_days") or 3
        reason = (form.cleaned_data.get("deadline_reason") or "").strip()
        old_status = finding.status
        finding.status = Status.SENT_TO_AUDITEE
        finding.sent_to_auditee_at = timezone.now()
        finding.response_deadline = working_deadline(timezone.now(), days)
        finding.response_deadline_reason = reason if days > 3 else ""
        try:
            _save_transition(
                request,
                finding,
                event_code="finding_sent_to_auditee",
                from_status=old_status,
                entity=finding.engagement.linked_entity.name_ar,
                deadline=finding.response_deadline.isoformat(),
                reason=finding.response_deadline_reason,
                recipients=list(auditee_recipients.values_list("username", flat=True)),
            )
        except ValidationError as error:
            messages.error(request, "; ".join(str(message) for message in error.messages))
            return _detail_url(finding)
        _notify_on_commit(Event.RESPONSE_STARTED, auditee_recipients, finding)
        messages.success(request, _("أُرسلت الملاحظة رسمياً لعميل التدقيق بمهلة رد مسجَّلة."))
        return _detail_url(finding)


def _reject_extend_state(request, finding):
    if finding.is_deleted or finding.status not in {
        Status.SENT_TO_AUDITEE,
        Status.AWAITING_RESPONSE,
    }:
        messages.error(request, _("تمديد مهلة الرد للملاحظة المرسلة لعميل التدقيق وحدها."))
        return True
    return False


@require_POST
@require_permission("finding.send_to_auditee")
def finding_extend_deadline(request, pk):
    finding = _get_visible_finding(request, pk)
    if _reject_extend_state(request, finding):
        return _detail_url(finding)
    form = DeadlineExtendForm(request.POST)
    if not form.is_valid():
        if "reason" in form.errors:
            messages.error(request, _("سبب تمديد مهلة الرد إلزامي مسجَّل."))
        else:
            messages.error(request, "; ".join("; ".join(errors) for errors in form.errors.values()))
        return _detail_url(finding)
    try:
        with transaction.atomic():
            finding = _locked_finding(finding)
            if _reject_extend_state(request, finding):
                return _detail_url(finding)
            old_deadline = finding.response_deadline
            new_deadline = working_deadline(timezone.now(), form.cleaned_data["deadline_days"])
            if old_deadline is not None and new_deadline <= old_deadline:
                # م-15: «التمديد» لا يقصّر المهلة القائمة.
                messages.error(request, _("مهلة الرد الجديدة يجب أن تتجاوز المهلة الحالية."))
                return _detail_url(finding)
            finding.response_deadline = new_deadline
            finding.response_deadline_reason = form.cleaned_data["reason"]
            finding.save()
            _record(
                request,
                "response_deadline_extended",
                finding,
                old_deadline=old_deadline.isoformat() if old_deadline else None,
                new_deadline=finding.response_deadline.isoformat(),
                reason=finding.response_deadline_reason,
            )
    except ValidationError as error:
        messages.error(request, _error_messages(error))
        return _detail_url(finding)
    messages.success(request, _("مُدِّدت مهلة الرد بقرار مسؤول الشعبة المسجَّل."))
    return _detail_url(finding)


def _closure_blocker(user, finding):
    """مانع إغلاق الملاحظة قيد المعالجة أو None؛ يُفحص على الصف المقفل (PRD 9.3، G4).

    لا يُغلق كاتب الملاحظة، ولا من وثّق الجولة الأخيرة التي تثبت المعالجة (من أعدّ لا يعتمد)،
    ولا تُغلق قبل أن تكون آخر جولة متابعة لكل توصية غير ملغاة «منجز».
    """
    if finding.is_deleted or finding.status != Status.IN_TREATMENT:
        return _("لا يُغلق إلا ملاحظة «قيد المعالجة».")
    if finding.prepared_by_id == user.id:
        return _("لا يستطيع أحد اعتماد عمل أنجزه بنفسه (فصل المهام).")
    for recommendation in finding.recommendations.filter(is_deleted=False):
        last_round = (
            recommendation.followup_rounds.filter(is_deleted=False)
            .order_by("-round_number", "-created_at")
            .first()
        )
        if last_round is None or last_round.status != FollowupRoundStatus.COMPLETED:
            return _("لا تُغلق الملاحظة قبل أن تكون آخر جولة متابعة لكل توصية غير ملغاة «منجز».")
        if last_round.created_by_id == user.id:
            return _("لا يُغلق الملاحظة من وثّق جولة المتابعة الأخيرة لمعالجتها (فصل المهام).")
    return None


@require_POST
@require_permission("finding.approve")
def finding_close(request, pk):
    """إغلاق الملاحظة «قيد المعالجة» بعد التحقق من المعالجة (ع-14)."""
    finding = _get_visible_finding(request, pk)
    if _reject_no_followup_write(request, finding):
        return _detail_url(finding)
    form = FindingCloseForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("ملاحظة الإغلاق ومرجع دليل التحقق من المعالجة إلزاميان."))
        return _detail_url(finding)
    try:
        with transaction.atomic():
            finding = _locked_finding(finding)
            blocker = _closure_blocker(request.user, finding)
            if blocker:
                messages.error(request, blocker)
                return _detail_url(finding)
            old_status = finding.status
            finding.status = Status.CLOSED
            _save_transition(
                request,
                finding,
                event_code="finding_closed",
                from_status=old_status,
                closing_note=form.cleaned_data["closing_note"],
                evidence_reference=form.cleaned_data["evidence_reference"],
            )
    except ValidationError as error:
        messages.error(request, _error_messages(error))
        return _detail_url(finding)
    messages.success(
        request,
        _("أُغلقت الملاحظة بعد التحقق من المعالجة."),
        extra_tags="celebrate",
    )
    return _detail_url(finding)


FOLLOWUP_SORTS = {
    "due_date": lambda finding: (
        finding.closure_due_date is None,
        finding.closure_due_date or date.min,
        finding.finding_number,
    ),
    "status": lambda finding: (finding.status, finding.finding_number),
    "entity": lambda finding: (str(finding.engagement.linked_entity), finding.finding_number),
    "number": lambda finding: finding.finding_number,
}


@require_permission("reports.view_all")
def followup_list(request):
    tabs, tab, entities, entity_param = _followup_tabs(request)
    findings = tabs[tab]
    sort_key = request.GET.get("sort")
    if sort_key not in FOLLOWUP_SORTS:
        sort_key = "due_date"
    reverse = request.GET.get("dir") == "desc"
    rows = sorted(findings, key=FOLLOWUP_SORTS[sort_key], reverse=reverse)
    page, querystring = paginate(request, rows)
    return render(
        request,
        "findings/followup_list.html",
        {
            "page_obj": page,
            "querystring": querystring,
            "tab": tab,
            "counters": {
                "under_followup": len(tabs["under_followup"]),
                "overdue": len(tabs["overdue"]),
                "closed": len(tabs["closed"]),
                "repeat": len(tabs["repeat"]),
            },
            "entities": sorted(entities.values(), key=lambda entity: str(entity)),
            "selected_entity": entity_param,
        },
    )


def _followup_tabs(request):
    findings = list(
        visible_findings(request.user).select_related(
            "engagement", "engagement__linked_entity", "previous_finding"
        )
    )
    entity_param = request.GET.get("entity") or ""
    if entity_param:
        findings = [
            finding
            for finding in findings
            if str(finding.engagement.linked_entity_id) == entity_param
        ]
    under_followup = [
        finding for finding in findings if finding.status in ROUND_ALLOWED_FINDING_STATUSES
    ]
    overdue = [finding for finding in under_followup if finding.is_overdue]
    closed = [finding for finding in findings if finding.status == Status.CLOSED]
    repeat = [finding for finding in findings if finding.is_repeat]
    tabs = {
        "under_followup": under_followup,
        "overdue": overdue,
        "closed": closed,
        "repeat": repeat,
    }
    tab = request.GET.get("tab", "under_followup")
    if tab not in tabs:
        tab = "under_followup"
    entities = {}
    for finding in findings:
        entities[str(finding.engagement.linked_entity_id)] = finding.engagement.linked_entity
    return tabs, tab, entities, entity_param


@require_permission("reports.view_all")
def followup_export(request):
    tabs, tab, _entities, _entity_param = _followup_tabs(request)
    sort_key = request.GET.get("sort")
    if sort_key not in FOLLOWUP_SORTS:
        sort_key = "due_date"
    reverse_dir = request.GET.get("dir") == "desc"
    rows = sorted(tabs[tab], key=FOLLOWUP_SORTS[sort_key], reverse=reverse_dir)
    return xlsx_response(
        request,
        audit_event="followup_exported",
        audit_detail={"tab": tab},
        sheet_title=_("متابعة الملاحظات"),
        headers=[
            _("رقم الملاحظة"),
            _("المهمة"),
            _("الجهة"),
            _("درجة الخطورة"),
            _("التكرار"),
            _("تاريخ استحقاق الإغلاق"),
            _("متأخرة"),
            _("الحالة"),
        ],
        rows=(
            [
                finding.finding_number,
                str(finding.engagement),
                str(finding.engagement.linked_entity) if finding.engagement.linked_entity else "—",
                finding.get_severity_display(),
                str(_("نعم")) if finding.is_repeat else str(_("لا")),
                finding.closure_due_date.isoformat() if finding.closure_due_date else "—",
                str(_("نعم")) if finding.is_overdue else str(_("لا")),
                finding.get_status_display(),
            ]
            for finding in rows
        ),
        filename_prefix=f"followup-{tab}",
    )


def _reject_no_followup_write(request, finding):
    if not _can_write(request.user, finding.engagement):
        messages.error(
            request,
            _("متابعة الملاحظات من صلاحيات فريق المهمة المُسند ضِمن نطاقه حصراً."),
        )
        return True
    return False


def _reject_round_state(request, finding):
    if finding.is_deleted or finding.status not in ROUND_ALLOWED_FINDING_STATUSES:
        messages.error(
            request,
            _("لا جولات متابعة إلا على ملاحظة أُرسلت لعميل التدقيق ولم تُغلق."),
        )
        return True
    return False


@require_POST
@require_permission("followup.update")
def followup_round_create(request, recommendation_pk):
    recommendation = get_object_or_404(
        Recommendation.objects.select_related("finding", "finding__engagement"),
        pk=recommendation_pk,
        is_deleted=False,
    )
    finding = recommendation.finding
    get_object_or_404(visible_findings(request.user), pk=finding.pk)
    if _reject_no_followup_write(request, finding):
        return _detail_url(finding)
    if _reject_round_state(request, finding):
        return _detail_url(finding)
    form = FollowupRoundForm(request.POST)
    if form.is_valid():
        followup_round = form.save(commit=False)
        followup_round.created_by = request.user
        try:
            with transaction.atomic():
                # قفل الملاحظة يسلسل الجولات مع الإغلاق والانتقالات فلا تُضاف جولة على ملاحظة أُغلقت للتوّ.
                finding = _locked_finding(finding)
                if _reject_round_state(request, finding):
                    return _detail_url(finding)
                recommendation.finding = finding
                followup_round.recommendation = recommendation
                followup_round.save()
                _record(
                    request,
                    "followup_round_created",
                    finding,
                    recommendation_id=str(recommendation.id),
                    round_number=followup_round.round_number,
                    round_status=followup_round.status,
                )
        except ValidationError as error:
            messages.error(request, _error_messages(error))
        else:
            messages.success(request, _("سُجّلت جولة المتابعة."))
    else:
        messages.error(request, "; ".join("; ".join(errors) for errors in form.errors.values()))
    return _detail_url(finding)


@require_POST
@require_permission("followup.update")
def followup_round_cancel(request, pk):
    followup_round = get_object_or_404(
        FollowupRound.objects.select_related("recommendation__finding__engagement"),
        pk=pk,
        is_deleted=False,
    )
    finding = followup_round.recommendation.finding
    get_object_or_404(visible_findings(request.user), pk=finding.pk)
    if _reject_no_followup_write(request, finding):
        return _detail_url(finding)
    try:
        with transaction.atomic():
            finding = _locked_finding(finding)
            if _reject_round_state(request, finding):
                return _detail_url(finding)
            followup_round = FollowupRound.objects.select_for_update().get(pk=followup_round.pk)
            followup_round.cancel(request.user)
            _record(
                request,
                "followup_round_cancelled",
                finding,
                recommendation_id=str(followup_round.recommendation_id),
                round_number=followup_round.round_number,
            )
    except ValidationError as error:
        messages.error(request, _error_messages(error))
        return _detail_url(finding)
    messages.success(request, _("أُلغيت جولة المتابعة إلغاءً منطقياً."))
    return _detail_url(finding)


@require_POST
@require_permission("followup.update")
def finding_repeat_set(request, pk):
    finding = _get_visible_finding(request, pk)
    if _reject_no_followup_write(request, finding):
        return _detail_url(finding)
    if finding.is_deleted or finding.status == Status.CLOSED:
        messages.error(request, _("لا تعديل على علامة التكرار في ملاحظة مغلقة."))
        return _detail_url(finding)
    if finding.is_repeat:
        messages.error(request, _("الملاحظة مَعلَّمة كمكررة مسبقاً."))
        return _detail_url(finding)
    form = FindingRepeatForm(
        request.POST,
        previous_finding_queryset=_repeat_candidates(request, finding),
    )
    if form.is_valid():
        try:
            with transaction.atomic():
                finding = _locked_finding(finding)
                if finding.is_deleted or finding.status == Status.CLOSED:
                    messages.error(request, _("لا تعديل على علامة التكرار في ملاحظة مغلقة."))
                    return _detail_url(finding)
                if finding.is_repeat:
                    messages.error(request, _("الملاحظة مَعلَّمة كمكررة مسبقاً."))
                    return _detail_url(finding)
                finding.previous_finding = form.cleaned_data["previous_finding"]
                finding.is_repeat = True
                finding.save()
                _record(
                    request,
                    "finding_repeat_marked",
                    finding,
                    previous_finding=finding.previous_finding.finding_number,
                )
        except ValidationError as error:
            messages.error(request, _error_messages(error))
        else:
            messages.success(request, _("عُلّمت الملاحظة كمكررة عن ملاحظة سابقة."))
    else:
        messages.error(request, "; ".join("; ".join(errors) for errors in form.errors.values()))
    return _detail_url(finding)


@require_POST
@require_permission("followup.update")
def finding_repeat_clear(request, pk):
    finding = _get_visible_finding(request, pk)
    if _reject_no_followup_write(request, finding):
        return _detail_url(finding)
    if finding.status == Status.CLOSED:
        messages.error(request, _("لا تعديل على علامة التكرار في ملاحظة مغلقة."))
        return _detail_url(finding)
    if not finding.is_repeat:
        messages.error(request, _("الملاحظة ليست مَعلَّمة كمكررة."))
        return _detail_url(finding)
    try:
        with transaction.atomic():
            finding = _locked_finding(finding)
            if finding.status == Status.CLOSED:
                messages.error(request, _("لا تعديل على علامة التكرار في ملاحظة مغلقة."))
                return _detail_url(finding)
            if not finding.is_repeat:
                messages.error(request, _("الملاحظة ليست مَعلَّمة كمكررة."))
                return _detail_url(finding)
            finding.is_repeat = False
            finding.previous_finding = None
            finding.save()
            _record(request, "finding_repeat_unmarked", finding)
    except ValidationError as error:
        messages.error(request, _error_messages(error))
    else:
        messages.success(request, _("رُفعت علامة التكرار عن الملاحظة."))
    return _detail_url(finding)
