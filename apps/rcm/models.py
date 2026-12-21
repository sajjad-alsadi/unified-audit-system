"""مكتبة قوالب RCM (M8-01/02) — قرار D-17.

قالب ← نسخة مجمّدة عند الاعتماد ← نسخ عميق إلى جداول المهمة بمرجع المصدر،
وصلاحيات مفصولة `rcm.author`/`rcm.review`/`rcm.approve` (لا يعتمد المنشئ
قالبَه)، وعلاقة متعددة ملاحظة↔ضابط، ومفتاح اختياري من إجراء برنامج العمل
إلى إجراء الاختبار المنسوخ.
"""

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.engagements.models import Engagement, WorkProgramProcedure
from apps.findings.models import Finding
from apps.planning.models import AuditType


class VersionState(models.TextChoices):
    DRAFT = "draft", _("مسودة")
    UNDER_REVIEW = "under_review", _("قيد المراجعة")
    REVIEWED = "reviewed", _("مُراجعة")
    APPROVED = "approved", _("معتمدة")


STATE_TRANSITIONS = {
    VersionState.DRAFT: {VersionState.UNDER_REVIEW},
    VersionState.UNDER_REVIEW: {VersionState.REVIEWED, VersionState.DRAFT},
    VersionState.REVIEWED: {VersionState.APPROVED, VersionState.UNDER_REVIEW},
    VersionState.APPROVED: set(),
}


class RcmTemplate(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title_ar = models.CharField(max_length=200)
    audit_type = models.CharField(max_length=32, choices=AuditType.choices)
    description = models.TextField(blank=True)
    is_deleted = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="rcm_templates_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title_ar


def _frozen_guard(version):
    if version.state == VersionState.APPROVED:
        raise ValidationError(_("النسخة المعتمدة مجمّدة — أي تعديل يعني إصداراً جديداً."))


class RcmTemplateVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    template = models.ForeignKey(
        RcmTemplate,
        on_delete=models.PROTECT,
        related_name="versions",
    )
    version_no = models.PositiveIntegerField(default=1)
    state = models.CharField(
        max_length=16,
        choices=VersionState.choices,
        default=VersionState.DRAFT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="rcm_versions_created",
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="rcm_versions_submitted",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="rcm_versions_reviewed",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="rcm_versions_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    effective_from = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["template", "-version_no"]
        constraints = [
            models.UniqueConstraint(
                fields=["template", "version_no"],
                name="uniq_rcm_version_no_per_template",
            ),
            models.CheckConstraint(
                check=~models.Q(approved_by=models.F("created_by")),
                name="rcm_version_approver_differs_from_creator",
            ),
            models.CheckConstraint(
                check=~models.Q(approved_by=models.F("reviewed_by")),
                name="rcm_version_approver_differs_from_reviewer",
            ),
        ]

    def __str__(self):
        return f"{self.template} — إصدار {self.version_no} ({self.get_state_display()})"

    @property
    def is_frozen(self):
        return self.state == VersionState.APPROVED

    def save(self, *args, **kwargs):
        if not self._state.adding:
            old = RcmTemplateVersion.objects.get(pk=self.pk)
            if old.approved_at is not None and (
                old.state != self.state
                or old.approved_by_id != self.approved_by_id
                or old.approved_at != self.approved_at
                or old.effective_from != self.effective_from
                or old.template_id != self.template_id
                or old.version_no != self.version_no
                or old.created_by_id != self.created_by_id
            ):
                raise ValidationError(_("النسخة المعتمدة مجمّدة — أي تعديل يعني إصداراً جديداً."))
            if old.state != self.state and self.state not in STATE_TRANSITIONS.get(old.state, set()):
                raise ValidationError(_("انتقال حالة نسخة القالب غير مسموح وفق المسار المعتمد."))
        super().save(*args, **kwargs)


class RcmRisk(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(
        RcmTemplateVersion,
        on_delete=models.PROTECT,
        related_name="risks",
    )
    sequence = models.PositiveIntegerField()
    title_ar = models.CharField(max_length=300)
    description = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    class Meta:
        ordering = ["version", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["version", "sequence"],
                name="uniq_rcm_risk_sequence_per_version",
            ),
        ]

    def __str__(self):
        return f"{self.version} — خ{self.sequence} {self.title_ar}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            _frozen_guard(self.version)
        super().save(*args, **kwargs)


class RcmControl(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    risk = models.ForeignKey(
        RcmRisk,
        on_delete=models.PROTECT,
        related_name="controls",
    )
    sequence = models.PositiveIntegerField()
    title_ar = models.CharField(max_length=300)
    description = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    class Meta:
        ordering = ["risk", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["risk", "sequence"],
                name="uniq_rcm_control_sequence_per_risk",
            ),
        ]

    def __str__(self):
        return f"{self.risk} — ض{self.sequence} {self.title_ar}"

    @property
    def version(self):
        return self.risk.version

    def save(self, *args, **kwargs):
        if not self._state.adding:
            _frozen_guard(self.risk.version)
        super().save(*args, **kwargs)


class RcmTestProcedure(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    control = models.ForeignKey(
        RcmControl,
        on_delete=models.PROTECT,
        related_name="procedures",
    )
    sequence = models.PositiveIntegerField()
    description = models.CharField(max_length=500)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    class Meta:
        ordering = ["control", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["control", "sequence"],
                name="uniq_rcm_procedure_sequence_per_control",
            ),
        ]

    def __str__(self):
        return f"{self.control} — إ{self.sequence}"

    @property
    def version(self):
        return self.control.risk.version

    def save(self, *args, **kwargs):
        if not self._state.adding:
            _frozen_guard(self.control.risk.version)
        super().save(*args, **kwargs)


class EngagementRisk(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    engagement = models.ForeignKey(
        Engagement,
        on_delete=models.PROTECT,
        related_name="rcm_risks",
    )
    source_risk = models.ForeignKey(
        RcmRisk,
        on_delete=models.PROTECT,
        related_name="engagement_copies",
    )
    sequence = models.PositiveIntegerField()
    title_ar = models.CharField(max_length=300)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["engagement", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["engagement", "source_risk"],
                name="uniq_rcm_engagement_risk_source",
            ),
        ]

    def __str__(self):
        return f"{self.engagement} — خ{self.sequence} {self.title_ar}"


class EngagementControl(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    engagement = models.ForeignKey(
        Engagement,
        on_delete=models.PROTECT,
        related_name="rcm_controls",
    )
    risk = models.ForeignKey(
        EngagementRisk,
        on_delete=models.PROTECT,
        related_name="controls",
    )
    source_control = models.ForeignKey(
        RcmControl,
        on_delete=models.PROTECT,
        related_name="engagement_copies",
    )
    sequence = models.PositiveIntegerField()
    title_ar = models.CharField(max_length=300)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["engagement", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["engagement", "source_control"],
                name="uniq_rcm_engagement_control_source",
            ),
        ]

    def __str__(self):
        return f"{self.engagement} — ض{self.sequence} {self.title_ar}"


class EngagementProcedure(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    engagement = models.ForeignKey(
        Engagement,
        on_delete=models.PROTECT,
        related_name="rcm_procedures",
    )
    control = models.ForeignKey(
        EngagementControl,
        on_delete=models.PROTECT,
        related_name="procedures",
    )
    source_procedure = models.ForeignKey(
        RcmTestProcedure,
        on_delete=models.PROTECT,
        related_name="engagement_copies",
    )
    sequence = models.PositiveIntegerField()
    description = models.CharField(max_length=500)

    class Meta:
        ordering = ["engagement", "sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["engagement", "source_procedure"],
                name="uniq_rcm_engagement_procedure_source",
            ),
        ]

    def __str__(self):
        return f"{self.engagement} — إ{self.sequence}"


class FindingControlLink(models.Model):
    """علاقة متعددة ملاحظة↔ضابط (أكثر من ملاحظة لضابط والعكس)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    finding = models.ForeignKey(
        Finding,
        on_delete=models.PROTECT,
        related_name="control_links",
    )
    control = models.ForeignKey(
        EngagementControl,
        on_delete=models.PROTECT,
        related_name="finding_links",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="rcm_finding_links_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["finding", "control"],
                name="uniq_rcm_finding_control_link",
            ),
        ]

    def __str__(self):
        return f"{self.finding} ↔ {self.control}"


def link_work_program_procedure(work_program_procedure, engagement_procedure):
    """مفتاح اختياري من إجراء برنامج العمل إلى إجراء الاختبار المنسوخ (M8-02)."""
    if engagement_procedure.engagement_id != work_program_procedure.work_program.engagement_id:
        raise ValidationError(_("لا يُربط إجراء برنامج العمل إلا بإجراء اختبار من نفس المهمة."))
    work_program_procedure.rcm_procedure = engagement_procedure
    work_program_procedure.save(update_fields=["rcm_procedure", "updated_at"])
    return work_program_procedure
