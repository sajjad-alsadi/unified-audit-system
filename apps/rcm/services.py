"""خدمات مكتبة قوالب RCM (M8-01/02) — فصل المهام وفق D-17 و§9.3."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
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


def add_risk(user, version, sequence, title_ar, description=""):
    _ensure_editable(version)
    return RcmRisk.objects.create(
        version=version,
        sequence=sequence,
        title_ar=(title_ar or "").strip(),
        description=description or "",
    )


def add_control(user, risk, sequence, title_ar, description=""):
    _ensure_editable(risk.version)
    return RcmControl.objects.create(
        risk=risk,
        sequence=sequence,
        title_ar=(title_ar or "").strip(),
        description=description or "",
    )


def add_procedure(user, control, sequence, description):
    _ensure_editable(control.risk.version)
    return RcmTestProcedure.objects.create(
        control=control,
        sequence=sequence,
        description=(description or "").strip(),
    )


def _ensure_editable(version):
    if version.is_frozen:
        raise ValidationError(_("النسخة المعتمدة مجمّدة — أي تعديل يعني إصداراً جديداً."))


def submit_review(version, user):
    if version.state != VersionState.DRAFT:
        raise ValueError(_("تُرسل للمراجعة النسخ المسودة فقط."))
    if version.template.is_deleted:
        raise ValueError(_("القالب محذوف."))
    version.state = VersionState.UNDER_REVIEW
    version.save()
    record(
        "rcm_version_submitted",
        actor=user,
        object_type="rcm.RcmTemplateVersion",
        object_id=version.pk,
        version_no=version.version_no,
    )
    return version


def record_review(version, user):
    if version.state != VersionState.UNDER_REVIEW:
        raise ValueError(_("تُراجَع النسخ قيد المراجعة فقط."))
    if version.created_by_id == user.pk:
        raise PermissionDenied(_("لا يراجع المنشئ نسخته (§9.3)."))
    version.state = VersionState.REVIEWED
    version.reviewed_by = user
    version.save()
    record(
        "rcm_version_reviewed",
        actor=user,
        object_type="rcm.RcmTemplateVersion",
        object_id=version.pk,
        version_no=version.version_no,
    )
    return version


def approve_version(version, user):
    if version.state != VersionState.REVIEWED:
        raise ValueError(_("تُعتمد النسخ المُراجعة فقط."))
    if version.created_by_id == user.pk:
        raise PermissionDenied(_("لا يعتمد المنشئ قالبه (D-17)."))
    version.state = VersionState.APPROVED
    version.approved_by = user
    version.approved_at = timezone.now()
    version.effective_from = timezone.localdate()
    version.save()
    record(
        "rcm_version_approved",
        actor=user,
        object_type="rcm.RcmTemplateVersion",
        object_id=version.pk,
        version_no=version.version_no,
        effective_from=str(version.effective_from),
    )
    return version


def new_draft_from(version, user):
    """إصدار مسودة جديدة من نسخة معتمدة — النسخة المعتمدة تبقى مجمّدة."""
    if not version.is_frozen:
        raise ValueError(_("يُشتق الإصدار الجديد من نسخة معتمدة فقط."))
    with transaction.atomic():
        next_no = version.version_no + 1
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
            )
            for control in risk.controls.all():
                new_control = RcmControl.objects.create(
                    risk=new_risk,
                    sequence=control.sequence,
                    title_ar=control.title_ar,
                    description=control.description,
                )
                for procedure in control.procedures.all():
                    RcmTestProcedure.objects.create(
                        control=new_control,
                        sequence=procedure.sequence,
                        description=procedure.description,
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
    """نسخ عميق لجداول المهمة بمرجع المصدر — تحديث القالب لا يمس المهام السابقة."""
    if not version.is_frozen:
        raise ValueError(_("تُنسخ إلى المهمة النسخ المعتمدة فقط."))
    if EngagementRisk.objects.filter(engagement=engagement, source_risk__version=version).exists():
        raise ValueError(_("هذه النسخة منسوخة مسبقاً إلى هذه المهمة."))
    with transaction.atomic():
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


def link_work_program_procedure(work_program_procedure, engagement_procedure):
    """مفتاح اختياري من إجراء برنامج العمل إلى إجراء الاختبار المنسوخ (M8-02)."""
    from apps.rcm.models import link_work_program_procedure as _link

    return _link(work_program_procedure, engagement_procedure)


def link_finding(user, finding, control):
    """ربط ملاحظة بضابط المهمة — ويُمنع الربط بضابط خارج صلاحية الوصول."""
    if finding.engagement_id != control.engagement_id:
        raise ValidationError(_("لا يُربط أحد بضابط من مهمة أخرى."))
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


def unlink_finding(user, link):
    link.delete()
    record(
        "rcm_finding_unlinked",
        actor=user,
        object_type="rcm.FindingControlLink",
        object_id=link.pk,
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
