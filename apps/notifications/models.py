import uuid

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class Event(models.TextChoices):
    RESPONSE_STARTED = "response_started", _("بدء مهلة الرد")
    RESPONSE_DEADLINE_REMINDER = "response_deadline_reminder", _("تذكير قبل انتهاء مهلة الرد")
    RESPONSE_OVERDUE = "response_overdue", _("تأخر الرد")
    CLOSURE_OVERDUE = "closure_overdue", _("تجاوز مُدى الإغلاق")
    CRITICAL_FINDING_ALERT = "critical_finding_alert", _("ملاحظة حرجة أو تجاوز حد التحمّل")
    TASK_OVERDUE = "task_overdue", _("مهمة متأخرة")
    AUDIT_DUE_APPROACHING = "audit_due_approaching", _("اقتراب موعد التدقيق")
    SECURITY_ALERT = "security_alert", _("تنبيه أمني")
    STORAGE_CAPACITY_WARNING = "storage_capacity_warning", _("تجاوز عتبة السعة 70%")
    STORAGE_CAPACITY_CRITICAL = "storage_capacity_critical", _("تجاوز عتبة السعة 85%")
    STORAGE_CAPACITY_CHECK_FAILED = "storage_capacity_check_failed", _("فشل فحص السعة")
    TASK_ASSIGNED = "task_assigned", _("إسناد مهمة")
    TASK_STATUS_CHANGED = "task_status_changed", _("تغيّر حالة مهمة")
    ENGAGEMENT_MEMBER = "engagement_member", _("إسناد أو سحب عضو من مهمة التدقيق")
    REPORT_SUBMITTED = "report_submitted", _("تقرير قُدِّم للمراجعة")
    REPORT_RETURNED = "report_returned", _("إرجاع تقرير إلى المسودة")
    REPORT_APPROVED = "report_approved", _("اعتماد تقرير")
    REPORT_ISSUED = "report_issued", _("إصدار أو تصحيح تقرير")
    REPORT_DISTRIBUTED = "report_distributed", _("توزيع تقرير")
    REPORT_CORRECTION_SUBMITTED = "report_correction_submitted", _("تصحيح تقرير ينتظر اعتمادك")
    REPORT_CORRECTION_DECIDED = "report_correction_decided", _("اعتماد تصحيح قدّمته لتقرير أو رفضه")
    PLAN_APPROVED = "plan_approved", _("اعتماد الخطة السنوية")
    PLAN_CHANGED = "plan_changed", _("تعديل الملحق التشغيلي للخطة")
    MFA_RESET = "mfa_reset", _("أُعيد ضبط المصادقة الثنائية لحسابك")
    ACCOUNT_UNLOCKED = "account_unlocked", _("فُتح قفل حسابك")
    ACCESS_REQUEST = "access_request", _("طلب وصول أو قرار بشأنه")
    WORKPAPER_SUBMITTED = "workpaper_submitted", _("ورقة عمل قُدِّمت للمراجعة")
    WORKPAPER_RETURNED = "workpaper_returned", _("قرار مراجعة ورقة عمل")
    FINDING_DECISION = "finding_decision", _("قرار اعتماد ملاحظة أو إرجاعها")
    RESPONSE_DECISION = "response_decision", _("قرار مراجعة رد الإدارة")
    DESTRUCTION_STEP = "destruction_step", _("خطوة في طلب إتلاف")
    CORRESPONDENCE_PENDING = "correspondence_pending", _("كتاب صادر ينتظر مراجعتك أو اعتمادك")
    CORRESPONDENCE_DECIDED = "correspondence_decided", _("اعتماد كتاب صادر أو إعادته إلى مسودة")
    CORRESPONDENCE_REFERRED = "correspondence_referred", _("أُحيل إليك وارد")
    CORRESPONDENCE_DUE = "correspondence_due", _("بقي يوم على مهلة وارد محال إليك")
    CORRESPONDENCE_OVERDUE = "correspondence_overdue", _("تجاوز مهلة وارد محال")


EMAIL_EVENTS = frozenset(
    {
        Event.RESPONSE_STARTED,
        Event.RESPONSE_DEADLINE_REMINDER,
        Event.CRITICAL_FINDING_ALERT,
    }
)


class NotificationPreference(models.Model):
    """تفضيلات التنبيهات لكل مستخدم: أنواع أحداث مُسكَتة (الأمنية لا تُسكَت)."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notification_preference",
    )
    disabled_events = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user} ({len(self.disabled_events)})"


class Notification(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="notifications",
    )
    event_code = models.CharField(max_length=32, choices=Event.choices)
    target_type = models.CharField(max_length=64, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    due_date = models.DateField(null=True, blank=True)
    # مفتاح الحدوث: يميّز التكرارات المشروعة (إرجاع ثم إرجاع جديد) ويمنع التكرار الحقيقي حتى للتنبيهات غير المؤرَّخة، لأن
    # NULL في due_date يُفلت من قيد التفرّد (كل NULL مختلف عن غيره). غير فارغ بالتصميم: "" = الحدوث الوحيد للهدف.
    occurrence_key = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)
    emailed_at = models.DateTimeField(null=True, blank=True)
    is_deleted = models.BooleanField(default=False)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="notifications_deleted",
    )
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["event_code", "recipient", "target_type", "target_id", "occurrence_key"],
                name="uniq_notification_occurrence",
            ),
        ]
        indexes = [
            models.Index(fields=["recipient", "read_at"]),
            models.Index(fields=["recipient", "is_deleted", "created_at"]),
        ]

    def __str__(self):
        return f"{self.event_code} → {self.recipient}"

    @property
    def is_read(self):
        return self.read_at is not None

    @property
    def title(self):
        return self.get_event_code_display()

    def mark_read(self, user):
        if self.recipient_id != user.id:
            raise PermissionDenied()
        if self.read_at is not None:
            return False
        self.read_at = timezone.now()
        self.save(update_fields=["read_at"])
        return True


class StorageCapacityState(models.Model):
    """
    حالة السعة لكل مكوّن تخزين (الوسائط هنا؛ pgdata والنسخ عبر تغذية PR 2).
    """

    class Status(models.TextChoices):
        OK = "ok", _("سليم")
        FAILED = "failed", _("فشل الفحص")

    class AlertLevel(models.TextChoices):
        NONE = "none", _("بلا تنبيه")
        WARNING = "70", _("عتبة 70%")
        CRITICAL = "85", _("عتبة 85%")

    component = models.CharField(max_length=32, unique=True, default="media")
    last_used_bytes = models.BigIntegerField(null=True, blank=True)
    last_total_bytes = models.BigIntegerField(null=True, blank=True)
    last_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_status = models.CharField(max_length=16, choices=Status.choices, default=Status.OK)
    last_alert_level = models.CharField(
        max_length=8, choices=AlertLevel.choices, default=AlertLevel.NONE
    )
    last_error = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = _("حالة السعة")
        verbose_name_plural = _("حالات السعة")

    def __str__(self):
        return f"{self.component}: {self.last_status} ({self.last_alert_level})"
