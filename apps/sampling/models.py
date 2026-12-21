"""أداة العينات (M8-03) — قرار D-15.

أسلوبان: إحصائي (بقيم إحصائية إدخال صريح إلزامي بلا افتراضيات) وحكمي،
واختيار قابل لإعادة الإنتاج مستقل عن إصدار Python بترتيب العناصر
بمقدار SHA-256(seed ‖ معرّف العنصر) ثم أول n، وحفظ غير قابل للتعديل،
وملف مجتمع يمر بحدود الحجم والصفوف ومسح PAN (Luhn) قبل أي حفظ
ولا يُخزَّن سوى معرّفات العناصر المختارة.
"""

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.engagements.models import Engagement


class SamplingMethod(models.TextChoices):
    STATISTICAL = "statistical", _("إحصائي")
    JUDGMENTAL = "judgmental", _("حكمي")


class SamplingSizeMethod(models.TextChoices):
    FIXED = "fixed", _("حجم ثابت")
    COCHRAN = "cochran", _("معادلة كوكران")
    ATTRIBUTE = "attribute", _("جداول العينات الخصائص")


ALGORITHM_VERSION = "v1"


class AppendOnlyQuerySet(models.QuerySet):
    """ن-45: سجلات العينة إلحاقية على مستوى QuerySet أيضاً، لا في save()/delete() للنموذج وحدهما."""

    def update(self, *args, **kwargs):
        raise ValidationError(_("سجل العينة غير قابل للتعديل بعد التنفيذ."))

    def delete(self):
        raise ValidationError(_("سجل العينة إلحاقي — لا يُحذف."))


class SamplingRun(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    engagement = models.ForeignKey(
        Engagement,
        on_delete=models.PROTECT,
        related_name="sampling_runs",
    )
    method = models.CharField(max_length=16, choices=SamplingMethod.choices)
    population_source = models.CharField(max_length=300)
    population_count = models.PositiveIntegerField()
    sample_size = models.PositiveIntegerField()
    seed = models.CharField(max_length=64, blank=True)
    algorithm_version = models.CharField(max_length=8, default=ALGORITHM_VERSION)
    confidence_level = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True
    )
    margin_of_error = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True
    )
    size_method = models.CharField(
        max_length=16, choices=SamplingSizeMethod.choices, blank=True
    )
    community_filename = models.CharField(max_length=255)
    community_sha256 = models.CharField(max_length=64)
    executed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="sampling_runs_executed",
    )
    executed_at = models.DateTimeField(auto_now_add=True)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ["-executed_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["engagement", "community_sha256"],
                name="sampling_run_unique_community_per_engagement",
            )
        ]

    def __str__(self):
        return f"{self.engagement} — {self.get_method_display()} ({self.sample_size})"

    def save(self, *args, **kwargs):
        if self.pk and SamplingRun.objects.filter(pk=self.pk).exists():
            raise ValidationError(_("سجل العينة غير قابل للتعديل بعد التنفيذ."))
        if self.method == SamplingMethod.STATISTICAL:
            required = (self.confidence_level, self.margin_of_error, self.size_method)
            if any(value in (None, "") for value in required):
                raise ValidationError(
                    _("قيم مستوى الثقة وهامش الخطأ وطريقة الحجم إدخال صريح إلزامي.")
                )
            if not self.seed:
                raise ValidationError(_("البذرة مطلوبة للأسلوب الإحصائي."))
        if self.method == SamplingMethod.JUDGMENTAL and self.seed:
            raise ValidationError(_("الأسلوب الحكمي لا يستخدم بذرة."))
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("سجل العينة إلحاقي — لا يُحذف."))


class SamplingItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(SamplingRun, on_delete=models.PROTECT, related_name="items")
    item_ref = models.CharField(max_length=200)
    selection_order = models.PositiveIntegerField()
    selection_hash = models.CharField(max_length=64)

    objects = AppendOnlyQuerySet.as_manager()

    class Meta:
        ordering = ["selection_order"]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "item_ref"],
                name="sampling_item_unique_ref_per_run",
            )
        ]

    def __str__(self):
        return self.item_ref

    def save(self, *args, **kwargs):
        if self.pk and SamplingItem.objects.filter(pk=self.pk).exists():
            raise ValidationError(_("سجل العينة غير قابل للتعديل بعد التنفيذ."))
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("سجل العينة إلحاقي — لا يُحذف."))
