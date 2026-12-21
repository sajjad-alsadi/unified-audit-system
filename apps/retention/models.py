from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models
from django.conf import settings
from django.utils.translation import gettext_lazy as _


class RetentionCategory(models.Model):
    """فئة احتفاظ وفق PRD §8.5 (قرارات D-04/D-05) — قراءة فقط في M6-03a."""

    class StartEvent(models.TextChoices):
        ENGAGEMENT_CLOSED = "engagement_closed", _("إقفال المهمة")
        REPORT_ISSUED = "report_issued", _("صدور التقرير")
        PERMANENT = "permanent", _("دائم — بلا نقطة بداية")

    code = models.CharField(max_length=64, unique=True)
    name_ar = models.CharField(max_length=128)
    name_en = models.CharField(max_length=128)
    retention_years = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=_("عدد سنوات الاحتفاظ؛ اتركه فارغًا للاحتفاظ الدائم."),
    )
    start_event = models.CharField(max_length=32, choices=StartEvent.choices)
    destruction_allowed = models.BooleanField(default=True)

    class Meta:
        verbose_name = _("فئة احتفاظ")
        verbose_name_plural = _("فئات الاحتفاظ")
        ordering = ["id"]
        constraints = [
            # الحد الأدنى للاحتفاظ 10 سنوات (PRD س8.1/D11)؛ الفارغ = احتفاظ دائم (م-28)
            models.CheckConstraint(
                condition=models.Q(retention_years__isnull=True) | models.Q(retention_years__gte=10),
                name="retention_years_min_10_or_permanent",
            ),
        ]

    def __str__(self):
        return self.name_ar

    def display_name(self, language):
        return self.name_en if language == "en" else self.name_ar


class DestructionRequest(models.Model):
    """طلب إتلاف دفعة كاملة لكل مهمة (M6-03b — قرارات D-18/D-19)."""

    class Status(models.TextChoices):
        REQUESTED = "requested", _("مطلوب")
        APPROVED = "approved", _("معتمد")
        REJECTED = "rejected", _("مرفوض")
        EXECUTED = "executed", _("منفَّذ")

    engagement = models.ForeignKey(
        "engagements.Engagement",
        on_delete=models.PROTECT,
        related_name="destruction_requests",
    )
    engagement_number = models.CharField(max_length=32)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="destruction_requests_requested",
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.REQUESTED)
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="destruction_requests_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    rejected_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True)
    executor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="destruction_requests_executed",
    )
    executed_at = models.DateTimeField(null=True, blank=True)
    method = models.CharField(max_length=64, blank=True)

    class Meta:
        verbose_name = _("طلب إتلاف")
        verbose_name_plural = _("طلبات الإتلاف")
        ordering = ["-requested_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["engagement"],
                condition=models.Q(status__in=["requested", "approved"]),
                name="uniq_active_destruction_request_per_engagement",
            ),
        ]

    _ALLOWED_TRANSITIONS = {
        Status.REQUESTED: {Status.APPROVED, Status.REJECTED},
        Status.APPROVED: {Status.EXECUTED},
    }

    def __str__(self):
        return f"{self.engagement_number} — {self.get_status_display()}"

    def clean(self):
        if self._state.adding:
            return
        old = DestructionRequest.objects.get(pk=self.pk)
        if old.status == self.status and old.pk == self.pk:
            return
        allowed = self._ALLOWED_TRANSITIONS.get(old.status, set())
        if self.status not in allowed:
            raise ValidationError(_("انتقال حالة غير مسموح لطلب الإتلاف."))

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class DestructionRequestItem(models.Model):
    """لقطة بند مؤهل داخل دفعة طلب الإتلاف (D-19)."""

    request = models.ForeignKey(
        DestructionRequest,
        on_delete=models.CASCADE,
        related_name="items",
    )
    category = models.ForeignKey(
        RetentionCategory,
        on_delete=models.PROTECT,
        related_name="destruction_items",
    )
    kind = models.CharField(max_length=64)
    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT)
    object_id = models.CharField(max_length=64)
    object_ref = models.CharField(max_length=160)
    target = GenericForeignKey("content_type", "object_id")

    class Meta:
        verbose_name = _("بند طلب إتلاف")
        verbose_name_plural = _("بنود طلبات الإتلاف")
        ordering = ["request_id", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["request", "content_type", "object_id"],
                name="uniq_destruction_item_per_request",
            ),
        ]

    def __str__(self):
        return f"{self.kind} {self.object_ref}"


class DestructionRecord(models.Model):
    """سجل الإتلاف — إلحاق فقط دائم (PRD §8.5/D11 — D-04)."""

    request = models.ForeignKey(
        DestructionRequest,
        on_delete=models.PROTECT,
        related_name="records",
    )
    category_code = models.CharField(max_length=64)
    data_type = models.CharField(max_length=128)
    kind = models.CharField(max_length=64)
    object_ref = models.CharField(max_length=160)
    engagement_number = models.CharField(max_length=32)
    method = models.CharField(max_length=64)
    destroyed_at = models.DateTimeField()
    executor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="destruction_records_executed",
    )
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="destruction_records_approved",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="destruction_records_requested",
    )

    class Meta:
        verbose_name = _("سجل إتلاف")
        verbose_name_plural = _("سجل الإتلاف")
        ordering = ["-destroyed_at", "-id"]

    def __str__(self):
        return f"{self.object_ref} — {self.method}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError(_("سجل الإتلاف إلحاق فقط: لا تعديل بعد الإنشاء."))
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("سجل الإتلاف إلحاق فقط: لا حذف."))
