import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Cast
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.findings.models import Status


class Stance(models.TextChoices):
    AGREE = "agree", _("موافقة")
    OBJECT = "object", _("اعتراض")


class ReviewDecision(models.TextChoices):
    ACCEPTED = "accepted", _("قبول الرد")
    CLARIFICATION_REQUESTED = "clarification_requested", _("طلب استيضاح")
    OBJECTION_KEPT = "objection_kept", _("إبقاء الملاحظة مع تسجيل الاعتراض")


# قرار المراجعة مقيّد بموقف عميل التدقيق (PRD 4.2.1؛ ع-13): القبول لرد الموافقة وحده لأنه ينقل
# الملاحظة إلى «قيد المعالجة» بخطته وتاريخه، والإبقاء مع تسجيل الاعتراض لرد الاعتراض وحده لأنه يغلقها؛
# وطلب الاستيضاح متاح للموقفين.
ALLOWED_REVIEW_DECISIONS = {
    Stance.AGREE: frozenset({ReviewDecision.ACCEPTED, ReviewDecision.CLARIFICATION_REQUESTED}),
    Stance.OBJECT: frozenset({ReviewDecision.OBJECTION_KEPT, ReviewDecision.CLARIFICATION_REQUESTED}),
}


def decision_allowed_for_stance(stance, decision):
    return decision in ALLOWED_REVIEW_DECISIONS.get(stance, frozenset())


MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024

MUTABLE_FIELDS = frozenset(
    {
        "is_deleted",
        "deleted_by",
        "deleted_at",
        "updated_at",
    }
)
REVIEW_FIELDS = frozenset(
    {
        "review_decision",
        "auditor_comment",
        "reviewed_by",
        "reviewed_at",
    }
)


def attachment_upload_path(instance, filename):
    return f"response_attachments/{instance.response_id}/{uuid.uuid4().hex}"


class ManagementResponse(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    finding = models.ForeignKey(
        "findings.Finding",
        on_delete=models.PROTECT,
        related_name="management_responses",
    )
    version = models.PositiveSmallIntegerField(editable=False)
    stance = models.CharField(max_length=16, choices=Stance.choices)
    objection_justification = models.TextField(blank=True)
    processing_plan = models.TextField(blank=True)
    target_date = models.DateField(null=True, blank=True)
    response_deadline = models.DateTimeField()
    deadline_reason = models.TextField(blank=True)
    review_decision = models.CharField(
        max_length=32,
        choices=ReviewDecision.choices,
        null=True,
        blank=True,
        editable=False,
    )
    auditor_comment = models.TextField(blank=True, editable=False)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="management_responses_reviewed",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True, editable=False)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="management_responses_submitted",
    )
    submitted_at = models.DateTimeField(auto_now_add=True)
    is_deleted = models.BooleanField(default=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="management_responses_deleted",
    )
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["finding", "version"]
        constraints = [
            models.UniqueConstraint(
                fields=["finding", "version"],
                name="uq_management_response_version_per_finding",
            ),
            models.CheckConstraint(
                condition=~models.Q(stance=Stance.OBJECT) | ~models.Q(objection_justification=""),
                name="chk_response_objection_requires_justification",
            ),
            models.CheckConstraint(
                condition=~models.Q(stance=Stance.AGREE)
                | (
                    ~models.Q(processing_plan="")
                    & models.Q(target_date__isnull=False)
                ),
                name="chk_response_agree_requires_plan_and_target_date",
            ),
            models.CheckConstraint(
                condition=~models.Q(stance=Stance.AGREE) | models.Q(objection_justification=""),
                name="chk_response_agree_without_justification",
            ),
            models.CheckConstraint(
                condition=models.Q(target_date__isnull=True)
                | models.Q(submitted_at__isnull=True)
                | models.Q(
                    target_date__gte=Cast("submitted_at", models.DateField())
                ),
                name="chk_response_target_date_not_before_submission",
            ),
            models.CheckConstraint(
                condition=~models.Q(review_decision__isnull=False)
                | (
                    models.Q(reviewed_by__isnull=False)
                    & models.Q(reviewed_at__isnull=False)
                ),
                name="chk_response_review_requires_reviewer",
            ),
        ]

    def __str__(self):
        return f"{self.finding.finding_number} — {self.get_stance_display()} (v{self.version})"

    def clean(self):
        errors = {}
        if self.stance == Stance.AGREE:
            if not self.processing_plan.strip():
                errors["processing_plan"] = _("خطة المعالجة إلزامية عند الموافقة.")
            if self.target_date is None:
                errors["target_date"] = _("التاريخ المستهدف للإنجاز إلزامي عند الموافقة.")
            if self.objection_justification.strip():
                errors["objection_justification"] = _("مبررات الاعتراض تُترك فارغة عند الموافقة.")
        elif self.stance == Stance.OBJECT and not self.objection_justification.strip():
            errors["objection_justification"] = _("مبررات الاعتراض إلزامية عند الاعتراض.")
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        update_fields = kwargs.get("update_fields")
        if not self._state.adding:
            requested = set(update_fields) if update_fields is not None else None
            if requested is None:
                raise ValidationError(
                    _("نسخ الردود غير قابلة للتعديل بعد الحفظ.")
                )
            if not requested <= REVIEW_FIELDS | MUTABLE_FIELDS:
                raise ValidationError(
                    _("نسخ الردود غير قابلة للتعديل بعد الحفظ.")
                )
            review_touched = requested & REVIEW_FIELDS
            if review_touched:
                old = ManagementResponse.objects.get(pk=self.pk)
                if old.review_decision is not None or self.review_decision is None:
                    raise ValidationError(_("سجل المراجعة يُكتب مرة واحدة ولا يُعدَّل."))
        else:
            if self.finding.status != Status.AWAITING_RESPONSE:
                raise ValidationError(
                    _("لا يُقدَّم رد إلا على ملاحظة في حالة «بانتظار الرد».")
                )
            if self.target_date is not None and self.target_date < timezone.localdate():
                raise ValidationError(
                    _("التاريخ المستهدف للإنجاز لا يسبق تاريخ تقديم الرد.")
                )
            last_version = ManagementResponse.objects.filter(
                finding=self.finding
            ).aggregate(latest=models.Max("version"))["latest"] or 0
            self.version = last_version + 1
        self.clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            _("لا حذف نهائي لنسخ الردود؛ الإلغاء منطقي فقط.")
        )

    def cancel(self, user):
        if self.is_deleted:
            raise ValidationError(_("الرد ملغى منطقياً مسبقاً."))
        self.is_deleted = True
        self.deleted_by = user
        self.deleted_at = timezone.now()
        self.save(update_fields=["is_deleted", "deleted_by", "deleted_at", "updated_at"])

    def record_review(self, user, decision, comment=""):
        if self.review_decision is not None:
            raise ValidationError(_("سجل المراجعة يُكتب مرة واحدة ولا يُعدَّل."))
        if not decision_allowed_for_stance(self.stance, decision):
            raise ValidationError(_("قرار المراجعة لا يتوافق مع موقف عميل التدقيق من الملاحظة."))
        self.review_decision = decision
        self.auditor_comment = comment
        self.reviewed_by = user
        self.reviewed_at = timezone.now()
        self.save(
            update_fields=[
                "review_decision",
                "auditor_comment",
                "reviewed_by",
                "reviewed_at",
                "updated_at",
            ]
        )


class ResponseAttachment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    response = models.ForeignKey(
        "responses.ManagementResponse",
        on_delete=models.PROTECT,
        related_name="attachments",
    )
    file = models.FileField(upload_to=attachment_upload_path, max_length=300)
    original_name = models.CharField(max_length=300)
    size_bytes = models.BigIntegerField()
    content_type = models.CharField(max_length=120, blank=True)
    sha256 = models.CharField(max_length=64, editable=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="response_attachments_uploaded",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    is_deleted = models.BooleanField(default=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="response_attachments_deleted",
    )
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["response", "uploaded_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(size_bytes__gt=0)
                & models.Q(size_bytes__lte=MAX_ATTACHMENT_BYTES),
                name="chk_response_attachment_size_within_limit",
            ),
        ]

    def __str__(self):
        return f"{self.original_name} ({self.response.finding.finding_number})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            update_fields = kwargs.get("update_fields")
            requested = set(update_fields) if update_fields is not None else None
            if requested is None or not requested <= MUTABLE_FIELDS:
                raise ValidationError(
                    _("مرفقات الأدلة غير قابلة للتعديل بعد الحفظ.")
                )
        if self.size_bytes <= 0 or self.size_bytes > MAX_ATTACHMENT_BYTES:
            raise ValidationError(
                _("حجم المرفق يتجاوز الحد المسموح (10MB) أو غير صالح.")
            )
        self.clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            _("لا حذف نهائي لمرفقات الأدلة؛ الإلغاء منطقي فقط.")
        )

    def archive(self, user):
        if self.is_deleted:
            raise ValidationError(_("المرفق ملغى منطقياً مسبقاً."))
        self.is_deleted = True
        self.deleted_by = user
        self.deleted_at = timezone.now()
        self.save(update_fields=["is_deleted", "deleted_by", "deleted_at", "updated_at"])
