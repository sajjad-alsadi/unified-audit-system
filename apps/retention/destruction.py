"""سير عمل الإتلاف — M6-03b وفق القرارات D-18..D-21.

- الطالب: حامل retention.review (المعتمد: head عبر retention.approve_destruction؛ المنفِّذ: حامل retention.review).
- فصل المهام: الطالب ≠ المعتمد ≠ المنفِّذ (مختلفون اثنان اثنان).
- وحدة الطلب: دفعة كاملة لكل مهمة (لقطة بنود).
- التنفيذ: حذف صلب بمعاملة واحدة + حذف الملفات بعد إتمام المعاملة، وسجل إتلاف إلحاق فقط.
"""

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from datetime import timedelta

from django.utils import timezone
from django.utils.translation import gettext as _

from apps.auditlog.service import record as audit_record
from apps.engagements.models import Engagement, EngagementStatus
from apps.findings.models import Finding, FollowupRound, Recommendation
from apps.notifications.service import notify_destruction_step
from apps.retention.models import (
    DestructionRecord,
    DestructionRequest,
    DestructionRequestItem,
    RetentionCategory,
)
from apps.responses.models import ManagementResponse, ResponseAttachment
from apps.workpapers.models import EvidenceFile, Workpaper

FINDINGS_RESPONSES = "findings_responses"
WORKPAPERS_EVIDENCE = "workpapers_evidence"
DESTRUCTION_METHOD = "hard_delete_db_and_media"

_KIND_FINDING = "finding"
_KIND_RECOMMENDATION = "recommendation"
_KIND_FOLLOWUP = "followup_round"
_KIND_RESPONSE = "management_response"
_KIND_ATTACHMENT = "response_attachment"
_KIND_WORKPAPER = "workpaper"
_KIND_EVIDENCE = "evidence_file"


def _eligible_at(start_point, years):
    return start_point + timedelta(days=365 * years)


def _require_distinct(*pairs):
    """pairs: (label, user) — يمنع جمع أكثر من دور لمستخدم واحد (الطالب ≠ المعتمد ≠ المنفِّذ)."""
    seen = {}
    for label, user in pairs:
        if user is None:
            continue
        key = user.pk
        if key in seen:
            raise ValidationError(
                _("فصل المهام: لا يجوز أن يجمع المستخدم نفسه أكثر من دور في سير الإتلاف.")
            )
        seen[key] = label


def _require_permission(user, code, label):
    if user is None or not user.has_permission(code):
        raise ValidationError(_("%(label)s: لا تملك الصلاحية المطلوبة لهذا الإجراء.") % {"label": label})


def _hold_active(engagement):
    return Finding.objects.filter(
        engagement=engagement,
        regulatory_hold=True,
        regulatory_hold_lifted_at__isnull=True,
    ).exists()


def _item_specs(engagement, categories_by_code):
    """بنود المهمة الحالية (بدون شرط الأهلية الزمنية) — مطابقة لمرشحي 03a."""
    specs = []
    fr = categories_by_code[FINDINGS_RESPONSES]
    wp = categories_by_code[WORKPAPERS_EVIDENCE]
    findings = Finding.objects.filter(engagement=engagement, is_deleted=False)
    specs += [(FINDINGS_RESPONSES, fr, _KIND_FINDING, obj) for obj in findings]
    specs += [
        (FINDINGS_RESPONSES, fr, _KIND_RECOMMENDATION, obj)
        for obj in Recommendation.objects.filter(finding__engagement=engagement, is_deleted=False)
    ]
    specs += [
        (FINDINGS_RESPONSES, fr, _KIND_FOLLOWUP, obj)
        for obj in FollowupRound.objects.filter(recommendation__finding__engagement=engagement, is_deleted=False)
    ]
    specs += [
        (FINDINGS_RESPONSES, fr, _KIND_RESPONSE, obj)
        for obj in ManagementResponse.objects.filter(finding__engagement=engagement, is_deleted=False)
    ]
    specs += [
        (FINDINGS_RESPONSES, fr, _KIND_ATTACHMENT, obj)
        for obj in ResponseAttachment.objects.filter(response__finding__engagement=engagement, is_deleted=False)
    ]
    workpapers = Workpaper.objects.filter(procedure__work_program__engagement=engagement, is_deleted=False)
    specs += [(WORKPAPERS_EVIDENCE, wp, _KIND_WORKPAPER, obj) for obj in workpapers]
    specs += [
        (WORKPAPERS_EVIDENCE, wp, _KIND_EVIDENCE, obj)
        for obj in EvidenceFile.objects.filter(workpaper__in=workpapers, is_deleted=False)
    ]
    return specs


def _spec_dict(category, kind, obj):
    content_type = ContentType.objects.get_for_model(obj)
    object_id = str(obj.pk)
    return {
        "category": category,
        "kind": kind,
        "content_type": content_type,
        "object_id": object_id,
        "object_ref": f"{content_type.app_label}.{content_type.model}#{object_id}",
    }


def eligible_items_for_engagement(engagement, now=None):
    """البنود المؤهلة فعليًا للإتلاف الآن (فئة مسموحة + أهلية زمنية + بلا حجز)."""
    now = timezone.now() if now is None else now
    if engagement.status != EngagementStatus.COMPLETED or engagement.completed_at is None:
        raise ValidationError(_("الإتلاف متاح فقط لبنود مهام مكتملة بعد انتهاء مدة الاحتفاظ."))
    if engagement.destruction_requests.filter(
        status__in=[DestructionRequest.Status.REQUESTED, DestructionRequest.Status.APPROVED]
    ).exists():
        raise ValidationError(_("توجد معالجة إتلاف جارية لهذه المهمة."))
    if _hold_active(engagement):
        raise ValidationError(_("البند محجوز رقابيًا: يُمنع إتلاف ما عليه حجز رقابي فعال أو ما يرتبط به."))
    categories = {cat.code: cat for cat in RetentionCategory.objects.all()}
    eligible = []
    for code in (FINDINGS_RESPONSES, WORKPAPERS_EVIDENCE):
        category = categories.get(code)
        if category is None or not category.destruction_allowed or category.retention_years is None:
            continue
        if now < _eligible_at(engagement.completed_at, category.retention_years):
            continue
        for item_code, cat, kind, obj in _item_specs(engagement, categories):
            if item_code != code:
                continue
            eligible.append(_spec_dict(cat, kind, obj))
    if not eligible:
        raise ValidationError(_("لا توجد بنود مؤهلة للإتلاف في هذه المهمة."))
    return eligible


def create_batch_request(engagement, requested_by, now=None):
    _require_permission(requested_by, "retention.review", _("الطلب"))
    items = eligible_items_for_engagement(engagement, now=now)
    request = DestructionRequest(engagement=engagement, engagement_number=engagement.engagement_number, requested_by=requested_by)
    with transaction.atomic():
        request.save()
        for spec in items:
            DestructionRequestItem.objects.create(request=request, **spec)
        notify_destruction_step(request, "request", actor=requested_by)
    audit_record(
        "destruction.request",
        actor=requested_by,
        object_type="retention.DestructionRequest",
        object_id=str(request.pk),
        engagement_number=engagement.engagement_number,
        items=len(items),
    )
    return request


def _reverify(request, now=None):
    """إعادة تحقق إجبارية قبل الاعتماد/التنفيذ — القاعدة المحافظة (D-20)."""
    engagement = request.engagement
    if engagement.status != EngagementStatus.COMPLETED or engagement.completed_at is None:
        raise ValidationError(_("المهمة لم تعد مؤهلة."))
    if _hold_active(engagement):
        raise ValidationError(_("البند محجوز رقابيًا: يُمنع إتلاف ما عليه حجز رقابي فعال أو ما يرتبط به."))
    categories = {cat.code: cat for cat in RetentionCategory.objects.all()}
    for item in request.items.select_related("category", "content_type"):
        category = categories.get(item.category.code)
        if category is None or not category.destruction_allowed or category.retention_years is None:
            raise ValidationError(_("فئة بند غير مسموحة للإتلاف."))
        if now is not None and now < _eligible_at(engagement.completed_at, category.retention_years):
            raise ValidationError(_("بند لم يستحق بعد انتهاء مدة الاحتفاظ."))
        model = item.content_type.model_class()
        if model is None or not model.objects.filter(pk=item.object_id, is_deleted=False).exists():
            raise ValidationError(_("بند من الطلب لم يعد موجودًا أو ملغى منطقيًا: %(ref)s.") % {"ref": item.object_ref})


def approve_request(request, approver, now=None):
    _require_permission(approver, "retention.approve_destruction", _("الاعتماد"))
    _require_distinct(("approver", approver), ("requestor", request.requested_by))
    if request.status != DestructionRequest.Status.REQUESTED:
        raise ValidationError(_("لا يُعتمد إلا طلب في حالة «مطلوب» ولم يُرفض أو يُنفَّذ."))
    _reverify(request, now=now)
    request.status = DestructionRequest.Status.APPROVED
    request.approver = approver
    request.approved_at = timezone.now()
    with transaction.atomic():
        request.save()
        notify_destruction_step(request, "approve", actor=approver)
    audit_record(
        "destruction.approve",
        actor=approver,
        object_type="retention.DestructionRequest",
        object_id=str(request.pk),
        engagement_number=request.engagement_number,
    )
    return request


def reject_request(request, rejector, reason, now=None):
    _require_permission(rejector, "retention.approve_destruction", _("الرفض"))
    _require_distinct(("rejector", rejector), ("requestor", request.requested_by))
    if request.status != DestructionRequest.Status.REQUESTED:
        raise ValidationError(_("لا يُرفض إلا طلب في حالة «مطلوب»."))
    if not reason or not reason.strip():
        raise ValidationError(_("سبب الرفض إلزامي."))
    request.status = DestructionRequest.Status.REJECTED
    request.rejection_reason = reason.strip()
    request.rejected_at = timezone.now()
    with transaction.atomic():
        request.save()
        notify_destruction_step(request, "reject", actor=rejector)
    audit_record(
        "destruction.reject",
        actor=rejector,
        object_type="retention.DestructionRequest",
        object_id=str(request.pk),
        engagement_number=request.engagement_number,
        reason=reason.strip(),
    )
    return request


def _collect_file_paths(request):
    paths = []
    for item in request.items.select_related("content_type"):
        model = item.content_type.model_class()
        if model is EvidenceFile:
            obj = model.objects.filter(pk=item.object_id).first()
            if obj:
                paths.append(obj.file.path)
        elif model is ResponseAttachment:
            obj = model.objects.filter(pk=item.object_id).first()
            if obj:
                paths.append(obj.file.path)
    return paths


def _delete_item_rows(request):
    """حذف صلب بترتيب الأبناء أولًا لتجاوز PROTECT وأساليب delete() الملغاة."""
    models_by_kind = {
        _KIND_ATTACHMENT: ResponseAttachment,
        _KIND_RESPONSE: ManagementResponse,
        _KIND_FOLLOWUP: FollowupRound,
        _KIND_RECOMMENDATION: Recommendation,
        _KIND_FINDING: Finding,
        _KIND_EVIDENCE: EvidenceFile,
        _KIND_WORKPAPER: Workpaper,
    }
    for kind in (
        _KIND_ATTACHMENT,
        _KIND_RESPONSE,
        _KIND_FOLLOWUP,
        _KIND_RECOMMENDATION,
        _KIND_FINDING,
        _KIND_EVIDENCE,
        _KIND_WORKPAPER,
    ):
        model = models_by_kind[kind]
        pks = [
            item.object_id
            for item in request.items.filter(content_type=ContentType.objects.get_for_model(model))
        ]
        if pks:
            model.objects.filter(pk__in=pks).delete()


def execute_request(request, executor, now=None):
    _require_permission(executor, "retention.review", _("التنفيذ"))
    _require_distinct(
        ("executor", executor), ("requestor", request.requested_by), ("approver", request.approver)
    )
    if request.status != DestructionRequest.Status.APPROVED:
        raise ValidationError(_("لا يُنفَّذ إلا طلب معتمد ولم يُنفَّذ مسبقًا."))
    _reverify(request, now=now)
    categories = {cat.code: cat for cat in RetentionCategory.objects.all()}
    file_paths = _collect_file_paths(request)
    with transaction.atomic():
        for item in request.items.select_related("category", "content_type"):
            DestructionRecord.objects.create(
                request=request,
                category_code=item.category.code,
                data_type=item.category.name_ar,
                kind=item.kind,
                object_ref=item.object_ref,
                engagement_number=request.engagement_number,
                method=DESTRUCTION_METHOD,
                destroyed_at=timezone.now(),
                executor=executor,
                approver=request.approver,
                requested_by=request.requested_by,
            )
        _delete_item_rows(request)
        request.status = DestructionRequest.Status.EXECUTED
        request.executor = executor
        request.executed_at = timezone.now()
        request.method = DESTRUCTION_METHOD
        request.save()
        notify_destruction_step(request, "execute", actor=executor)

    def _remove_files():
        import os

        for path in file_paths:
            try:
                if path and os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass

    transaction.on_commit(_remove_files)
    audit_record(
        "destruction.execute",
        actor=executor,
        object_type="retention.DestructionRequest",
        object_id=str(request.pk),
        engagement_number=request.engagement_number,
        method=DESTRUCTION_METHOD,
        records=request.records.count(),
    )
    return request
