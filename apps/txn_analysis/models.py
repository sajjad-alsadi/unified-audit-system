"""تحليل المعاملات الدورية (M8-04) — قرار D-16.

استيراد بنمط معاينة ← التزام على غرار `reports.importer`، idempotency ببصمة
الملف ومفتاح طبيعي للصف بقيد فريد، قواعد أربع قابلة للإصدار واعتمادها لمن
يملك `finding.approve` بمعتمد ≠ منشئ (وتُشحن معطّلة)، والمخرجات «استثناء
مقترح» فقط — لا ملاحظة آلية ولا إرسال لعميل التدقيق، مع تقنيع أرقام
البطاقات (أول 6/آخر 4) قبل أي حفظ.
"""

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.engagements.models import Engagement

DEFAULT_TZ_NAME = "Asia/Baghdad"
DEFAULT_WEEKEND_DAYS = "4,5"


class TxnRuleCode(models.TextChoices):
    DUPLICATE_REFERENCE = "duplicate_reference", _("تكرار المرجع")
    AMOUNT_THRESHOLD = "amount_threshold", _("تجاوز الحد")
    OUTSIDE_HOURS = "outside_hours", _("خارج أوقات العمل")
    SEQUENCE_GAP = "sequence_gap", _("فجوات التسلسل")


class TxnBatchState(models.TextChoices):
    PREVIEWED = "previewed", _("مُعايَنة")
    COMMITTED = "committed", _("ملتزَمة")
    REJECTED = "rejected", _("مرفوضة")


class TxnRule(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=32, choices=TxnRuleCode.choices)
    version_no = models.PositiveIntegerField(default=1)
    amount_threshold = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    business_start = models.TimeField(null=True, blank=True)
    business_end = models.TimeField(null=True, blank=True)
    weekend_days = models.CharField(
        max_length=16, default=DEFAULT_WEEKEND_DAYS, blank=True
    )
    timezone_name = models.CharField(max_length=64, default=DEFAULT_TZ_NAME)
    is_enabled = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="txn_rules_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="txn_rules_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["code", "-version_no"]
        constraints = [
            models.UniqueConstraint(
                fields=["code", "version_no"],
                name="txn_rule_unique_version_per_code",
            ),
            models.CheckConstraint(
                check=~models.Q(created_by=models.F("approved_by")),
                name="txn_rule_approver_not_creator",
            ),
        ]

    def __str__(self):
        return f"{self.get_code_display()} v{self.version_no}"

    def save(self, *args, **kwargs):
        if self.pk and TxnRule.objects.filter(pk=self.pk).exists():
            locked = TxnRule.objects.get(pk=self.pk)
            if locked.approved_by_id is not None and (
                self.amount_threshold != locked.amount_threshold
                or self.business_start != locked.business_start
                or self.business_end != locked.business_end
                or self.weekend_days != locked.weekend_days
                or self.timezone_name != locked.timezone_name
            ):
                raise ValidationError(
                    _("القاعدة المعتمدة مجمّدة — أي تعديل يعني إصداراً جديداً.")
                )
        super().save(*args, **kwargs)


class TxnBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    engagement = models.ForeignKey(
        Engagement, on_delete=models.PROTECT, related_name="txn_batches"
    )
    source_filename = models.CharField(max_length=255)
    file_sha256 = models.CharField(max_length=64)
    state = models.CharField(
        max_length=16, choices=TxnBatchState.choices, default=TxnBatchState.PREVIEWED
    )
    rows_total = models.PositiveIntegerField(default=0)
    rows_ok = models.PositiveIntegerField(default=0)
    rows_failed = models.PositiveIntegerField(default=0)
    parsed_rows = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="txn_batches_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    committed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="txn_batches_committed",
    )
    committed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["engagement", "file_sha256"],
                name="txn_batch_unique_file_per_engagement",
            )
        ]

    def __str__(self):
        return f"{self.engagement} — {self.source_filename}"


class TxnRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(TxnBatch, on_delete=models.PROTECT, related_name="records")
    engagement = models.ForeignKey(
        Engagement, on_delete=models.PROTECT, related_name="txn_records"
    )
    seq = models.PositiveIntegerField(null=True, blank=True)
    reference = models.CharField(max_length=200)
    occurred_at = models.DateTimeField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    description = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["occurred_at", "reference"]
        constraints = [
            models.UniqueConstraint(
                fields=["engagement", "reference", "occurred_at", "amount"],
                name="txn_record_unique_natural_key",
            )
        ]

    def __str__(self):
        return self.reference


class SuggestedExemption(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(
        TxnBatch, on_delete=models.PROTECT, related_name="exemptions"
    )
    record = models.ForeignKey(
        TxnRecord, on_delete=models.PROTECT, related_name="exemptions"
    )
    rule_code = models.CharField(max_length=32, choices=TxnRuleCode.choices)
    rule_version = models.PositiveIntegerField()
    detail = models.CharField(max_length=300)
    created_at = models.DateTimeField(auto_now_add=True)
    converted_finding = models.ForeignKey(
        "findings.Finding",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="suggested_exemptions",
    )

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["batch", "record", "rule_code"],
                name="txn_exemption_unique_per_batch_record_rule",
            )
        ]

    def __str__(self):
        return f"{self.get_rule_code_display()} — {self.record}"
