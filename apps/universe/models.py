import calendar
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.universe.priority import resolve_priority


def add_months(value, months):
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


class EntityType(models.TextChoices):
    DEPARTMENT = "department", _("قسم")
    BRANCH = "branch", _("فرع")
    OFFICE = "office", _("مكتب")
    AGENT = "agent", _("وكيل")
    ISSUANCE_CENTER = "issuance_center", _("مركز إصدار")
    SYSTEM_APP = "system_app", _("نظام أو تطبيق")
    SERVICE_PROVIDER = "service_provider", _("مقدم خدمة")


class Impact(models.TextChoices):
    HIGH = "high", _("عالٍ")
    MEDIUM = "medium", _("متوسط")
    LOW = "low", _("منخفض")


class Likelihood(models.TextChoices):
    HIGH = "high", _("عالٍ")
    MEDIUM = "medium", _("متوسط")
    LOW = "low", _("منخفض")


class RiskLevel(models.TextChoices):
    HIGH = "high", _("عالٍ")
    MEDIUM = "medium", _("متوسط")
    LOW = "low", _("منخفض")


class RiskAppetite(models.TextChoices):
    LOW = "low", _("منخفضة")
    MEDIUM = "medium", _("متوسطة")
    HIGH = "high", _("مرتفعة")


class AuditPriority(models.TextChoices):
    CRITICAL = "critical", _("قصوى")
    HIGH = "high", _("عالية")
    MEDIUM = "medium", _("متوسطة")
    LOW = "low", _("منخفضة")


class AuditFrequency(models.TextChoices):
    ANNUAL_MANDATORY = "annual_mandatory", _("سنوي إلزامي")
    ANNUAL = "annual", _("سنوي")
    EVERY_18_MONTHS = "every_18_months", _("كل 18 شهراً")
    AS_NEEDED = "as_needed", _("عند الحاجة")


FREQUENCY_MONTHS = {
    "annual_mandatory": 12,
    "annual": 12,
    "every_18_months": 18,
}


class PriorityFactor(models.Model):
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


class NoBulkDeleteQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError(_("لا يمكن حذف الكيانات حذفًا جماعيًا؛ عطِّل الكيان بدلاً من ذلك."))


class AuditableEntity(models.Model):
    objects = NoBulkDeleteQuerySet.as_manager()

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=32, unique=True, blank=True)
    name_ar = models.CharField(max_length=200)
    name_en = models.CharField(max_length=200, blank=True)
    entity_type = models.CharField(max_length=32, choices=EntityType.choices)
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="children",
    )
    description = models.TextField(blank=True)
    last_audit_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    is_deleted = models.BooleanField(default=False)
    classification = models.CharField(max_length=32, default="secret", blank=False)
    circulation_scope = models.CharField(max_length=32, default="limited_distribution", blank=False)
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
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(fields=["code"], name="uniq_auditable_entity_code"),
        ]
        indexes = [
            models.Index(fields=["entity_type", "is_deleted", "is_active"]),
        ]

    def __str__(self):
        return f"{self.code} — {self.name_ar}"

    def clean(self):
        ancestor = self.parent
        while ancestor is not None:
            if ancestor.pk == self.pk:
                raise ValidationError({"parent": _("لا يمكن أن يكون الكيان سلفه نفسه.")})
            ancestor = ancestor.parent

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = self._next_code()
        super().save(*args, **kwargs)

    def _next_code(self):
        existing = set(
            AuditableEntity.objects.filter(code__regex=r"^ENT-\d+$").values_list("code", flat=True)
        )
        number = 1
        while f"ENT-{number}" in existing:
            number += 1
        return f"ENT-{number}"

    @property
    def current_assessment(self):
        # ن-31: تقييم بتاريخ لاحق لليوم لا يحلّ محل التقييم الساري.
        return (
            self.risk_assessments.filter(
                models.Q(matrix_defined=True) | models.Q(approved_at__isnull=False),
                assessment_date__lte=timezone.localdate(),
            )
            .order_by("-assessment_date", "-created_at")
            .first()
        )

    @property
    def next_due_date(self):
        assessment = self.current_assessment
        if not assessment or not self.last_audit_date or not assessment.frequency:
            return None
        months = FREQUENCY_MONTHS.get(assessment.frequency)
        if months is None:
            return None
        return add_months(self.last_audit_date, months)

    def delete(self, *args, **kwargs):
        if self.risk_assessments.exists():
            raise ValidationError(_("لا يمكن حذف كيان مرتبط بتقييم مخاطر؛ عطّله بدلاً من ذلك."))
        type(self).objects.filter(pk=self.pk).update(is_deleted=True, updated_at=timezone.now())


class RiskAssessment(models.Model):
    CONTENT_FIELDS = ("entity", "assessment_date", "impact", "likelihood", "override_reason", "factors_note")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    entity = models.ForeignKey(
        AuditableEntity,
        on_delete=models.PROTECT,
        related_name="risk_assessments",
    )
    assessment_date = models.DateField(default=timezone.localdate)
    impact = models.CharField(max_length=16, choices=Impact.choices)
    likelihood = models.CharField(max_length=16, choices=Likelihood.choices)
    inherent_risk_level = models.CharField(max_length=16, choices=RiskLevel.choices, null=True, blank=True, editable=False)
    matrix_defined = models.BooleanField(default=False, editable=False)
    risk_appetite = models.CharField(max_length=16, choices=RiskAppetite.choices, null=True, blank=True, editable=False)
    audit_priority = models.CharField(max_length=16, choices=AuditPriority.choices, null=True, blank=True, editable=False)
    frequency = models.CharField(max_length=32, choices=AuditFrequency.choices, null=True, blank=True, editable=False)
    proposed_level = models.CharField(max_length=16, choices=RiskLevel.choices, null=True, blank=True, editable=False)
    proposed_priority = models.CharField(max_length=16, choices=AuditPriority.choices, null=True, blank=True, editable=False)
    proposed_appetite = models.CharField(max_length=16, choices=RiskAppetite.choices, null=True, blank=True, editable=False)
    override_reason = models.TextField(blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        editable=False,
    )
    approved_at = models.DateTimeField(null=True, blank=True, editable=False)
    factors = models.ManyToManyField(PriorityFactor, blank=True, related_name="risk_assessments")
    factors_note = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-assessment_date", "-created_at"]

    def __str__(self):
        return f"{self.entity.code} — {self.assessment_date}"

    def clean(self):
        if self.assessment_date and self.assessment_date > timezone.localdate():
            # ن-31: لا يُسجَّل تقييم بتاريخ مستقبلي.
            raise ValidationError({"assessment_date": _("تاريخ التقييم لا يتجاوز اليوم.")})
        if (
            self.impact
            and self.likelihood
            and not resolve_priority(self.impact, self.likelihood).defined
            and not self.override_reason.strip()
        ):
            raise ValidationError(
                {"override_reason": _("سبب الاقتراح إلزامي عند تركيبة غير معرفة في المصفوفة.")}
            )

    def save(self, *args, **kwargs):
        if self._state.adding:
            result = resolve_priority(self.impact, self.likelihood)
            self.matrix_defined = result.defined
            if result.defined:
                self.inherent_risk_level = result.level
                self.risk_appetite = result.appetite
                self.audit_priority = result.priority
                self.frequency = result.frequency
            else:
                self.proposed_level = result.proposed_level
                self.proposed_priority = result.proposed_priority
                self.proposed_appetite = result.proposed_appetite
            super().save(*args, **kwargs)
            return
        with transaction.atomic():
            old = RiskAssessment.objects.select_for_update().get(pk=self.pk)
            changed = [field for field in self.CONTENT_FIELDS if getattr(old, field) != getattr(self, field)]
            if changed:
                raise ValidationError(_("التقييم المحفوظ لا يقبل التعديل؛ أنشئ تقييماً جديداً."))
            super().save(*args, **kwargs)

    def approve(self, user):
        if self.approved_at is not None:
            raise ValidationError(_("التقييم معتمد مسبقاً."))
        self.approved_by = user
        self.approved_at = timezone.now()
        self.save(update_fields=["approved_by", "approved_at"])
