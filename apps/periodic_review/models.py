import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.findings.models import Finding
from apps.universe.models import AuditableEntity


class TransactionType(models.TextChoices):
    POLICY = "policy", _("مراجعة سياسة")
    CONTRACT = "contract", _("مراجعة عقد")
    OTHER = "other", _("عمل رقابي آخر")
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


GENERAL = (TransactionType.POLICY, TransactionType.CONTRACT, TransactionType.OTHER)
LEGACY = (TransactionType.LOAN_LAUNCH, TransactionType.LOAN_CLOSURE)
ENTRIES = (TransactionType.ACCOUNTING_ENTRIES,)
TRANSACTIONS = tuple(t for t in TransactionType if t not in GENERAL + LEGACY + ENTRIES)
SECTIONS = {"list": GENERAL, "entries": ENTRIES, "transactions": TRANSACTIONS, "legacy": LEGACY}


class Result(models.TextChoices):
    ACCEPTED = "accepted", _("مقبولة")
    RETURNED_FOR_COMPLETION = "returned_for_completion", _("أُعيدت لاستيفاء")
    VIOLATION = "violation", _("مخالفة")


class PeriodicReview(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(_("العنوان"), max_length=200, blank=True)
    reference = models.CharField(_("المرجع"), max_length=100, blank=True)
    entry_year = models.PositiveSmallIntegerField(_("سنة القيد"), null=True, blank=True)
    amount_iqd = models.DecimalField(_("المبلغ بالدينار العراقي"), max_digits=15, decimal_places=3,
                                     null=True, blank=True)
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
            models.UniqueConstraint(
                fields=("entity", "entry_year", "reference"),
                condition=Q(transaction_type=TransactionType.ACCOUNTING_ENTRIES, entry_year__isnull=False),
                name="unique_financial_entry_per_entity_year",
            ),
            models.CheckConstraint(
                condition=Q(finding__isnull=True) | Q(result=Result.VIOLATION),
                name="periodic_review_finding_only_violation",
            ),
        ]

    def clean(self):
        if self.transaction_type == TransactionType.OTHER and not self.title.strip():
            raise ValidationError({"title": _("أدخل اسم العمل الرقابي.")})
        if self.finding_id is not None and self.result != Result.VIOLATION:
            raise ValidationError({"finding": _("ربط الملاحظة مسموح فقط عندما تكون النتيجة «مخالفة».")})

    def save(self, *args, **kwargs):
        if self.finding_id is not None and self.result != Result.VIOLATION:
            raise ValidationError(_("ربط الملاحظة مسموح فقط عندما تكون النتيجة «مخالفة»."))
        super().save(*args, **kwargs)


class Advance(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    number = models.CharField(_("رقم قيد الصرف"), max_length=64)
    year = models.PositiveSmallIntegerField(_("سنة القيد"), validators=[MinValueValidator(1000)])
    entity = models.ForeignKey(AuditableEntity, models.PROTECT, verbose_name=_("الجهة"))
    beneficiary = models.CharField(_("المستفيد"), max_length=200)
    purpose = models.CharField(_("الغرض"), max_length=500)
    amount = models.DecimalField(_("المبلغ"), max_digits=15, decimal_places=3)
    currency = models.CharField(_("العملة"), max_length=3, validators=[
        RegexValidator(r"^[A-Z]{3}$", _("أدخل رمز العملة بثلاثة أحرف لاتينية كبيرة."))])
    paid_on = models.DateField(_("تاريخ الصرف"))
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    auditor = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, null=True, related_name="+")
    reviewed_on = models.DateField(null=True)
    result = models.CharField(max_length=32, choices=Result.choices, blank=True)

    settlement_number = models.CharField(max_length=64, blank=True)
    settled_on = models.DateField(null=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, null=True, related_name="+")
    requested_at = models.DateTimeField(null=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, null=True, related_name="+")
    approved_at = models.DateTimeField(null=True)

    def ready_to_close(self):
        return self.auditor_id and self.settled_on and not self.notes.exclude(
            status__in=[NoteStatus.INTERNAL, NoteStatus.ACCEPTED]
        ).exists()

    class Meta:
        ordering = ["-paid_on", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["entity", "year", "number"], name="advance_entry_unique",
                                    violation_error_message=_("القيد مسجّل سابقًا لهذه الجهة والسنة.")),
            models.CheckConstraint(condition=(
                Q(requested_by=None, requested_at=None) |
                (Q(requested_by__isnull=False, requested_at__isnull=False, auditor__isnull=False,
                   settled_on__isnull=False) & ~Q(settlement_number=""))
            ), name="advance_request_complete"),
            models.CheckConstraint(condition=(
                Q(approved_by=None, approved_at=None) |
                (Q(approved_by__isnull=False, approved_at__isnull=False, requested_by__isnull=False)
                 & ~Q(approved_by=models.F("requested_by")))
            ), name="advance_independent_approval"),
            models.CheckConstraint(condition=Q(amount__gt=0), name="advance_positive"),
            models.CheckConstraint(condition=Q(year__lte=9999), name="advance_year"),
            models.CheckConstraint(condition=(
                Q(auditor=None, reviewed_on=None, result="") |
                Q(auditor__isnull=False, reviewed_on__isnull=False, result__in=Result.values)
            ), name="advance_review_complete"),
        ]


class NoteStatus(models.TextChoices):
    INTERNAL = "internal", _("داخلية")
    DRAFT = "draft", _("مسودة")
    APPROVED = "approved", _("معتمدة")
    SENT = "sent", _("بانتظار الرد")
    REPLIED = "replied", _("ورد الرد")
    REQUESTED = "requested", _("مطلوب استكمال")
    ACCEPTED = "accepted", _("قُبلت المعالجة")


class AdvanceNote(models.Model):
    class Kind(models.TextChoices):
        INTERNAL = "internal", _("ملاحظة داخلية")
        EXTERNAL = "external", _("ملاحظة للرد")
        VIOLATION = "violation", _("مخالفة للرد")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    advance = models.ForeignKey(Advance, models.PROTECT, related_name="notes")
    kind = models.CharField(_("نوع الملاحظة"), choices=Kind.choices, max_length=16)
    text = models.TextField(_("نص الملاحظة"), max_length=4000)
    status = models.CharField(max_length=16, choices=NoteStatus.choices)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, related_name="+")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT, null=True, related_name="+")
    sent_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.CheckConstraint(condition=~Q(author=models.F("approved_by")), name="advance_note_separation"),
            models.CheckConstraint(condition=(
                Q(kind="internal", status="internal", sent_at=None, approved_by=None) |
                (Q(kind__in=["external", "violation"]) & (
                    Q(status="draft", sent_at=None, approved_by=None) |
                    Q(status="approved", sent_at=None, approved_by__isnull=False) |
                    Q(status__in=["sent", "replied", "requested", "accepted"],
                      sent_at__isnull=False, approved_by__isnull=False)
                ))
            ), name="advance_note_state"),
        ]


class AdvanceMessage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    note = models.ForeignKey(AdvanceNote, models.PROTECT, related_name="messages")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, models.PROTECT)
    is_reply = models.BooleanField()
    text = models.TextField(max_length=4000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
