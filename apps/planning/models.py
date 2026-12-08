import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.universe.models import AuditableEntity


class PlanStatus(models.TextChoices):
    DRAFT = "draft", _("مسودة")
    INTERNALLY_APPROVED = "internally_approved", _("معتمدة داخلياً")
    EFFECTIVE = "effective", _("فعّالة")
    ARCHIVED = "archived", _("مؤرشفة")


STATUS_TRANSITIONS = {
    PlanStatus.DRAFT: {PlanStatus.INTERNALLY_APPROVED, PlanStatus.ARCHIVED},
    PlanStatus.INTERNALLY_APPROVED: {PlanStatus.EFFECTIVE, PlanStatus.ARCHIVED},
    PlanStatus.EFFECTIVE: {PlanStatus.ARCHIVED},
    PlanStatus.ARCHIVED: set(),
}


class Quarter(models.TextChoices):
    Q1 = "q1", _("الربع الأول")
    Q2 = "q2", _("الربع الثاني")
    Q3 = "q3", _("الربع الثالث")
    Q4 = "q4", _("الربع الرابع")


class AuditType(models.TextChoices):
    OPERATIONAL = "operational", _("تشغيلي")
    COMPLIANCE = "compliance", _("امتثال")
    FINANCIAL = "financial", _("مالي")
    TECHNICAL = "technical", _("تقني")
    OTHER = "other", _("غير ذلك")


class AuditMethod(models.TextChoices):
    DESK = "desk", _("مكتبي")
    FIELD_VISIT = "field_visit", _("زيارة ميدانية")


class ChangeType(models.TextChoices):
    RESCHEDULE = "reschedule", _("إعادة جدولة")
    ADDITION = "addition", _("إضافة")
    DELETION = "deletion", _("حذف")
    CONTENT_EDIT = "content_edit", _("تعديل محتوى")
    PRIORITY_REORDER = "priority_reorder", _("إعادة ترتيب أولويات")


class MandatoryReference(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=64, unique=True)
    name_ar = models.CharField(max_length=200)
    name_en = models.CharField(max_length=200)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return self.name_ar


class AnnualPlan(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    year = models.PositiveIntegerField(unique=True)
    title_ar = models.CharField(max_length=200)
    title_en = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=32, choices=PlanStatus.choices, default=PlanStatus.DRAFT)
    internal_approved_at = models.DateTimeField(null=True, blank=True)
    internal_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    external_decision_date = models.DateField(null=True, blank=True)
    external_decision_ref = models.CharField(max_length=200, blank=True)
    external_decision_recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    external_decision_recorded_at = models.DateTimeField(null=True, blank=True)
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
        ordering = ["-year"]

    def __str__(self):
        return f"{self.year} — {self.title_ar}"

    def clean(self):
        errors = {}
        if self.external_decision_date and not self.external_decision_ref.strip():
            errors["external_decision_ref"] = _("مرجع قرار الإدارة العليا إلزامي عند تسجيل تاريخ القرار.")
        if self.external_decision_ref.strip() and not self.external_decision_date:
            errors["external_decision_date"] = _("تاريخ قرار الإدارة العليا إلزامي عند تسجيل مرجع القرار.")
        if self.status == PlanStatus.EFFECTIVE:
            if not (self.internal_approved_at and self.internal_approved_by):
                errors["status"] = _("لا يمكن تفعيل الخطة دون اعتماد داخلي مكتمل بالتاريخ والوقت والمعرّف.")
            if not (
                self.external_decision_date
                and self.external_decision_ref.strip()
                and self.external_decision_recorded_by
            ):
                errors["status"] = _(
                    "لا يمكن تفعيل الخطة دون تسجيل قرار الإدارة العليا بالتاريخ والمرجع والمُدخِل."
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.status != PlanStatus.DRAFT:
                raise ValidationError(_("تُنشأ الخطة السنوية كمسودة فقط؛ الاعتماد يتم عبر مسار دورة الحياة."))
        else:
            old = AnnualPlan.objects.get(pk=self.pk)
            if old.status != self.status and self.status not in STATUS_TRANSITIONS.get(old.status, set()):
                raise ValidationError(_("انتقال حالة غير مصرّح به في دورة حياة الخطة."))
        self.clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        type(self).objects.filter(pk=self.pk).update(is_deleted=True, updated_at=timezone.now())


class PlanItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    annual_plan = models.ForeignKey(
        AnnualPlan,
        on_delete=models.PROTECT,
        related_name="items",
    )
    sequence = models.PositiveIntegerField()
    activity_name = models.CharField(max_length=300)
    quarter = models.CharField(max_length=8, choices=Quarter.choices)
    linked_entity = models.ForeignKey(
        AuditableEntity,
        on_delete=models.PROTECT,
        related_name="plan_items",
    )
    concerned_departments = models.TextField(blank=True)
    core_processes = models.TextField(blank=True)
    deliverables = models.TextField(blank=True)
    audit_type = models.CharField(max_length=32, choices=AuditType.choices)
    audit_method = models.CharField(max_length=32, choices=AuditMethod.choices)
    mandatory_reference = models.ForeignKey(
        MandatoryReference,
        on_delete=models.PROTECT,
        related_name="plan_items",
    )
    planned_hours = models.PositiveIntegerField(null=True, blank=True)
    objective = models.TextField(blank=True)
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
        ordering = ["annual_plan", "sequence"]
        constraints = [
            models.UniqueConstraint(fields=["annual_plan", "sequence"], name="uniq_plan_item_sequence"),
        ]
        indexes = [
            models.Index(fields=["annual_plan", "quarter", "is_deleted"]),
        ]

    def __str__(self):
        return f"{self.annual_plan.year} — {self.sequence} — {self.activity_name}"

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        from apps.engagements.models import Engagement

        if Engagement.objects.filter(plan_item=self).exclude(status="cancelled").exists():
            raise ValidationError(_("لا يمكن حذف بند الخطة لأنه مرتبط بمهمة تدقيق غير ملغاة."))
        type(self).objects.filter(pk=self.pk).update(is_deleted=True, updated_at=timezone.now())


class AppendOnlyQuerySet(models.QuerySet):
    def update(self, *args, **kwargs):
        raise ValidationError(_("سجل تعديلات الملحق التشغيلي إلحاقي ولا يقبل التعديل."))

    def delete(self):
        raise ValidationError(_("سجل تعديلات الملحق التشغيلي إلحاقي ولا يقبل الحذف."))


class PlanItemChange(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    annual_plan = models.ForeignKey(
        AnnualPlan,
        on_delete=models.PROTECT,
        related_name="item_changes",
    )
    plan_item = models.ForeignKey(
        PlanItem,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="changes",
    )
    change_type = models.CharField(max_length=32, choices=ChangeType.choices)
    reason = models.TextField()
    discussion_ref = models.CharField(max_length=200, blank=True)
    snapshot_before = models.JSONField(default=dict, blank=True)
    snapshot_after = models.JSONField(default=dict, blank=True)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    changed_at = models.DateTimeField(default=timezone.now)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ["-changed_at"]

    def __str__(self):
        return f"{self.annual_plan.year} — {self.get_change_type_display()} — {self.changed_at:%Y-%m-%d %H:%M}"

    def clean(self):
        errors = {}
        if not self.reason.strip():
            errors["reason"] = _("سبب التعديل إلزامي في سجل تعديلات الملحق التشغيلي.")
        if self.change_type == ChangeType.PRIORITY_REORDER and not self.discussion_ref.strip():
            errors["discussion_ref"] = _("مرجع مناقشة الإدارة العليا إلزامي عند إعادة ترتيب أولويات الخطة.")
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError(_("سجل تعديلات الملحق التشغيلي إلحاقي ولا يقبل التعديل."))
        self.clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("سجل تعديلات الملحق التشغيلي إلحاقي ولا يقبل الحذف."))
