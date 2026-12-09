import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.findings.models import Finding
from apps.universe.models import AuditableEntity


class TransactionType(models.TextChoices):
    LOAN_LAUNCH = "loan_launch", _("السلف عند الإطلاق")
    LOAN_CLOSURE = "loan_closure", _("السلف عند الإطفاء")
    FINAL_PAYMENT = "final_payment", _("صرف المبالغ النهائية")
    COMPANY_DUES = "company_dues", _("مستحقات الشركات")
    DELEGATION_LISTS = "delegation_lists", _("قوائم الإيفادات")
    RECEIPTS = "receipts", _("قوائم المقبوضات")
    ACCOUNTING_ENTRIES = "accounting_entries", _("القيود المحاسبية")
    INVENTORY_RECONCILIATION = "inventory_reconciliation", _("التسويات المخزنية")
    BALANCE_RECONCILIATION = "balance_reconciliation", _("مطابقة أرصدة الصناديق والبنوك وتسويات أنظمة الدفع")
    AGENT_CURRENCIES = "agent_currencies", _("عملات الوكلاء والتجار")


class Result(models.TextChoices):
    ACCEPTED = "accepted", _("مقبولة")
    RETURNED_FOR_COMPLETION = "returned_for_completion", _("أُعيدت لاستيفاء")
    VIOLATION = "violation", _("مخالفة")


class PeriodicReview(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    transaction_type = models.CharField(max_length=32, choices=TransactionType.choices)
    entity = models.ForeignKey(
        AuditableEntity,
        on_delete=models.PROTECT,
        related_name="periodic_reviews",
    )
    auditor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="periodic_reviews",
    )
    transaction_date = models.DateField()
    review_date = models.DateField()
    result = models.CharField(max_length=32, choices=Result.choices)
    notes = models.TextField(blank=True)
    finding = models.ForeignKey(
        Finding,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="periodic_reviews",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="periodic_reviews_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-transaction_date", "-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(finding__isnull=True) | Q(result=Result.VIOLATION),
                name="periodic_review_finding_only_violation",
            ),
        ]

    def clean(self):
        if self.finding_id is not None and self.result != Result.VIOLATION:
            raise ValidationError({"finding": _("ربط الملاحظة مسموح فقط عندما تكون النتيجة «مخالفة».")})

    def save(self, *args, **kwargs):
        if self.finding_id is not None and self.result != Result.VIOLATION:
            raise ValidationError(_("ربط الملاحظة مسموح فقط عندما تكون النتيجة «مخالفة»."))
        super().save(*args, **kwargs)
