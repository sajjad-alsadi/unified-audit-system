"""خدمات مكتبة قوالب RCM (M8-01/02) — فصل المهام وفق D-17 و§9.3."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.auditlog.service import record
from apps.rcm.models import (
    EngagementControl,
    EngagementProcedure,
    EngagementRisk,
    FindingControlLink,
    RcmControl,
    RcmRisk,
    RcmTemplate,
    RcmTemplateVersion,
    RcmTestProcedure,
    VersionState,
)


def create_template(user, title_ar, audit_type, description=""):
    title_ar = (title_ar or "").strip()
    if not title_ar:
        raise ValueError(_("عنوان القالب مطلوب."))
    with transaction.atomic():
        template = RcmTemplate.objects.create(
            title_ar=title_ar,
            audit_type=audit_type,
            description=description or "",
            created_by=user,
        )
        version = RcmTemplateVersion.objects.create(template=template, created_by=user)
        record(
            "rcm_template_created",
            actor=user,
            object_type="rcm.RcmTemplate",
            object_id=template.pk,
            version_no=version.version_no,
        )
    return template, version


EDITABLE_STATES = frozenset({VersionState.DRAFT})


def _locked_version(version):
    """يقفل صف النسخة داخل المعاملة الجارية لإعادة فحص حالتها قبل أي تعديل أو انتقال (ع-01، ع-04)."""
    return RcmTemplateVersion.objects.select_for_update().get(pk=version.pk)


def _ensure_editable(version):
    """المحتوى يُعدَّل في المسودة وحدها؛ بعد التقديم للمراجعة يُجمَّد حتى يُعاد للمسودة (ع-04، PRD 9.3)."""
    if version.is_frozen:
        raise ValidationError(_("النسخة المعتمدة مجمّدة — أي تعديل يعني إصداراً جديداً."))
    if version.state not in EDITABLE_STATES:
        raise ValidationError(_("لا يُعدَّل محتوى النسخة بعد تقديمها للمراجعة؛ يُعدَّل في المسودة فقط."))


def _record_content_added(user, version, obj, kind, sequence):
    record(
        "rcm_content_added",
        actor=user,
        object_type=f"rcm.{type(obj).__name__}",
        object_id=obj.pk,
        version_id=str(version.pk),
        version_no=version.version_no,
        kind=kind,
        sequence=sequence,
    )


def add_risk(user, version, sequence, title_ar, description=""):
    with transaction.atomic():
        version = _locked_version(version)
        _ensure_editable(version)
        risk = RcmRisk.objects.create(
            version=version,
            sequence=sequence,
            title_ar=(title_ar or "").strip(),
            description=description or "",
            created_by=user,
        )
        _record_content_added(user, version, risk, "risk", sequence)
    return risk


def add_control(user, risk, sequence, title_ar, description=""):
    with transaction.atomic():
        version = _locked_version(risk.version)
        _ensure_editable(version)
        control = RcmControl.objects.create(
            risk=risk,
            sequence=sequence,
            title_ar=(title_ar or "").strip(),
            description=description or "",
            created_by=user,
        )
        _record_content_added(user, version, control, "control", sequence)
    return control


def add_procedure(user, control, sequence, description):
    with transaction.atomic():
        version = _locked_version(control.risk.version)
        _ensure_editable(version)
        procedure = RcmTestProcedure.objects.create(
            control=control,
            sequence=sequence,
            description=(description or "").strip(),
            created_by=user,
        )
        _record_content_added(user, version, procedure, "procedure", sequence)
    return procedure


def _content_author_ids(version):
    """معرّفات كل من أضاف خطراً أو ضابطاً أو إجراءً إلى النسخة (صفوف بلا منشئ مسجّل تُستبعد)."""
    authors = set(RcmRisk.objects.filter(version=version).values_list("created_by", flat=True))
    authors |= set(RcmControl.objects.filter(risk__version=version).values_list("created_by", flat=True))
    authors |= set(
        RcmTestProcedure.objects.filter(control__risk__version=version).values_list("created_by", flat=True)
    )
    authors.discard(None)
    return authors


def _sync(target, locked, fields):
    for field in fields:
        setattr(target, field, getattr(locked, field))


_TRANSITION_FIELDS = ("state", "submitted_by_id", "reviewed_by_id", "approved_by_id", "approved_at", "effective_from")


def submit_review(version, user):
    with transaction.atomic():
        locked = _locked_version(version)
        if locked.state != VersionState.DRAFT:
            raise ValueError(_("تُرسل للمراجعة النسخ المسودة فقط."))
        if locked.template.is_deleted:
            raise ValueError(_("القالب محذوف."))
        locked.state = VersionState.UNDER_REVIEW
        locked.submitted_by = user
        locked.save()
        record(
            "rcm_version_submitted",
            actor=user,
            object_type="rcm.RcmTemplateVersion",
            object_id=locked.pk,
            version_no=locked.version_no,
        )
    _sync(version, locked, _TRANSITION_FIELDS)
    return version


def record_review(version, user):
    with transaction.atomic():
        locked = _locked_version(version)
        if locked.state != VersionState.UNDER_REVIEW:
            raise ValueError(_("تُراجَع النسخ قيد المراجعة فقط."))
        if locked.created_by_id == user.pk:
            raise PermissionDenied(_("لا يراجع المنشئ نسخته."))
        if user.pk in _content_author_ids(locked) or locked.submitted_by_id == user.pk:
            raise PermissionDenied(_("لا يستطيع أحد اعتماد عمل أنجزه بنفسه (فصل المهام)."))
        locked.state = VersionState.REVIEWED
        locked.reviewed_by = user
        locked.save()
        record(
            "rcm_version_reviewed",
            actor=user,
            object_type="rcm.RcmTemplateVersion",
            object_id=locked.pk,
            version_no=locked.version_no,
        )
    _sync(version, locked, _TRANSITION_FIELDS)
    return version


def return_to_draft(version, user, reason):
    """يعيد المراجع نسخة مقدَّمة للمراجعة إلى المسودة لتعديل محتواها (under_review ← draft).

    السبب إلزامي ويُسجَّل في حدث التدقيق داخل المعاملة نفسها؛ ولا يعيد المنشئ أو المقدِّم أو من أضاف
    محتوى النسخة عملاً أنجزه بنفسه (فصل المهام، PRD 9.3).
    """
    reason = (reason or "").strip()
    if not reason:
        raise ValueError(_("سبب الإعادة إلى المسودة مطلوب."))
    with transaction.atomic():
        locked = _locked_version(version)
        if locked.state != VersionState.UNDER_REVIEW:
            raise ValueError(_("تُعاد إلى المسودة النسخ قيد المراجعة فقط."))
        if (
            locked.created_by_id == user.pk
            or locked.submitted_by_id == user.pk
            or user.pk in _content_author_ids(locked)
        ):
            raise PermissionDenied(_("لا يستطيع أحد اعتماد عمل أنجزه بنفسه (فصل المهام)."))
        locked.state = VersionState.DRAFT
        locked.save()
        record(
            "rcm_version_returned_to_draft",
            actor=user,
            object_type="rcm.RcmTemplateVersion",
            object_id=locked.pk,
            version_no=locked.version_no,
            reason=reason,
        )
    _sync(version, locked, _TRANSITION_FIELDS)
    return version


def approve_version(version, user):
    with transaction.atomic():
        locked = _locked_version(version)
        if locked.state != VersionState.REVIEWED:
            raise ValueError(_("تُعتمد النسخ المُراجعة فقط."))
        if locked.created_by_id == user.pk:
            raise PermissionDenied(_("لا يعتمد المنشئ قالبه."))
        if (
            locked.reviewed_by_id == user.pk
            or locked.submitted_by_id == user.pk
            or user.pk in _content_author_ids(locked)
        ):
            raise PermissionDenied(_("لا يستطيع أحد اعتماد عمل أنجزه بنفسه (فصل المهام)."))
        locked.state = VersionState.APPROVED
        locked.approved_by = user
        locked.approved_at = timezone.now()
        locked.effective_from = timezone.localdate()
        locked.save()
        record(
            "rcm_version_approved",
            actor=user,
            object_type="rcm.RcmTemplateVersion",
            object_id=locked.pk,
            version_no=locked.version_no,
            effective_from=str(locked.effective_from),
        )
    _sync(version, locked, _TRANSITION_FIELDS)
    return version


def new_draft_from(version, user):
    """إصدار مسودة جديدة من نسخة معتمدة — النسخة المعتمدة تبقى مجمّدة."""
    with transaction.atomic():
        version = _locked_version(version)
        if not version.is_frozen:
            raise ValueError(_("يُشتق الإصدار الجديد من نسخة معتمدة فقط."))
        # ن-45: الرقم التالي = أكبر رقم في القالب + 1 تحت قفل صف القالب (لا version_no + 1 الذي يتصادم
        # حين تُشتق مسودتان من النسخة نفسها أو تُشتق مسودة من نسخة غير الأحدث)
        RcmTemplate.objects.select_for_update().get(pk=version.template_id)
        next_no = (
            RcmTemplateVersion.objects.filter(template_id=version.template_id).aggregate(
                top=models.Max("version_no")
            )["top"]
            + 1
        )
        draft = RcmTemplateVersion.objects.create(
            template=version.template,
            version_no=next_no,
            created_by=user,
        )
        for risk in version.risks.all():
            new_risk = RcmRisk.objects.create(
                version=draft,
                sequence=risk.sequence,
                title_ar=risk.title_ar,
                description=risk.description,
                created_by=user,
            )
            for control in risk.controls.all():
                new_control = RcmControl.objects.create(
                    risk=new_risk,
                    sequence=control.sequence,
                    title_ar=control.title_ar,
                    description=control.description,
                    created_by=user,
                )
                for procedure in control.procedures.all():
                    RcmTestProcedure.objects.create(
                        control=new_control,
                        sequence=procedure.sequence,
                        description=procedure.description,
                        created_by=user,
                    )
        record(
            "rcm_version_new_draft",
            actor=user,
            object_type="rcm.RcmTemplateVersion",
            object_id=draft.pk,
            source_version_no=version.version_no,
            version_no=next_no,
        )
    return draft


def copy_to_engagement(version, engagement, user):
    """نسخ عميق لجداول المهمة بمرجع المصدر — تحديث القالب لا يمس المهام السابقة.

    م-27: نوع تدقيق القالب يطابق نوع المهمة، ومصفوفة واحدة للمهمة (لا نسخة ثانية من قالب آخر
    أو من إصدار آخر)، والقالب غير محذوف؛ الفحوص على الصفوف المقفلة.
    """
    from apps.engagements.models import Engagement

    with transaction.atomic():
        # قفل صف المهمة يسلسل النسخ المتزامن فلا يتكرر النسخ بضغطتين
        engagement = Engagement.objects.select_for_update().get(pk=engagement.pk)
        version = RcmTemplateVersion.objects.select_for_update().select_related("template").get(pk=version.pk)
        if not version.is_frozen:
            raise ValueError(_("تُنسخ إلى المهمة النسخ المعتمدة فقط."))
        if version.template.is_deleted:
            raise ValueError(_("القالب محذوف."))
        if version.template.audit_type != engagement.engagement_type:
            raise ValueError(_("نوع تدقيق القالب لا يطابق نوع المهمة."))
        if EngagementRisk.objects.filter(engagement=engagement, source_risk__version=version).exists():
            raise ValueError(_("هذه النسخة منسوخة مسبقاً إلى هذه المهمة."))
        if EngagementRisk.objects.filter(engagement=engagement).exists():
            raise ValueError(_("للمهمة مصفوفة منسوخة مسبقاً — لا تُنسخ مصفوفة ثانية إلى المهمة نفسها."))
        for risk in version.risks.select_related("version"):
            new_risk = EngagementRisk.objects.create(
                engagement=engagement,
                source_risk=risk,
                sequence=risk.sequence,
                title_ar=risk.title_ar,
                description=risk.description,
            )
            for control in risk.controls.all():
                new_control = EngagementControl.objects.create(
                    engagement=engagement,
                    risk=new_risk,
                    source_control=control,
                    sequence=control.sequence,
                    title_ar=control.title_ar,
                    description=control.description,
                )
                for procedure in control.procedures.all():
                    EngagementProcedure.objects.create(
                        engagement=engagement,
                        control=new_control,
                        source_procedure=procedure,
                        sequence=procedure.sequence,
                        description=procedure.description,
                    )
        record(
            "rcm_copied_to_engagement",
            actor=user,
            object_type="rcm.RcmTemplateVersion",
            object_id=version.pk,
            engagement_id=str(engagement.pk),
        )
    return EngagementRisk.objects.filter(engagement=engagement, source_risk__version=version)


def link_work_program_procedure(work_program_procedure, engagement_procedure, user):
    """مفتاح اختياري من إجراء برنامج العمل إلى إجراء الاختبار المنسوخ (M8-02).

    م-27: الربط تعديل على برنامج العمل — يُمنع على البرنامج المعتمد (يُعاد إلى المسودة بمساره أولاً)،
    ويُسجَّل حدث work_program_updated داخل المعاملة نفسها، ويصير الرابط مساهماً لا يعتمد البرنامج (9.3).
    """
    from apps.engagements.models import ProgramStatus, WorkProgram, WorkProgramProcedure
    from apps.rcm.models import link_work_program_procedure as _link

    with transaction.atomic():
        locked = WorkProgramProcedure.objects.select_for_update().get(pk=work_program_procedure.pk)
        program = WorkProgram.objects.select_for_update().select_related("engagement").get(pk=locked.work_program_id)
        if locked.is_deleted:
            raise ValidationError(_("إجراء برنامج العمل محذوف."))
        if program.status == ProgramStatus.APPROVED:
            raise ValidationError(
                _("برنامج العمل معتمد — لا يُعدَّل ربط إجراءاته إلا بعد إعادته إلى المسودة.")
            )
        previous_id = locked.rcm_procedure_id
        locked.updated_by = user
        locked.save(update_fields=["updated_by", "updated_at"])
        _link(locked, engagement_procedure)
        record(
            "work_program_updated",
            actor=user,
            object_type="WorkProgramProcedure",
            object_id=locked.pk,
            engagement_number=program.engagement.engagement_number,
            sequence=locked.sequence,
            rcm_procedure_id=str(engagement_procedure.pk),
            previous_rcm_procedure_id=str(previous_id) if previous_id else None,
        )
    work_program_procedure.rcm_procedure = locked.rcm_procedure
    work_program_procedure.updated_by = user
    return work_program_procedure


def link_finding(user, finding, control):
    """ربط ملاحظة بضابط المهمة — ويُمنع الربط بضابط خارج صلاحية الوصول."""
    if finding.engagement_id != control.engagement_id:
        raise ValidationError(_("لا يُربط أحد بضابط من مهمة أخرى."))
    with transaction.atomic():
        EngagementControl.objects.select_for_update().get(pk=control.pk)
        if FindingControlLink.objects.filter(finding=finding, control=control).exists():
            raise ValidationError(_("الربط موجود مسبقاً."))
        link = FindingControlLink.objects.create(finding=finding, control=control, created_by=user)
        record(
            "rcm_finding_linked",
            actor=user,
            object_type="rcm.FindingControlLink",
            object_id=link.pk,
            finding_id=str(finding.pk),
            control_id=str(control.pk),
        )
    return link


def unlink_finding(user, link, engagement=None):
    """فك الربط؛ إن مُرّرت المهمة يُرفض ربط لا يخصها (ع-07)."""
    with transaction.atomic():
        locked = FindingControlLink.objects.select_for_update().select_related("finding", "control").get(pk=link.pk)
        if locked.finding.engagement_id != locked.control.engagement_id:
            raise PermissionDenied
        if engagement is not None and locked.control.engagement_id != engagement.pk:
            raise PermissionDenied
        link_pk = locked.pk
        locked.delete()
        record(
            "rcm_finding_unlinked",
            actor=user,
            object_type="rcm.FindingControlLink",
            object_id=link_pk,
        )


def failure_report():
    """الضوابط الأكثر إخفاقاً وتكراراً عبر استعلامات تجميعية (M8-01/02)."""
    from django.db.models import Count, Q

    from apps.findings.models import Status

    controls = (
        EngagementControl.objects.annotate(
            findings_count=Count("finding_links", distinct=True),
            open_findings=Count(
                "finding_links",
                filter=~Q(finding_links__finding__status=Status.CLOSED),
                distinct=True,
            ),
            repeated_findings=Count(
                "finding_links",
                filter=Q(finding_links__finding__is_repeat=True),
                distinct=True,
            ),
        )
        .select_related("engagement")
        .order_by("-findings_count", "-repeated_findings", "engagement__engagement_year")
    )
    return controls
