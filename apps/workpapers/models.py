import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.engagements.models import EngagementStatus, WorkProgramProcedure
from apps.workpapers.storage import evidence_upload_to


class Status(models.TextChoices):
    DRAFT = "draft", _("مسودة")
    SUBMITTED_FOR_REVIEW = "submitted_for_review", _("مقدَّمة للمراجعة")
    REVIEWED = "reviewed", _("مُراجَعة")
    RETURNED_FOR_REVISION = "returned_for_revision", _("معادة للتعديل")


STATUS_TRANSITIONS = {
    Status.DRAFT: {Status.SUBMITTED_FOR_REVIEW},
    Status.SUBMITTED_FOR_REVIEW: {Status.REVIEWED, Status.RETURNED_FOR_REVISION},
    Status.RETURNED_FOR_REVISION: {Status.DRAFT},
    Status.REVIEWED: {Status.RETURNED_FOR_REVISION},
}

NON_TERMINAL_ENGAGEMENT_STATUSES = {
    EngagementStatus.PLANNED,
    EngagementStatus.IN_PROGRESS,
    EngagementStatus.UNDER_REVIEW,
    EngagementStatus.REPORTING,
}


class Workpaper(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    procedure = models.ForeignKey(
        WorkProgramProcedure,
        on_delete=models.PROTECT,
        related_name="workpapers",
    )
    title_ar = models.CharField(max_length=300)
    title_en = models.CharField(max_length=300, blank=True)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.DRAFT)
    classification = models.CharField(max_length=32, default="secret", blank=False)
    circulation_scope = models.CharField(max_length=32, default="limited_distribution", blank=False)
    return_reason = models.CharField(max_length=300, blank=True)
    review_notes = models.TextField(blank=True)
    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="workpapers_prepared",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="workpapers_reviewed",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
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
        ordering = ["procedure", "created_at"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(status=Status.RETURNED_FOR_REVISION) | ~models.Q(return_reason=""),
                name="chk_workpaper_returned_requires_reason",
            ),
            models.CheckConstraint(
                condition=~models.Q(status=Status.REVIEWED)
                | (models.Q(reviewed_by__isnull=False) & models.Q(reviewed_at__isnull=False)),
                name="chk_workpaper_reviewed_requires_reviewer",
            ),
        ]

    def __str__(self):
        return f"{self.procedure.work_program.engagement.engagement_number} — {self.title_ar}"

    @property
    def engagement(self):
        return self.procedure.work_program.engagement

    def clean(self):
        errors = {}
        if not self.title_ar.strip():
            errors["title_ar"] = _("العنوان العربي إلزامي.")
        if self.status == Status.RETURNED_FOR_REVISION and not self.return_reason.strip():
            errors["return_reason"] = _("سبب إعادة الورقة للتعديل إلزامي.")
        if self.status == Status.REVIEWED and not self.reviewed_by_id:
            errors["reviewed_by"] = _("لا تُراجَع ورقة العمل دون تسجيل المراجِع والتاريخ والوقت.")
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.status != Status.DRAFT:
                raise ValidationError(_("تُنشأ ورقة العمل مسودةً فقط؛ الانتقالات عبر مسار دورة الحياة."))
            if self.engagement.status not in NON_TERMINAL_ENGAGEMENT_STATUSES:
                raise ValidationError(_("لا تُنشأ أوراق عمل في مهمة مكتملة أو ملغاة."))
        else:
            old = Workpaper.objects.get(pk=self.pk)
            if old.status != self.status and self.status not in STATUS_TRANSITIONS.get(old.status, set()):
                raise ValidationError(_("انتقال حالة غير مصرَّح به في دورة حياة ورقة العمل."))
            if old.status != self.status:
                # ن-39: تواريخ التقديم والمراجعة تخص الدورة الجارية لا الأولى بعد الإرجاع.
                if self.status == Status.SUBMITTED_FOR_REVIEW:
                    self.submitted_at = None
                if self.status in {Status.SUBMITTED_FOR_REVIEW, Status.RETURNED_FOR_REVISION}:
                    self.reviewed_at = None
                    if self.status == Status.RETURNED_FOR_REVISION:
                        self.reviewed_by = None
                if self.status == Status.REVIEWED:
                    self.reviewed_at = None
        self.clean()
        if self.status == Status.SUBMITTED_FOR_REVIEW and self.submitted_at is None:
            self.submitted_at = timezone.now()
        if self.status == Status.REVIEWED and self.reviewed_at is None:
            self.reviewed_at = timezone.now()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("لا حذف نهائي لأوراق العمل؛ الإلغاء منطقي فقط."))

    def archive(self, user):
        if self.is_deleted:
            raise ValidationError(_("ورقة العمل ملغاة منطقياً مسبقاً."))
        if self.status != Status.DRAFT:
            raise ValidationError(_("لا يُلغى إلا ورقة عمل في حالة المسودة."))
        self.is_deleted = True
        self.updated_by = user
        self.save(update_fields=["is_deleted", "updated_by", "updated_at"])


class EvidenceFile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workpaper = models.ForeignKey(
        Workpaper,
        on_delete=models.PROTECT,
        related_name="evidence_files",
    )
    file = models.FileField(upload_to=evidence_upload_to, max_length=500)
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100, blank=True)
    size_bytes = models.BigIntegerField()
    sha256 = models.CharField(max_length=64)
    pan_attestation = models.BooleanField(default=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="evidence_files_uploaded",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    is_deleted = models.BooleanField(default=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["workpaper", "uploaded_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(size_bytes__gt=0),
                name="chk_evidence_size_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(pan_attestation=True),
                name="chk_evidence_pan_attestation",
            ),
        ]

    def __str__(self):
        return f"{self.workpaper.title_ar} — {self.original_filename}"

    @property
    def engagement(self):
        return self.workpaper.engagement

    def clean(self):
        errors = {}
        if self.size_bytes is None or self.size_bytes <= 0:
            errors["size_bytes"] = _("حجم الدليل يجب أن يكون رقماً موجباً.")
        if not self.pan_attestation:
            errors["pan_attestation"] = _("إقرار الرافع بخلو الملف من أرقام البطاقات الكاملة إلزامي.")
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("لا حذف نهائي للأدلة؛ السحب منطقي فقط."))

    def withdraw(self, user):
        if self.is_deleted:
            raise ValidationError(_("الدليل مسحوب منطقياً مسبقاً."))
        if self.uploaded_by_id != user.id:
            raise ValidationError(_("لا يسحب الدليل إلا الرافع نفسه."))
        if self.workpaper.status == Status.REVIEWED:
            raise ValidationError(_("لا يُسحب الدليل بعد مراجعة ورقة العمل."))
        self.is_deleted = True
        self.deleted_by = user
        self.deleted_at = timezone.now()
        self.save(update_fields=["is_deleted", "deleted_by", "deleted_at"])
