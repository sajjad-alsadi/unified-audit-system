"""سير عمل الإتلاف — M6-03b وفق القرارات D-18..D-21.

- الطالب: حامل retention.review (المعتمد: head عبر retention.approve_destruction؛ المنفِّذ: حامل retention.review).
- فصل المهام: الطالب ≠ المعتمد ≠ المنفِّذ (مختلفون اثنان اثنان).
- وحدة الطلب: دفعة كاملة لكل مهمة (لقطة بنود).
- التنفيذ: حذف صلب بمعاملة واحدة + حذف الملفات بعد إتمام المعاملة، وسجل إتلاف إلحاق فقط.
"""

import logging
import os

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError, RestrictedError

from django.utils import timezone
from django.utils.translation import gettext as _

from apps.auditlog.models import AuditEvent
from apps.auditlog.service import record as audit_record
from apps.engagements.models import Engagement, EngagementStatus
from apps.findings.models import Finding, FollowupRound, Recommendation
from apps.notifications.service import notify_destruction_step
from apps.rcm.models import FindingControlLink
from apps.retention.models import (
    DestructionRecord,
    DestructionRequest,
    DestructionRequestItem,
    RetentionCategory,
)
from apps.responses.models import ManagementResponse, ResponseAttachment
from apps.retention.service import add_years, held_findings_q
from apps.workpapers.models import EvidenceFile, Workpaper

logger = logging.getLogger(__name__)

FINDINGS_RESPONSES = "findings_responses"
WORKPAPERS_EVIDENCE = "workpapers_evidence"
DESTRUCTION_METHOD = "hard_delete_db_and_media"

_KIND_FINDING = "finding"
_KIND_FINDING_CONTROL_LINK = "finding_control_link"
_KIND_RECOMMENDATION = "recommendation"
_KIND_FOLLOWUP = "followup_round"
_KIND_RESPONSE = "management_response"
_KIND_ATTACHMENT = "response_attachment"
_KIND_WORKPAPER = "workpaper"
_KIND_EVIDENCE = "evidence_file"


def _eligible_at(start_point, years):
    return add_years(start_point, years)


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
    return Finding.objects.filter(held_findings_q(), engagement=engagement).exists()


def _require_not_hold_lifter(approver, engagement):
    """من رفع الحجز الرقابي عن ملاحظة في المهمة لا يعتمد إتلاف بنودها (فصل المهام، م-30)."""
    lifted_by = Finding.objects.filter(
        engagement=engagement, regulatory_hold_lifted_by__isnull=False
    ).values_list("regulatory_hold_lifted_by_id", flat=True)
    if approver.pk in set(lifted_by):
        raise ValidationError(
            _("فصل المهام: من رفع الحجز الرقابي عن ملاحظة في المهمة لا يعتمد إتلاف بنودها.")
        )


def _item_specs(engagement, categories_by_code):
    """بنود المهمة الحالية (بدون شرط الأهلية الزمنية) — مطابقة لمرشحي 03a.

    تشمل الملغى منطقياً (is_deleted): الإلغاء المنطقي لا يُسقط مدة الاحتفاظ، وإسقاطه من الدفعة
    يترك صفوفاً أبناء تمنع حذف آبائها (PROTECT) فيبقى الطلب «معتمداً» بلا تنفيذ ممكن (م-29).
    """
    specs = []
    fr = categories_by_code[FINDINGS_RESPONSES]
    wp = categories_by_code[WORKPAPERS_EVIDENCE]
    findings = Finding.objects.filter(engagement=engagement)
    specs += [(FINDINGS_RESPONSES, fr, _KIND_FINDING, obj) for obj in findings]
    # رابط الملاحظة بضابط المهمة (rcm) مفتاح PROTECT على الملاحظة: يدخل الدفعة ويُحذف قبلها، ويبقى
    # الضابط المنسوخ لأنه من سجلات المهمة الباقية.
    specs += [
        (FINDINGS_RESPONSES, fr, _KIND_FINDING_CONTROL_LINK, obj)
        for obj in FindingControlLink.objects.filter(finding__engagement=engagement)
    ]
    specs += [
        (FINDINGS_RESPONSES, fr, _KIND_RECOMMENDATION, obj)
        for obj in Recommendation.objects.filter(finding__engagement=engagement)
    ]
    specs += [
        (FINDINGS_RESPONSES, fr, _KIND_FOLLOWUP, obj)
        for obj in FollowupRound.objects.filter(recommendation__finding__engagement=engagement)
    ]
    specs += [
        (FINDINGS_RESPONSES, fr, _KIND_RESPONSE, obj)
        for obj in ManagementResponse.objects.filter(finding__engagement=engagement)
    ]
    specs += [
        (FINDINGS_RESPONSES, fr, _KIND_ATTACHMENT, obj)
        for obj in ResponseAttachment.objects.filter(response__finding__engagement=engagement)
    ]
    workpapers = Workpaper.objects.filter(procedure__work_program__engagement=engagement)
    specs += [(WORKPAPERS_EVIDENCE, wp, _KIND_WORKPAPER, obj) for obj in workpapers]
    specs += [
        (WORKPAPERS_EVIDENCE, wp, _KIND_EVIDENCE, obj)
        for obj in EvidenceFile.objects.filter(workpaper__in=workpapers)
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


def _locked_request(request):
    """يقفل صف طلب الإتلاف داخل المعاملة الجارية لإعادة فحص حالته قبل أي انتقال (ع-01)."""
    return DestructionRequest.objects.select_for_update().get(pk=request.pk)


def _refresh_from_locked(request, locked):
    for field in ("status", "approver_id", "approved_at", "rejection_reason", "rejected_at", "executor_id", "executed_at", "method"):
        setattr(request, field, getattr(locked, field))


def create_batch_request(engagement, requested_by, now=None, ip=None):
    _require_permission(requested_by, "retention.review", _("الطلب"))
    with transaction.atomic():
        # قفل صف المهمة يسلسل الطلبات المتزامنة فلا تُنشأ دفعتان للمهمة نفسها
        engagement = Engagement.objects.select_for_update().get(pk=engagement.pk)
        items = eligible_items_for_engagement(engagement, now=now)
        request = DestructionRequest(engagement=engagement, engagement_number=engagement.engagement_number, requested_by=requested_by)
        request.save()
        for spec in items:
            DestructionRequestItem.objects.create(request=request, **spec)
        notify_destruction_step(request, "request", actor=requested_by)
        audit_record(
            "destruction.request",
            actor=requested_by,
            ip=ip,
            object_type="retention.DestructionRequest",
            object_id=str(request.pk),
            engagement_number=engagement.engagement_number,
            items=len(items),
        )
    return request


def _reverify(request, now=None):
    """إعادة تحقق إجبارية قبل الاعتماد/التنفيذ — القاعدة المحافظة (D-20).

    الأهلية الزمنية تُفحص دائماً: الواجهات لا تمرّر now فيُستخدم الوقت الحالي (ن-36).
    """
    now = timezone.now() if now is None else now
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
        if now < _eligible_at(engagement.completed_at, category.retention_years):
            raise ValidationError(_("بند لم يستحق بعد انتهاء مدة الاحتفاظ."))
        model = item.content_type.model_class()
        if model is None or not model.objects.filter(pk=item.object_id).exists():
            raise ValidationError(_("بند من الطلب لم يعد موجودًا: %(ref)s.") % {"ref": item.object_ref})


def _assert_deletable(request):
    """تجربة الحذف داخل نقطة حفظ ثم التراجع عنها: تكشف قبل الاعتماد أي سجل خارج الدفعة يحمي
    بنداً منها (PROTECT/RESTRICT) فلا يُعتمد طلب يستحيل تنفيذه (م-29)."""
    savepoint = transaction.savepoint()
    try:
        _delete_item_rows(request)
    except (ProtectedError, RestrictedError, IntegrityError):
        transaction.savepoint_rollback(savepoint)
        raise ValidationError(
            _("سجلات أخرى مرتبطة ببنود الطلب تمنع إتلافها؛ راجع الروابط قبل الاعتماد.")
        )
    transaction.savepoint_rollback(savepoint)


def approve_request(request, approver, now=None, ip=None):
    _require_permission(approver, "retention.approve_destruction", _("الاعتماد"))
    with transaction.atomic():
        locked = _locked_request(request)
        _require_distinct(("approver", approver), ("requestor", locked.requested_by))
        if locked.status != DestructionRequest.Status.REQUESTED:
            raise ValidationError(_("لا يُعتمد إلا طلب في حالة «مطلوب» ولم يُرفض أو يُنفَّذ."))
        _require_not_hold_lifter(approver, locked.engagement)
        _reverify(locked, now=now)
        _assert_deletable(locked)
        locked.status = DestructionRequest.Status.APPROVED
        locked.approver = approver
        locked.approved_at = timezone.now()
        locked.save()
        notify_destruction_step(locked, "approve", actor=approver)
        audit_record(
            "destruction.approve",
            actor=approver,
            ip=ip,
            object_type="retention.DestructionRequest",
            object_id=str(locked.pk),
            engagement_number=locked.engagement_number,
        )
    _refresh_from_locked(request, locked)
    return request


def reject_request(request, rejector, reason, now=None, ip=None):
    _require_permission(rejector, "retention.approve_destruction", _("الرفض"))
    if not reason or not reason.strip():
        raise ValidationError(_("سبب الرفض إلزامي."))
    with transaction.atomic():
        locked = _locked_request(request)
        _require_distinct(("rejector", rejector), ("requestor", locked.requested_by))
        if locked.status != DestructionRequest.Status.REQUESTED:
            raise ValidationError(_("لا يُرفض إلا طلب في حالة «مطلوب»."))
        locked.status = DestructionRequest.Status.REJECTED
        locked.rejection_reason = reason.strip()
        locked.rejected_at = timezone.now()
        locked.save()
        notify_destruction_step(locked, "reject", actor=rejector)
        audit_record(
            "destruction.reject",
            actor=rejector,
            ip=ip,
            object_type="retention.DestructionRequest",
            object_id=str(locked.pk),
            engagement_number=locked.engagement_number,
            reason=reason.strip(),
        )
    _refresh_from_locked(request, locked)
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
        _KIND_FINDING_CONTROL_LINK: FindingControlLink,
        _KIND_FINDING: Finding,
        _KIND_EVIDENCE: EvidenceFile,
        _KIND_WORKPAPER: Workpaper,
    }
    for kind in (
        _KIND_ATTACHMENT,
        _KIND_RESPONSE,
        _KIND_FOLLOWUP,
        _KIND_RECOMMENDATION,
        _KIND_FINDING_CONTROL_LINK,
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


def _remove_files(file_paths, request_pk=None, engagement_number="", executor=None, ip=None):
    """حذف ملفات الدفعة بعد ثبات المعاملة. الفشل لا يُبتلع: يُسجَّل في سجل التطبيق وبحدث تدقيق
    بنتيجة فشل يذكر عدد الملفات الباقية على القرص لمتابعتها يدوياً (ن-38، PRD D4)."""
    failed = 0
    for path in file_paths:
        try:
            if path and os.path.exists(path):
                os.remove(path)
        except OSError:
            failed += 1
            logger.error("تعذّر حذف ملف ضمن تنفيذ طلب الإتلاف %s", request_pk, exc_info=True)
    if failed:
        with transaction.atomic():
            audit_record(
                "destruction.execute",
                actor=executor,
                ip=ip,
                object_type="retention.DestructionRequest",
                object_id=str(request_pk) if request_pk is not None else "",
                result=AuditEvent.RESULT_FAILED,
                engagement_number=engagement_number,
                stage="file_removal",
                files_not_removed=failed,
            )
    return failed


def execute_request(request, executor, now=None, ip=None):
    _require_permission(executor, "retention.review", _("التنفيذ"))
    with transaction.atomic():
        locked = _locked_request(request)
        _require_distinct(
            ("executor", executor), ("requestor", locked.requested_by), ("approver", locked.approver)
        )
        if locked.status != DestructionRequest.Status.APPROVED:
            raise ValidationError(_("لا يُنفَّذ إلا طلب معتمد ولم يُنفَّذ مسبقًا."))
        _reverify(locked, now=now)
        file_paths = _collect_file_paths(locked)
        for item in locked.items.select_related("category", "content_type"):
            DestructionRecord.objects.create(
                request=locked,
                category_code=item.category.code,
                data_type=item.category.name_ar,
                kind=item.kind,
                object_ref=item.object_ref,
                engagement_number=locked.engagement_number,
                method=DESTRUCTION_METHOD,
                destroyed_at=timezone.now(),
                executor=executor,
                approver=locked.approver,
                requested_by=locked.requested_by,
            )
        _delete_item_rows(locked)
        locked.status = DestructionRequest.Status.EXECUTED
        locked.executor = executor
        locked.executed_at = timezone.now()
        locked.method = DESTRUCTION_METHOD
        locked.save()
        notify_destruction_step(locked, "execute", actor=executor)
        audit_record(
            "destruction.execute",
            actor=executor,
            ip=ip,
            object_type="retention.DestructionRequest",
            object_id=str(locked.pk),
            engagement_number=locked.engagement_number,
            method=DESTRUCTION_METHOD,
            records=locked.records.count(),
        )
        # الحذف الفعلي للملفات لا رجعة فيه: يُسجَّل داخل الكتلة فلا يُنفَّذ إلا بعد ثبات حذف الصفوف وسجل
        # الإتلاف وحدث التدقيق معاً؛ إن فشل أيٌّ منها تراجعت المعاملة وبقيت الملفات (ع-01، PRD B7/D4).
        request_pk, engagement_number = locked.pk, locked.engagement_number
        transaction.on_commit(
            lambda: _remove_files(
                file_paths, request_pk=request_pk, engagement_number=engagement_number, executor=executor, ip=ip
            )
        )
    _refresh_from_locked(request, locked)
    return request
