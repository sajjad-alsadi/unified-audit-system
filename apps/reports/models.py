import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.engagements.models import Engagement
from apps.planning.models import Quarter


class ReportType(models.TextChoices):
    DEPARTMENT_MONTHLY = "department_monthly", _("التقرير الشهري للقسم")
    QUARTERLY = "quarterly", _("التقرير الفصلي")
    COMPLIANCE_SEMIANNUAL = "compliance_semiannual", _("متطلبات تقارير الامتثال (نصف سنوي)")
    ENGAGEMENT_RESULTS = "engagement_results", _("تقرير نتائج تدقيق الأعمال")
    EXTERNAL_EVENT = "external_event", _("المشاركة في حدث خارجي")
    OPS_PROGRESS = "ops_progress", _("تقرير سير تنفيذ أنشطة التدقيق")
    OPS_FOLLOWUP = "ops_followup", _("تقرير متابعة إغلاق الملاحظات")
    OPS_CRITICAL = "ops_critical", _("تقرير خاص عند ظهور ملاحظات جوهرية أو مخاطر عالية")
    ROLE_EXCHANGE = "role_exchange", _("تقرير تبادل الأدوار")
    ANNUAL_INTERNAL_AUDIT = "annual_internal_audit", _("التقرير السنوي للتدقيق الداخلي")
    MANAGEMENT_PACK = "management_pack", _("حزمة التقرير الإداري")


class ReportState(models.TextChoices):
    DRAFT = "draft", _("مسودة")
    UNDER_REVIEW = "under_review", _("قيد مراجعة الشعبة")
    APPROVED = "approved", _("معتمد")
    ISSUED = "issued", _("صادر")
    CORRECTED = "corrected", _("مُصحَّح")


STATE_TRANSITIONS = {
    ReportState.DRAFT: {ReportState.UNDER_REVIEW},
    ReportState.UNDER_REVIEW: {ReportState.DRAFT, ReportState.APPROVED},
    ReportState.APPROVED: {ReportState.ISSUED},
    ReportState.ISSUED: {ReportState.CORRECTED},
    ReportState.CORRECTED: set(),
}


class RecipientEntity(models.TextChoices):
    DELEGATED_MANAGER = "delegated_manager", _("المدير المفوَّض")
    COMPLIANCE = "compliance", _("قسم الامتثال")
    RISK_MANAGEMENT = "risk_management", _("إدارة المخاطر")
    INTERNAL_AUDIT_HEAD = "internal_audit_head", _("رئيس التدقيق الداخلي")
    OTHER = "other", _("جهة أخرى")


class TextKey(models.TextChoices):
    INTRODUCTION = "introduction", _("المقدمة")
    CLARIFICATIONS = "clarifications", _("الإيضاحات")


class ImportState(models.TextChoices):
    PREVIEWED = "previewed", _("تمت المعاينة")
    COMMITTED = "committed", _("تم الالتزام")
    REJECTED = "rejected", _("مرفوض")


def version_upload_path(instance, filename):
    return f"reports/versions/{instance.report_id}/{uuid.uuid4().hex}/{filename}"


def import_upload_path(instance, filename):
    return f"reports/imports/{uuid.uuid4().hex}/{filename}"


class PeriodicReport(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report_type = models.CharField(max_length=32, choices=ReportType.choices)
    engagement = models.ForeignKey(
        Engagement,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reports",
    )
    period_year = models.PositiveSmallIntegerField()
    period_quarter = models.CharField(
        max_length=8,
        choices=Quarter.choices,
        blank=True,
    )
    period_month = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(12)],
    )
    report_number = models.PositiveIntegerField()
    state = models.CharField(
        max_length=16,
        choices=ReportState.choices,
        default=ReportState.DRAFT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="reports_created",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reports_reviewed",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reports_approved",
    )
    issued_at = models.DateTimeField(null=True, blank=True)
    # لقطة المحتوى المعتمد (م-36): تُجمَّد عند الاعتماد ويُصدر منها، لا من البيانات الحية.
    approved_content = models.JSONField(null=True, blank=True, editable=False)
    approved_content_sha256 = models.CharField(max_length=64, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-period_year", "-report_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["period_year", "report_number"],
                name="uniq_report_number_per_year",
            ),
        ]
        indexes = [
            models.Index(fields=["report_type", "period_year"]),
            models.Index(fields=["state", "period_year"]),
        ]

    def __str__(self):
        return f"{self.get_report_type_display()} — {self.period_year}/{self.report_number}"

    def clean(self):
        if self.report_type == ReportType.ENGAGEMENT_RESULTS and self.engagement_id is None:
            raise ValidationError(_("تقرير نتائج تدقيق الأعمال يتطلب ربط مهمة تدقيق."))
        self._check_segregation_of_duties()

    def _check_segregation_of_duties(self, target_state=None):
        """فصل المهام في دورة التقرير (PRD 9.3): المراجع ≠ المُعِدّ، والمعتمد ≠ المُعِدّ وغير المراجع.

        يُفحص عند الانتقال إلى الحالة المعنية (target_state) أو كلما كانت الحقول مضبوطة (clean)،
        فلا تتأثر سجلات تاريخية سبقت القيد عند انتقالات لاحقة لا تمسّ المراجعة أو الاعتماد.
        """
        check_review = target_state in (None, ReportState.UNDER_REVIEW)
        check_approval = target_state in (None, ReportState.APPROVED)
        if check_review and self.reviewed_by_id is not None and self.reviewed_by_id == self.created_by_id:
            raise ValidationError(_("مراجع التقرير يجب أن يختلف عن مُعِدّه (فصل المهام)."))
        if check_approval and self.approved_by_id is not None and self.approved_by_id in {
            self.created_by_id,
            self.reviewed_by_id,
        }:
            raise ValidationError(
                _("معتمد التقرير يجب أن يختلف عن مُعِدّه وعن مراجعه (فصل المهام).")
            )

    def save(self, *args, **kwargs):
        if not self._state.adding:
            old = (
                type(self)
                .objects.filter(pk=self.pk)
                .values("state", "reviewed_by_id", "approved_content", "approved_content_sha256")
                .first()
            )
            old_state = old["state"] if old else None
            if old is not None and old["approved_content"] is not None and (
                old["approved_content"] != self.approved_content
                or old["approved_content_sha256"] != self.approved_content_sha256
            ):
                # اللقطة المعتمدة تُكتب مرة واحدة (م-36).
                raise ValidationError(_("محتوى التقرير المعتمد مُجمَّد ولا يقبل التعديل بعد الاعتماد."))
            if (
                old is not None
                and self.reviewed_by_id is not None
                and old["reviewed_by_id"] != self.reviewed_by_id
            ):
                # المراجعة خطوة مستقلة (ن-11): المراجع ≠ المُعِدّ ولو لم تتغير الحالة.
                self._check_segregation_of_duties(target_state=ReportState.UNDER_REVIEW)
            if old_state is not None and old_state != self.state:
                if self.state not in STATE_TRANSITIONS.get(old_state, set()):
                    raise ValidationError(_("انتقال حالة التقرير غير مسموح وفق المسار المعتمد."))
                if self.state in (ReportState.UNDER_REVIEW, ReportState.APPROVED):
                    self._check_segregation_of_duties(target_state=self.state)
                if self.state == ReportState.APPROVED and self.reviewed_by_id is None:
                    raise ValidationError(_("لا يُعتمد التقرير قبل إتمام مراجعة الشعبة."))
                if (
                    self.state == ReportState.APPROVED
                    and self.report_type == ReportType.ANNUAL_INTERNAL_AUDIT
                    and not AnnualAuditOpinion.objects.filter(
                        report=self,
                        approved_at__isnull=False,
                    ).exclude(body="").exists()
                ):
                    raise ValidationError(
                        _("لا يُعتمد التقرير السنوي دون رأي مهني مكتمل ومعتمد.")
                    )
        super().save(*args, **kwargs)

    @property
    def is_issued(self):
        return self.state in {ReportState.ISSUED, ReportState.CORRECTED}

    @property
    def engagement_ref(self):
        if self.engagement_id is None:
            return "—"
        quarter = self.engagement.quarter.upper() if self.engagement.quarter else "—"
        return f"{self.engagement.engagement_number}-{quarter}-{self.engagement.engagement_year}"


class VersionQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError(
            _("إصدارات التقارير الرسمية append-only — لا حذف نهائي.")
        )


class ReportVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report = models.ForeignKey(
        PeriodicReport,
        on_delete=models.PROTECT,
        related_name="versions",
    )
    version_no = models.PositiveIntegerField(default=1)
    file = models.FileField(upload_to=version_upload_path, max_length=500)
    sha256 = models.CharField(max_length=64, blank=True)
    # بصمة لقطة المحتوى الذي وُلِّد منه الملف، وسبب التصحيح للنسخ المصحِّحة (م-36).
    content_sha256 = models.CharField(max_length=64, blank=True)
    correction_reason = models.TextField(blank=True)
    is_watermarked = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="report_versions_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version_no"]
        constraints = [
            models.UniqueConstraint(
                fields=["report", "version_no"],
                name="uniq_version_no_per_report",
            ),
        ]

    objects = VersionQuerySet.as_manager()

    def __str__(self):
        return f"{self.report} — إصدار {self.version_no}"

    def save(self, *args, **kwargs):
        import hashlib

        if self._state.adding:
            if not self.sha256:
                digest = hashlib.sha256()
                for chunk in self.file.chunks():
                    digest.update(chunk)
                self.sha256 = digest.hexdigest()
                self.file.seek(0)
            super().save(*args, **kwargs)
            return
        old = ReportVersion.objects.get(pk=self.pk)
        if old.sha256 and self.sha256 != old.sha256:
            raise ValidationError(
                _("بصمة نسخة التقرير غير قابلة للتعديل بعد الحفظ (سلامة السجل الرسمي).")
            )
        if self.file != old.file:
            raise ValidationError(
                _("ملف نسخة التقرير غير قابل للاستبدال بعد الحفظ؛ أنشئ نسخة جديدة.")
            )
        if (
            old.version_no != self.version_no
            or old.report_id != self.report_id
            or old.created_by_id != self.created_by_id
            or old.content_sha256 != self.content_sha256
            or old.correction_reason != self.correction_reason
        ):
            raise ValidationError(
                _("حقول نسخة التقرير الرسمية غير قابلة للتعديل بعد الحفظ.")
            )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            _("إصدارات التقارير الرسمية append-only — لا حذف نهائي.")
        )


class DistributionQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError(_("سجل توزيع التقارير append-only — لا حذف."))


class ReportDistribution(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(
        ReportVersion,
        on_delete=models.PROTECT,
        related_name="distributions",
    )
    recipient_entity = models.CharField(max_length=32, choices=RecipientEntity.choices)
    distributed_on = models.DateField()
    channel = models.CharField(max_length=128)
    distribution_password_encrypted = models.BinaryField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="report_distributions_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = DistributionQuerySet.as_manager()

    class Meta:
        ordering = ["-distributed_on", "-created_at"]
        indexes = [
            models.Index(fields=["version", "distributed_on"]),
            models.Index(fields=["recipient_entity", "distributed_on"]),
        ]

    def __str__(self):
        return f"{self.version} → {self.get_recipient_entity_display()} ({self.distributed_on})"

    def delete(self, *args, **kwargs):
        raise ValidationError(_("سجل توزيع التقارير append-only — لا حذف."))


class ReportTextVersion(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    text_key = models.CharField(max_length=32, choices=TextKey.choices)
    body = models.TextField()
    effective_from = models.DateField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="report_texts_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-effective_from", "-created_at"]
        indexes = [
            models.Index(fields=["text_key", "effective_from"]),
        ]

    def __str__(self):
        return f"{self.get_text_key_display()} — نافذ من {self.effective_from}"


class ReportImportBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source_file = models.FileField(upload_to=import_upload_path, max_length=500)
    state = models.CharField(
        max_length=16,
        choices=ImportState.choices,
        default=ImportState.PREVIEWED,
    )
    rows_total = models.PositiveIntegerField(default=0)
    rows_ok = models.PositiveIntegerField(default=0)
    rows_failed = models.PositiveIntegerField(default=0)
    parsed_rows = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="report_imports_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    committed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="report_imports_committed",
    )
    committed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"دفعة ترحيل {self.id} — {self.get_state_display()}"


def _opinion_freeze_guard(instance):
    if instance._state.adding:
        return
    old = AnnualAuditOpinion.objects.get(pk=instance.pk)
    if old.approved_at is not None:
        if (
            old.body != instance.body
            or old.prepared_by_id != instance.prepared_by_id
            or old.last_edited_by_id != instance.last_edited_by_id
            or old.approved_by_id != instance.approved_by_id
            or old.approved_at != instance.approved_at
        ):
            raise ValidationError(
                _("الرأي المهني المعتمد مُجمَّد ولا يقبل التعديل بعد الاعتماد.")
            )


class AnnualAuditOpinion(models.Model):
    """الرأي المهني المستقل في التقرير السنوي — إدخال يدوي بالكامل (D-08)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report = models.OneToOneField(
        PeriodicReport,
        on_delete=models.PROTECT,
        related_name="annual_opinion",
    )
    body = models.TextField()
    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="annual_opinions_prepared",
    )
    # آخر من حرّر نص الرأي (ع-03): يُمنع من الاعتماد كالمُعِدّ تماماً، فلا يعيد أحدٌ كتابة رأي غيره ثم يعتمده.
    last_edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="annual_opinions_last_edited",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="annual_opinions_approved",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=~models.Q(approved_by=models.F("prepared_by")),
                name="annual_opinion_approver_differs_from_preparer",
            ),
            models.CheckConstraint(
                condition=~models.Q(approved_by=models.F("last_edited_by")),
                name="annual_opinion_approver_differs_from_last_editor",
            ),
        ]

    def __str__(self):
        return f"الرأي المهني — {self.report}"

    @property
    def is_complete(self):
        return bool(self.body.strip()) and self.approved_by_id is not None and self.approved_at is not None

    def clean(self):
        if self.approved_by_id is not None:
            if self.approved_by_id == self.prepared_by_id:
                raise ValidationError(_("معتمد الرأي المهني يجب أن يختلف عن مُعِدّه (فصل المهام)."))
            if self.approved_by_id == self.last_edited_by_id:
                raise ValidationError(
                    _("معتمد الرأي المهني يجب أن يختلف عن آخر من حرّر نصه (فصل المهام).")
                )
            if self.approved_at is None:
                raise ValidationError(_("وقت اعتماد الرأي المهني إلزامي عند الاعتماد."))

    def save(self, *args, **kwargs):
        _opinion_freeze_guard(self)
        self.clean()
        super().save(*args, **kwargs)
