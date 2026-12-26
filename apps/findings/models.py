import contextlib
import contextvars
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.universe.models import RiskAppetite
from apps.workpapers.models import NON_TERMINAL_ENGAGEMENT_STATUSES

_import_stamping_allowed = contextvars.ContextVar(
    "finding_import_stamping_allowed", default=False
)


@contextlib.contextmanager
def allow_historical_import():
    token = _import_stamping_allowed.set(True)
    try:
        yield
    finally:
        _import_stamping_allowed.reset(token)


class Status(models.TextChoices):
    DRAFT = "draft", _("مسودة")
    APPROVED = "approved", _("معتمدة")
    SENT_TO_AUDITEE = "sent_to_auditee", _("مرسلة لعميل التدقيق")
    AWAITING_RESPONSE = "awaiting_response", _("بانتظار الرد")
    RESPONDED = "responded", _("تم الرد (قيد مراجعة المدقق)")
    IN_TREATMENT = "in_treatment", _("قيد المعالجة")
    CLOSED = "closed", _("مغلقة")


STATUS_TRANSITIONS = {
    Status.DRAFT: {Status.APPROVED},
    Status.APPROVED: {Status.DRAFT, Status.SENT_TO_AUDITEE},
    Status.SENT_TO_AUDITEE: {Status.AWAITING_RESPONSE},
    Status.AWAITING_RESPONSE: {Status.RESPONDED},
    Status.RESPONDED: {Status.AWAITING_RESPONSE, Status.IN_TREATMENT, Status.CLOSED},
    Status.IN_TREATMENT: {Status.CLOSED},
    Status.CLOSED: set(),
}

AUDITEE_FINDING_STATUSES = (
    Status.SENT_TO_AUDITEE,
    Status.AWAITING_RESPONSE,
    Status.RESPONDED,
    Status.IN_TREATMENT,
    Status.CLOSED,
)


class FindingType(models.TextChoices):
    DESIGN_DEFICIENCY = "design_deficiency", _("قصور في التصميم الرقابي")
    OPERATING_DEFICIENCY = "operating_deficiency", _("قصور في التشغيل الرقابي")


class Likelihood(models.TextChoices):
    CONFIRMED = "confirmed", _("مؤكد")
    LIKELY = "likely", _("مُرجح")
    POSSIBLE = "possible", _("محتمل")
    UNLIKELY = "unlikely", _("غير محتمل")
    RARE = "rare", _("نادر")


class Impact(models.TextChoices):
    SEVERE = "severe", _("شديد")
    HIGH = "high", _("مرتفع")
    MEDIUM = "medium", _("متوسط")
    MINOR = "minor", _("طفيف")
    NEGLIGIBLE = "negligible", _("ضئيل")


class Severity(models.TextChoices):
    CRITICAL = "critical", _("حرج")
    HIGH = "high", _("عالي")
    MEDIUM = "medium", _("متوسط")
    LOW = "low", _("منخفض")
    VERY_LOW = "very_low", _("منخفض جداً")


RISK_SEVERITY_MATRIX = {
    Likelihood.CONFIRMED: {
        Impact.SEVERE: Severity.CRITICAL,
        Impact.HIGH: Severity.CRITICAL,
        Impact.MEDIUM: Severity.HIGH,
        Impact.MINOR: Severity.MEDIUM,
        Impact.NEGLIGIBLE: Severity.MEDIUM,
    },
    Likelihood.LIKELY: {
        Impact.SEVERE: Severity.CRITICAL,
        Impact.HIGH: Severity.HIGH,
        Impact.MEDIUM: Severity.HIGH,
        Impact.MINOR: Severity.MEDIUM,
        Impact.NEGLIGIBLE: Severity.LOW,
    },
    Likelihood.POSSIBLE: {
        Impact.SEVERE: Severity.HIGH,
        Impact.HIGH: Severity.HIGH,
        Impact.MEDIUM: Severity.MEDIUM,
        Impact.MINOR: Severity.MEDIUM,
        Impact.NEGLIGIBLE: Severity.LOW,
    },
    Likelihood.UNLIKELY: {
        Impact.SEVERE: Severity.MEDIUM,
        Impact.HIGH: Severity.MEDIUM,
        Impact.MEDIUM: Severity.MEDIUM,
        Impact.MINOR: Severity.LOW,
        Impact.NEGLIGIBLE: Severity.VERY_LOW,
    },
    Likelihood.RARE: {
        Impact.SEVERE: Severity.MEDIUM,
        Impact.HIGH: Severity.LOW,
        Impact.MEDIUM: Severity.LOW,
        Impact.MINOR: Severity.VERY_LOW,
        Impact.NEGLIGIBLE: Severity.VERY_LOW,
    },
}

MATERIAL_SEVERITIES = {Severity.CRITICAL, Severity.HIGH}

STANDARD_CLOSURE_DAYS = {
    Severity.CRITICAL: 30,
    Severity.HIGH: 30,
    Severity.MEDIUM: 60,
    Severity.LOW: 90,
    Severity.VERY_LOW: 90,
}


class Source(models.TextChoices):
    INTERNAL_AUDIT = "internal_audit", _("تدقيق داخلي")
    REGULATORY_REPORT = "regulatory_report", _("تقرير جهة رقابية")
    EXTERNAL_AUDITOR = "external_auditor", _("المدقق الخارجي")


class RiskCategory(models.TextChoices):
    REGULATORY_COMPLIANCE = "regulatory_compliance", _("التنظيمية والامتثال")
    AML_CTF = "aml_ctf", _("مكافحة غسل الأموال وتمويل الإرهاب")
    INFOSEC = "infosec", _("أمن المعلومات والأمن السيبراني")
    BUSINESS_CONTINUITY = "business_continuity", _("استمرارية الأعمال والتشغيل")
    TECHNOLOGY_CHANGE = "technology_change", _("التكنولوجيا والتغيير")
    FRAUD_INTEGRITY = "fraud_integrity", _("الاحتيال والنزاهة")
    FINANCIAL_LIQUIDITY = "financial_liquidity", _("المالية والسيولة")
    CONCENTRATION = "concentration", _("التركيز")
    THIRD_PARTIES = "third_parties", _("الأطراف الثالثة والموردون")
    REPUTATION = "reputation", _("السمعة وتجربة العملاء")


RISK_CATEGORY_APPETITE = {
    RiskCategory.REGULATORY_COMPLIANCE: RiskAppetite.LOW,
    RiskCategory.AML_CTF: RiskAppetite.LOW,
    RiskCategory.INFOSEC: RiskAppetite.LOW,
    RiskCategory.BUSINESS_CONTINUITY: RiskAppetite.MEDIUM,
    RiskCategory.TECHNOLOGY_CHANGE: RiskAppetite.MEDIUM,
    RiskCategory.FRAUD_INTEGRITY: RiskAppetite.LOW,
    RiskCategory.FINANCIAL_LIQUIDITY: RiskAppetite.MEDIUM,
    RiskCategory.CONCENTRATION: RiskAppetite.MEDIUM,
    RiskCategory.THIRD_PARTIES: RiskAppetite.MEDIUM,
    RiskCategory.REPUTATION: RiskAppetite.MEDIUM,
}


def compute_severity(likelihood, impact):
    try:
        return RISK_SEVERITY_MATRIX[likelihood][impact]
    except KeyError:
        raise ValidationError(_("لا تُحسب درجة الخطورة خارج مصفوفة 4.2.2."))


ROOT_CAUSE_UNCLASSIFIED = "unclassified"


class RootCauseCategory(models.Model):
    """قائمة مرجعية لتصنيف الأسباب الجذرية (M7-01 — قرارات D-12/D-13)."""

    code = models.CharField(max_length=64, unique=True)
    name_ar = models.CharField(max_length=128)
    name_en = models.CharField(max_length=128)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = _("تصنيف السبب الجذري")
        verbose_name_plural = _("تصنيفات الأسباب الجذرية")
        ordering = ["id"]

    def __str__(self):
        return self.name_ar

    def display_name(self, language):
        return self.name_en if language == "en" else self.name_ar

    @classmethod
    def selectable(cls):
        return cls.objects.filter(is_active=True).exclude(code=ROOT_CAUSE_UNCLASSIFIED)


class Finding(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    engagement = models.ForeignKey(
        "engagements.Engagement",
        on_delete=models.PROTECT,
        related_name="findings",
    )
    workpaper = models.ForeignKey(
        "workpapers.Workpaper",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="findings",
    )
    finding_number = models.CharField(max_length=20, editable=False, blank=True)
    title_ar = models.CharField(max_length=300)
    title_en = models.CharField(max_length=300, blank=True)
    finding_type = models.CharField(max_length=32, choices=FindingType.choices)
    likelihood = models.CharField(max_length=16, choices=Likelihood.choices)
    impact = models.CharField(max_length=16, choices=Impact.choices)
    severity = models.CharField(max_length=16, choices=Severity.choices, editable=False)
    is_material = models.BooleanField(default=False)
    materiality_override_reason = models.CharField(max_length=300, blank=True)
    materiality_overridden_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="findings_materiality_overridden",
    )
    materiality_overridden_at = models.DateTimeField(null=True, blank=True)
    source = models.CharField(max_length=32, choices=Source.choices)
    risk_category = models.CharField(max_length=32, choices=RiskCategory.choices)
    appetite_level = models.CharField(
        max_length=16,
        choices=RiskAppetite.choices,
        editable=False,
    )
    tolerance_breach = models.BooleanField(default=False)
    regulatory_hold = models.BooleanField(default=False)
    regulatory_hold_lifted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="findings_regulatory_hold_lifted",
    )
    regulatory_hold_lifted_at = models.DateTimeField(null=True, blank=True)
    cause = models.TextField()
    root_cause_category = models.ForeignKey(
        "findings.RootCauseCategory",
        on_delete=models.PROTECT,
        related_name="findings",
    )
    effect = models.TextField()
    statement = models.TextField()
    recommendation_summary = models.TextField()
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.DRAFT)
    submitted_at = models.DateTimeField(null=True, blank=True, editable=False)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="findings_submitted",
        editable=False,
    )
    opened_at = models.DateTimeField(auto_now_add=True)
    sent_to_auditee_at = models.DateTimeField(null=True, blank=True)
    response_deadline = models.DateTimeField(null=True, blank=True)
    response_deadline_reason = models.CharField(max_length=300, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    standard_closure_days = models.PositiveSmallIntegerField(null=True, blank=True, editable=False)
    is_repeat = models.BooleanField(default=False)
    previous_finding = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="repeat_findings",
    )
    closure_due_date = models.DateField(null=True, blank=True, editable=False)
    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="findings_prepared",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="findings_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    historically_imported = models.BooleanField(default=False)
    return_reason = models.CharField(max_length=300, blank=True)
    classification = models.CharField(max_length=32, default="secret", blank=False)
    circulation_scope = models.CharField(max_length=32, default="limited_distribution", blank=False)
    is_deleted = models.BooleanField(default=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="findings_deleted",
    )
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["engagement", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["engagement", "finding_number"],
                name="uq_finding_number_per_engagement",
            ),
            models.CheckConstraint(
                condition=~models.Q(status=Status.APPROVED)
                | (
                    models.Q(historically_imported=True)
                    | (models.Q(approved_by__isnull=False) & models.Q(approved_at__isnull=False))
                ),
                name="chk_finding_approved_requires_approver",
            ),
            models.CheckConstraint(
                condition=~models.Q(is_material=True)
                | models.Q(severity__in=[Severity.CRITICAL, Severity.HIGH])
                | (
                    ~models.Q(materiality_override_reason="")
                    & models.Q(materiality_overridden_by__isnull=False)
                ),
                name="chk_finding_manual_materiality_requires_reason",
            ),
            models.CheckConstraint(
                condition=~models.Q(status=Status.DRAFT)
                | models.Q(approved_at__isnull=True)
                | ~models.Q(return_reason=""),
                name="chk_finding_returned_requires_reason",
            ),
        ]

    def __str__(self):
        return f"{self.finding_number} — {self.title_ar}"

    def clean(self):
        errors = {}
        if not self.title_ar.strip():
            errors["title_ar"] = _("العنوان العربي إلزامي.")
        if not self.statement.strip():
            errors["statement"] = _("نص الملاحظة إلزامي.")
        if not self.cause.strip():
            errors["cause"] = _("السبب الجذري إلزامي.")
        if self._state.adding:
            if self.root_cause_category_id is None:
                errors["root_cause_category"] = _("تصنيف السبب الجذري إلزامي عند الإنشاء.")
            elif self.root_cause_category.code == ROOT_CAUSE_UNCLASSIFIED:
                errors["root_cause_category"] = _(
                    "لا يُنشأ تصنيف «غير مصنف» — اختر تصنيفاً مرجعياً حقيقياً."
                )
        elif self.root_cause_category_id is None:
            errors["root_cause_category"] = _("تصنيف السبب الجذري إلزامي.")
        elif self.pk and self.root_cause_category_id:
            current = RootCauseCategory.objects.filter(pk=self.root_cause_category_id).first()
            if current is not None and current.code == ROOT_CAUSE_UNCLASSIFIED:
                existing = Finding.objects.filter(pk=self.pk).values_list(
                    "root_cause_category_id", flat=True
                ).first()
                if existing != self.root_cause_category_id:
                    errors["root_cause_category"] = _(
                        "لا يُعاد تصنيف ملاحظة إلى «غير مصنف»."
                    )
        if not self.effect.strip():
            errors["effect"] = _("الأثر الوصفي إلزامي.")
        if not self.recommendation_summary.strip():
            errors["recommendation_summary"] = _("التوصية المختصرة إلزامية.")
        if (
            self.status == Status.APPROVED
            and not self.historically_imported
            and (not self.approved_by_id or self.approved_at is None)
        ):
            errors["approved_by"] = _("لا تُعتمد ملاحظة دون تسجيل المعتمِد والوقت.")
        if (
            self.status == Status.DRAFT
            and self.approved_at is not None
            and not self.return_reason.strip()
        ):
            errors["return_reason"] = _("سبب إعادة الملاحظة للتعديل إلزامي.")
        if (
            self.is_material
            and self.severity not in MATERIAL_SEVERITIES
            and (
                not self.materiality_override_reason.strip()
                or not self.materiality_overridden_by_id
            )
        ):
            errors["materiality_override_reason"] = _(
                "وسم الجوهرية على درجة أدنى من «عالي» يتطلب سبباً مسجلاً والمعتمِد."
            )
        if self.is_repeat != bool(self.previous_finding_id):
            errors["is_repeat"] = _(
                "علامة التكرار والمرجع السابق يجب أن يتفقا: لا علامة بلا مرجع ولا مرجع بلا علامة."
            )
        if self.previous_finding_id and self.previous_finding_id == self.id:
            errors["previous_finding"] = _(
                "لا يُشار إلى الملاحظة نفسها كملاحظة سابقة."
            )
        if self.previous_finding_id:
            previous = Finding.objects.filter(pk=self.previous_finding_id).first()
            if previous is None or previous.is_deleted:
                errors["previous_finding"] = _(
                    "الملاحظة السابقة غير موجودة أو ملغاة منطقياً."
                )
            elif previous.status == Status.DRAFT:
                errors["previous_finding"] = _(
                    "لا يُشار إلى ملاحظة مسودة كملاحظة سابقة."
                )
            elif previous.is_repeat:
                errors["previous_finding"] = _(
                    "لا يُشار إلى ملاحظة متكررة أصلًا كملاحظة سابقة (لا سلاسل تكرار)."
                )
        if errors:
            raise ValidationError(errors)

    def _refresh_derived(self):
        self.severity = compute_severity(self.likelihood, self.impact)
        self.appetite_level = RISK_CATEGORY_APPETITE[self.risk_category]
        self.standard_closure_days = STANDARD_CLOSURE_DAYS[self.severity]
        if self.severity in MATERIAL_SEVERITIES:
            self.is_material = True
        elif self.is_material and not self.materiality_overridden_by_id:
            # م-12: الجوهرية التلقائية تتبع الخطورة؛ خفضها دون «عالي» يمسحها ما لم يكن وسماً يدوياً مسبَّباً.
            self.is_material = False
        self._refresh_closure_due_date()

    def _refresh_closure_due_date(self):
        if self.approved_at is not None and self.standard_closure_days is not None:
            self.closure_due_date = self.approved_at.date() + timedelta(
                days=self.standard_closure_days
            )
        else:
            self.closure_due_date = None

    @property
    def is_overdue(self):
        if self.status == Status.CLOSED or self.closure_due_date is None:
            return False
        return self.closure_due_date < timezone.localdate()

    def _next_finding_number(self):
        sequences = []
        for number in Finding.objects.filter(engagement=self.engagement).values_list(
            "finding_number", flat=True
        ):
            _, _, suffix = number.rpartition(".")
            if suffix.isdigit():
                sequences.append(int(suffix))
        return f"{self.engagement.engagement_number}.{max(sequences, default=0) + 1}"

    def save(self, *args, **kwargs):
        old_status = None
        if self._state.adding:
            if self.historically_imported and not _import_stamping_allowed.get():
                raise ValidationError(
                    _(
                        "علامة الاستيراد التاريخي تُضبط عبر مسار استيراد التقارير فقط."
                    )
                )
            if self.status != Status.DRAFT:
                raise ValidationError(
                    _("تُنشأ الملاحظة مسودةً فقط؛ الانتقالات عبر مسار دورة الحياة.")
                )
            if self.engagement.status not in NON_TERMINAL_ENGAGEMENT_STATUSES:
                raise ValidationError(_("لا تُنشأ ملاحظات في مهمة مكتملة أو ملغاة."))
            self._refresh_derived()
            if not self.finding_number:
                self.finding_number = self._next_finding_number()
            if (
                self.source == Source.REGULATORY_REPORT or self.tolerance_breach
            ) and self.regulatory_hold_lifted_at is None:
                self.regulatory_hold = True
        else:
            old = Finding.objects.get(pk=self.pk)
            old_status = old.status
            if (
                self.historically_imported
                and not old.historically_imported
                and not _import_stamping_allowed.get()
            ):
                raise ValidationError(
                    _(
                        "علامة الاستيراد التاريخي تُضبط عبر مسار استيراد التقارير فقط."
                    )
                )
            if old_status != self.status and self.status not in STATUS_TRANSITIONS.get(
                old_status, set()
            ):
                raise ValidationError(
                    _("انتقال حالة غير مصرَّح به في دورة حياة الملاحظة.")
                )
            if (
                self.status == Status.APPROVED
                and old_status != Status.APPROVED
                and not self.recommendations.filter(is_deleted=False).exists()
            ):
                raise ValidationError(
                    _("لا تُعتمد ملاحظة دون توصية واحدة على الأقل غير ملغاة.")
                )
            if (
                self.status == Status.APPROVED
                and old_status != Status.APPROVED
                and self.submitted_at is None
            ):
                raise ValidationError(
                    _("لا تُعتمد الملاحظة دون تقديم سابق للاعتماد.")
                )
            if (
                self.status == Status.APPROVED
                and old_status != Status.APPROVED
                and self.engagement.status not in NON_TERMINAL_ENGAGEMENT_STATUSES
            ):
                raise ValidationError(
                    _("لا تُعتمد ملاحظات في مهمة مكتملة أو ملغاة.")
                )
            if (
                self.likelihood != old.likelihood
                or self.impact != old.impact
                or self.risk_category != old.risk_category
            ):
                self._refresh_derived()
            if (
                self.source == Source.REGULATORY_REPORT or self.tolerance_breach
            ) and self.regulatory_hold_lifted_at is None:
                self.regulatory_hold = True
            self._refresh_closure_due_date()
            if (
                old_status == Status.IN_TREATMENT
                and self.status == Status.CLOSED
                and any(
                    not recommendation.followup_rounds.filter(is_deleted=False).exists()
                    for recommendation in self.recommendations.filter(is_deleted=False)
                )
            ):
                raise ValidationError(
                    _(
                        "لا إغلاق لملاحظة قيد المعالجة قبل جولة متابعة موثقة لكل توصية غير ملغاة."
                    )
                )
            if self.status == Status.CLOSED and (
                old.is_repeat != self.is_repeat
                or old.previous_finding_id != self.previous_finding_id
            ):
                raise ValidationError(
                    _("لا تعديل على علامة التكرار في ملاحظة مغلقة.")
                )
            if self.status == Status.APPROVED and self.approved_at is None:
                self.approved_at = timezone.now()
                self._refresh_closure_due_date()
            if self.status == Status.CLOSED and self.closed_at is None:
                self.closed_at = timezone.now()
        self.clean()
        super().save(*args, **kwargs)
        if old_status is not None and old_status != self.status:
            self.recommendations.all().update(status=self.status)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            _("لا حذف نهائي للملاحظات؛ الإلغاء منطقي فقط.")
        )

    def archive(self, user):
        if self.is_deleted:
            raise ValidationError(_("الملاحظة ملغاة منطقياً مسبقاً."))
        if self.status != Status.DRAFT:
            raise ValidationError(_("لا يُلغى إلا ملاحظة في حالة المسودة."))
        if self.prepared_by_id != user.id:
            raise ValidationError(_("لا تُلغى الملاحظة إلا من كاتبها."))
        self.is_deleted = True
        self.deleted_by = user
        self.deleted_at = timezone.now()
        self.save(update_fields=["is_deleted", "deleted_by", "deleted_at", "updated_at"])


class Recommendation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    finding = models.ForeignKey(
        "findings.Finding",
        on_delete=models.PROTECT,
        related_name="recommendations",
    )
    title_ar = models.CharField(max_length=300)
    title_en = models.CharField(max_length=300, blank=True)
    text_ar = models.TextField()
    text_en = models.TextField(blank=True)
    status = models.CharField(max_length=32, choices=Status.choices, editable=False)
    classification = models.CharField(max_length=32, editable=False)
    circulation_scope = models.CharField(max_length=32, editable=False)
    is_deleted = models.BooleanField(default=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="recommendations_deleted",
    )
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["finding", "created_at"]

    def __str__(self):
        return f"{self.finding.finding_number} \u2014 {self.title_ar}"

    def clean(self):
        errors = {}
        if not self.title_ar.strip():
            errors["title_ar"] = _("العنوان العربي إلزامي.")
        if not self.text_ar.strip():
            errors["text_ar"] = _("نص التوصية إلزامي.")
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.status = self.finding.status
        self.classification = self.finding.classification
        self.circulation_scope = self.finding.circulation_scope
        self.clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            _("لا حذف نهائي للتوصيات؛ الإلغاء منطقي فقط.")
        )

    def archive(self, user):
        if self.is_deleted:
            raise ValidationError(_("التوصية ملغاة منطقياً مسبقاً."))
        if self.finding.status != Status.DRAFT:
            raise ValidationError(_("لا يُلغى إلا توصية في ملاحظة مسودة."))
        if self.finding.prepared_by_id != user.id:
            raise ValidationError(_("لا تُلغى التوصية إلا من كاتب الملاحظة."))
        self.is_deleted = True
        self.deleted_by = user
        self.deleted_at = timezone.now()
        self.save(update_fields=["is_deleted", "deleted_by", "deleted_at", "updated_at"])


class FollowupRoundStatus(models.TextChoices):
    IN_PROGRESS = "in_progress", _("قيد التنفيذ")
    PARTIALLY_DONE = "partially_done", _("منجز جزئياً")
    COMPLETED = "completed", _("منجز")
    NOT_DONE = "not_done", _("غير منجز")


ROUND_ALLOWED_FINDING_STATUSES = frozenset(
    {
        Status.SENT_TO_AUDITEE,
        Status.AWAITING_RESPONSE,
        Status.RESPONDED,
        Status.IN_TREATMENT,
    }
)


class FollowupRound(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recommendation = models.ForeignKey(
        "findings.Recommendation",
        on_delete=models.PROTECT,
        related_name="followup_rounds",
    )
    round_number = models.PositiveSmallIntegerField(editable=False)
    status = models.CharField(max_length=32, choices=FollowupRoundStatus.choices)
    progress_notes = models.TextField(blank=True)
    target_date = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="followup_rounds_created",
    )
    is_deleted = models.BooleanField(default=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="followup_rounds_deleted",
    )
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["recommendation", "round_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["recommendation", "round_number"],
                condition=models.Q(is_deleted=False),
                name="uniq_followup_round_number_active",
            ),
        ]

    def __str__(self):
        return f"{self.recommendation.finding.finding_number} — جولة {self.round_number}"

    def clean(self):
        errors = {}
        if self.status in (
            FollowupRoundStatus.COMPLETED,
            FollowupRoundStatus.NOT_DONE,
        ) and not self.progress_notes.strip():
            errors["progress_notes"] = _(
                "ملاحظات التقدم إلزامية عند الإنجاز أو عدم الإنجاز."
            )
        if self.recommendation_id:
            finding = self.recommendation.finding
            if finding.status not in ROUND_ALLOWED_FINDING_STATUSES:
                errors["recommendation"] = _(
                    "لا جولات متابعة إلا على ملاحظة أرسلت لعميل التدقيق ولم تُغلق."
                )
            if finding.is_deleted:
                errors["recommendation"] = _("لا جولات متابعة على ملاحظة ملغاة منطقياً.")
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError(
                _("جولات المتابعة غير قابلة للتعديل؛ ألغِ الجولة وسجل جولة جديدة.")
            )
        # م-13: أعلى رقم نشط + 1 لا عدد النشطة + 1، فإلغاء جولة وسطى لا يصطدم بقيد التفرد؛
        # يُستدعى تحت قفل صف الملاحظة في الواجهة فيتسلسل مع الجولات المتزامنة.
        highest = FollowupRound.objects.filter(
            recommendation=self.recommendation, is_deleted=False
        ).aggregate(highest=models.Max("round_number"))["highest"]
        self.round_number = (highest or 0) + 1
        self.clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            _("لا حذف نهائي لجولات المتابعة؛ الإلغاء منطقي فقط.")
        )

    def cancel(self, user):
        if (
            self.is_deleted
            or type(self)
            .objects.filter(pk=self.pk, is_deleted=True)
            .exists()
        ):
            raise ValidationError(_("جولة المتابعة ملغاة منطقياً مسبقاً."))
        type(self).objects.filter(pk=self.pk).update(
            is_deleted=True,
            deleted_by=user,
            deleted_at=timezone.now(),
        )
