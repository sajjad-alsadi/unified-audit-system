import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import Division
from apps.planning.models import AuditMethod, AuditType, Quarter


class EngagementStatus(models.TextChoices):
    PLANNED = "planned", _("مخططة")
    IN_PROGRESS = "in_progress", _("قيد التنفيذ")
    UNDER_REVIEW = "under_review", _("قيد المراجعة")
    REPORTING = "reporting", _("التقرير")
    COMPLETED = "completed", _("مكتملة")
    CANCELLED = "cancelled", _("ملغاة")


STATUS_TRANSITIONS = {
    EngagementStatus.PLANNED: {EngagementStatus.IN_PROGRESS, EngagementStatus.CANCELLED},
    EngagementStatus.IN_PROGRESS: {EngagementStatus.UNDER_REVIEW, EngagementStatus.CANCELLED},
    EngagementStatus.UNDER_REVIEW: {EngagementStatus.REPORTING, EngagementStatus.IN_PROGRESS},
    EngagementStatus.REPORTING: {EngagementStatus.COMPLETED},
    EngagementStatus.COMPLETED: set(),
    EngagementStatus.CANCELLED: set(),
}

TEAM_ROLES = {
    "auditor",
    "supervisor",
    "head",
}


class AppendOnlyQuerySet(models.QuerySet):
    def update(self, *args, **kwargs):
        raise ValidationError(_("إقرارات الاستقلالية إلحاقية ولا تقبل التحديث المجمَّع."))

    def delete(self):
        raise ValidationError(_("إقرارات الاستقلالية إلحاقية ولا تقبل الحذف المجمَّع."))


def next_sequence(year):
    return (Engagement.objects.filter(engagement_year=year).order_by("-sequence").values_list("sequence", flat=True).first() or 0) + 1


class Engagement(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    engagement_year = models.PositiveIntegerField()
    sequence = models.PositiveIntegerField()
    engagement_number = models.CharField(max_length=32, unique=True, editable=False)
    quarter = models.CharField(max_length=8, choices=Quarter.choices)
    is_unscheduled = models.BooleanField(default=False)
    plan_item = models.ForeignKey(
        "planning.PlanItem",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="engagements",
    )
    commission_ref = models.CharField(max_length=200, blank=True)
    division = models.CharField(max_length=32, choices=Division.choices)
    title_ar = models.CharField(max_length=300)
    title_en = models.CharField(max_length=300, blank=True)
    linked_entity = models.ForeignKey(
        "universe.AuditableEntity",
        on_delete=models.PROTECT,
        related_name="engagements",
    )
    engagement_type = models.CharField(max_length=32, choices=AuditType.choices)
    audit_method = models.CharField(max_length=32, choices=AuditMethod.choices)
    objective = models.TextField(blank=True)
    scope = models.TextField(blank=True)
    planned_hours = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=32, choices=EngagementStatus.choices, default=EngagementStatus.PLANNED)
    lead_supervisor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="led_engagements",
    )
    cancelled_reason = models.CharField(max_length=300, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    classification = models.CharField(max_length=32, default="secret", blank=False)
    circulation_scope = models.CharField(max_length=32, default="limited_distribution", blank=False)
    is_deleted = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-engagement_year", "sequence"]
        constraints = [
            models.UniqueConstraint(fields=["engagement_year", "sequence"], name="uniq_engagement_year_sequence"),
            models.CheckConstraint(
                condition=models.Q(is_unscheduled=True) | models.Q(plan_item__isnull=False),
                name="chk_engagement_scheduled_requires_plan_item",
            ),
            models.CheckConstraint(
                condition=models.Q(is_unscheduled=False) | ~models.Q(commission_ref=""),
                name="chk_engagement_unscheduled_requires_commission_ref",
            ),
        ]
        indexes = [
            models.Index(fields=["engagement_year", "status", "is_deleted"]),
        ]

    def __str__(self):
        return f"{self.engagement_number} — {self.title_ar}"

    @property
    def quarter_number(self):
        return int(self.quarter[1])

    def clean(self):
        errors = {}
        if self.is_unscheduled and not self.commission_ref.strip():
            errors["commission_ref"] = _("مرجع التكليف إلزامي للمهمة غير المجدولة.")
        if not self.is_unscheduled and self.plan_item_id is None:
            errors["plan_item"] = _("بند الخطة إلزامي للمهمة المجدولة.")
        if self.is_unscheduled and self.plan_item_id is not None:
            errors["plan_item"] = _("لا يُربط بند خطة بالمهمة غير المجدولة.")
        if self.status == EngagementStatus.CANCELLED and not self.cancelled_reason.strip():
            errors["cancelled_reason"] = _("سبب الإلغاء إلزامي.")
        if errors:
            raise ValidationError(errors)

    def _check_start_gate(self):
        program = getattr(self, "work_program", None)
        if program is None or program.status != ProgramStatus.APPROVED:
            raise ValidationError(_("لا يبدأ تنفيذ المهمة قبل اعتماد برنامج العمل."))
        members_count = self.members.count()
        if members_count == 0:
            raise ValidationError(_("لا يبدأ تنفيذ المهمة قبل إسناد فريق المهمة."))
        declared_count = self.members.filter(independence_declarations__isnull=False).count()
        if declared_count < members_count:
            raise ValidationError(_("لا يبدأ تنفيذ المهمة قبل إقرار استقلالية كل أعضاء الفريق."))

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.status != EngagementStatus.PLANNED:
                raise ValidationError(_("تُنشأ المهمة مخططة فقط؛ الانتقالات عبر مسار دورة الحياة."))
        else:
            old = Engagement.objects.get(pk=self.pk)
            if old.status != self.status and self.status not in STATUS_TRANSITIONS.get(old.status, set()):
                raise ValidationError(_("انتقال حالة غير مصرّح به في دورة حياة المهمة."))
            if old.status == EngagementStatus.PLANNED and self.status == EngagementStatus.IN_PROGRESS:
                self._check_start_gate()
        self.clean()
        if self.status == EngagementStatus.IN_PROGRESS and self.started_at is None:
            self.started_at = timezone.now()
        if self.status == EngagementStatus.COMPLETED and self.completed_at is None:
            self.completed_at = timezone.now()
        self.engagement_number = f"{self.sequence}-{self.quarter_number}-{self.engagement_year}"
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        type(self).objects.filter(pk=self.pk).update(is_deleted=True, updated_at=timezone.now())


class EngagementMember(models.Model):
    class TeamRole(models.TextChoices):
        MEMBER = "member", _("عضو فريق")
        LEAD_SUPERVISOR = "lead_supervisor", _("مسؤول الشعبة المشرف")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    engagement = models.ForeignKey(
        Engagement,
        on_delete=models.PROTECT,
        related_name="members",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="engagement_memberships",
    )
    role_in_team = models.CharField(max_length=32, choices=TeamRole.choices, default=TeamRole.MEMBER)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    assigned_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["engagement", "assigned_at"]
        constraints = [
            models.UniqueConstraint(fields=["engagement", "user"], name="uniq_engagement_member"),
        ]

    def __str__(self):
        return f"{self.engagement.engagement_number} — {self.user.username}"

    def clean(self):
        if self.user_id is None:
            return
        role_code = self.user.role.code if self.user.role else None
        if role_code not in TEAM_ROLES:
            raise ValidationError({"user": _("أعضاء الفريق من منتسبي القسم فقط (مدقق أو مسؤول شعبة أو مدير).")})

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class IndependenceDeclaration(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    engagement = models.ForeignKey(
        Engagement,
        on_delete=models.PROTECT,
        related_name="independence_declarations",
    )
    member = models.ForeignKey(
        EngagementMember,
        on_delete=models.PROTECT,
        related_name="independence_declarations",
    )
    declaration_text = models.TextField()
    no_conflict_confirmed = models.BooleanField(default=False)
    declared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
    )
    declared_at = models.DateTimeField(default=timezone.now)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ["engagement", "declared_at"]
        constraints = [
            models.UniqueConstraint(fields=["engagement", "member"], name="uniq_independence_declaration"),
        ]

    def __str__(self):
        return f"{self.engagement.engagement_number} — {self.member.user.username}"

    def clean(self):
        errors = {}
        if not self.declaration_text.strip():
            errors["declaration_text"] = _("نص إقرار الاستقلالية إلزامي.")
        if not self.no_conflict_confirmed:
            errors["no_conflict_confirmed"] = _("يجب إقرار عدم وجود تضارب مصالح.")
        if self.member_id and self.engagement_id and self.member.engagement_id != self.engagement_id:
            errors["member"] = _("الإقرار يخص عضواً في المهمة نفسها.")
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError(_("إقرار الاستقلالية إلحاقي ولا يقبل التعديل."))
        self.clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("إقرار الاستقلالية إلحاقي ولا يقبل الحذف."))


class ProgramStatus(models.TextChoices):
    DRAFT = "draft", _("مسودة")
    APPROVED = "approved", _("معتمد")


class WorkProgram(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    engagement = models.OneToOneField(
        Engagement,
        on_delete=models.PROTECT,
        related_name="work_program",
    )
    status = models.CharField(max_length=32, choices=ProgramStatus.choices, default=ProgramStatus.DRAFT)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["engagement"]

    def __str__(self):
        return f"{self.engagement.engagement_number} — برنامج العمل"

    def clean(self):
        if self.status == ProgramStatus.APPROVED and not (self.approved_by and self.approved_at):
            raise ValidationError(_("لا يُعتمد برنامج العمل دون تسجيل المعتمِد والتاريخ والوقت."))

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.status != ProgramStatus.DRAFT:
                raise ValidationError(_("يُنشأ برنامج العمل مسودة ويُعتمد عبر مسار الاعتماد."))
        else:
            old = WorkProgram.objects.get(pk=self.pk)
            reverting = getattr(self, "_returning_to_draft", False)
            if old.status == ProgramStatus.APPROVED and self.status != ProgramStatus.APPROVED and not reverting:
                raise ValidationError(_("برنامج العمل المعتمد لا يرتد إلى مسودة."))
        self.clean()
        super().save(*args, **kwargs)

    def return_to_draft(self):
        """يعيد البرنامج المعتمد إلى مسودة تنتظر إعادة الاعتماد بعد تعديل إجراءاته (ع-05، PRD 9.3).

        المسار الوحيد المسموح للارتداد: يمسح المعتمِد ووقت الاعتماد لأن الاعتماد السابق لم يعد يغطي
        النص الجديد؛ الاعتماد السابق يبقى محفوظاً في سجل التدقيق (حدث work_program_approved).
        يُستدعى داخل معاملة المعالج نفسها مع حدث التعديل.
        """
        self.status = ProgramStatus.DRAFT
        self.approved_by = None
        self.approved_at = None
        self._returning_to_draft = True
        try:
            self.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])
        finally:
            self._returning_to_draft = False

    def contributor_ids(self):
        """معرّفات من لا يعتمد البرنامج (فصل المهام، PRD 9.3): منشئ المهمة ومنشئ البرنامج وكل من أضاف إجراءً أو عدّله أو حذفه."""
        ids = {self.engagement.created_by_id, self.created_by_id}
        for created_by_id, updated_by_id in self.procedures.values_list("created_by_id", "updated_by_id"):
            ids.update((created_by_id, updated_by_id))
        ids.discard(None)
        return ids


class WorkProgramProcedure(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    work_program = models.ForeignKey(
        WorkProgram,
        on_delete=models.PROTECT,
        related_name="procedures",
    )
    sequence = models.PositiveIntegerField()
    description = models.CharField(max_length=500)
    rcm_procedure = models.ForeignKey(
        "rcm.EngagementProcedure",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="work_program_procedures",
    )
    is_deleted = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["work_program", "sequence"]
        constraints = [
            models.UniqueConstraint(fields=["work_program", "sequence"], name="uniq_work_program_procedure_sequence"),
        ]

    def __str__(self):
        return f"{self.work_program.engagement.engagement_number} — {self.sequence}"

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.work_program.status == ProgramStatus.APPROVED:
                raise ValidationError(_("برنامج العمل المعتمد لا يقبل إضافة إجراءات إلا بإجراء موثَّق."))
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, by=None, **kwargs):
        """حذف منطقي؛ `by` يسجّل من حذف الإجراء في updated_by ليُستبعد من اعتماد البرنامج (ع-05)."""
        fields = {"is_deleted": True, "updated_at": timezone.now()}
        if by is not None:
            fields["updated_by"] = by
        type(self).objects.filter(pk=self.pk).update(**fields)
