import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.engagements.models import EngagementStatus
from apps.universe.models import RiskAppetite
from apps.workpapers.models import NON_TERMINAL_ENGAGEMENT_STATUSES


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
        Impact.NEGLIGIBLE: Severity.LOW,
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
    effect = models.TextField()
    statement = models.TextField()
    recommendation_summary = models.TextField()
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.DRAFT)
    opened_at = models.DateTimeField(auto_now_add=True)
    sent_to_auditee_at = models.DateTimeField(null=True, blank=True)
    response_deadline = models.DateTimeField(null=True, blank=True)
    response_deadline_reason = models.CharField(max_length=300, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    standard_closure_days = models.PositiveSmallIntegerField(null=True, blank=True, editable=False)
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
                | (models.Q(approved_by__isnull=False) & models.Q(approved_at__isnull=False)),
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
        if not self.effect.strip():
            errors["effect"] = _("الأثر الوصفي إلزامي.")
        if not self.recommendation_summary.strip():
            errors["recommendation_summary"] = _("التوصية المختصرة إلزامية.")
        if self.status == Status.APPROVED and (not self.approved_by_id or self.approved_at is None):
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
        if errors:
            raise ValidationError(errors)

    def _refresh_derived(self):
        self.severity = compute_severity(self.likelihood, self.impact)
        self.appetite_level = RISK_CATEGORY_APPETITE[self.risk_category]
        self.standard_closure_days = STANDARD_CLOSURE_DAYS[self.severity]
        if self.severity in MATERIAL_SEVERITIES:
            self.is_material = True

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
                self.likelihood != old.likelihood
                or self.impact != old.impact
                or self.risk_category != old.risk_category
            ):
                self._refresh_derived()
            if (
                self.source == Source.REGULATORY_REPORT or self.tolerance_breach
            ) and self.regulatory_hold_lifted_at is None:
                self.regulatory_hold = True
            if self.status == Status.APPROVED and self.approved_at is None:
                self.approved_at = timezone.now()
            if self.status == Status.CLOSED and self.closed_at is None:
                self.closed_at = timezone.now()
        self.clean()
        super().save(*args, **kwargs)
        if old_status is not None and old_status != self.status:
            self.recommendations.all().update(status=self.status)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            _("لا حذف نهائي للملاحظات؛ الإلغاء منطقي فقط (PRD 4.3).")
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
            _("لا حذف نهائي للتوصيات؛ الإلغاء منطقي فقط (PRD 4.3).")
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
