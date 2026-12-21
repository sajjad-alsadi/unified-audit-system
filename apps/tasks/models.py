import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class Status(models.TextChoices):
    ASSIGNED = "assigned", _("مُسندة")
    IN_PROGRESS = "in_progress", _("قيد التنفيذ")
    BLOCKED = "blocked", _("محجوبة")
    DONE = "done", _("منجزة")
    CANCELLED = "cancelled", _("ملغاة")


STATUS_TRANSITIONS = {
    Status.ASSIGNED: {Status.IN_PROGRESS, Status.BLOCKED, Status.CANCELLED},
    Status.IN_PROGRESS: {Status.DONE, Status.BLOCKED, Status.CANCELLED},
    Status.BLOCKED: {Status.IN_PROGRESS, Status.CANCELLED},
    Status.DONE: {Status.IN_PROGRESS},
    Status.CANCELLED: set(),
}


class Task(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    engagement = models.ForeignKey(
        "engagements.Engagement",
        on_delete=models.PROTECT,
        related_name="tasks",
    )
    title_ar = models.CharField(max_length=300)
    title_en = models.CharField(max_length=300, blank=True)
    description = models.TextField(blank=True)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="assigned_tasks",
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
    )
    assigned_at = models.DateTimeField(default=timezone.now)
    due_date = models.DateField()
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.ASSIGNED)
    blocked_reason = models.CharField(max_length=300, blank=True)
    cancelled_reason = models.CharField(max_length=300, blank=True)
    reopen_reason = models.CharField(max_length=300, blank=True)
    planned_hours = models.PositiveIntegerField(null=True, blank=True)
    actual_hours = models.PositiveIntegerField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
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
        ordering = ["engagement", "due_date", "assigned_at"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(status=Status.BLOCKED) | ~models.Q(blocked_reason=""),
                name="chk_task_blocked_requires_reason",
            ),
            models.CheckConstraint(
                condition=~models.Q(status=Status.CANCELLED) | ~models.Q(cancelled_reason=""),
                name="chk_task_cancelled_requires_reason",
            ),
            models.CheckConstraint(
                condition=~models.Q(status=Status.DONE) | models.Q(actual_hours__isnull=False),
                name="chk_task_done_requires_actual_hours",
            ),
        ]

    def __str__(self):
        return f"{self.engagement.engagement_number} — {self.title_ar}"

    @property
    def is_overdue(self):
        return self.status not in {Status.DONE, Status.CANCELLED} and self.due_date < timezone.localdate()

    def clean(self):
        errors = {}
        if not self.title_ar.strip():
            errors["title_ar"] = _("العنوان العربي إلزامي.")
        if self.due_date is None:
            errors["due_date"] = _("تاريخ الاستحقاق إلزامي.")
        if self.status == Status.BLOCKED and not self.blocked_reason.strip():
            errors["blocked_reason"] = _("سبب الحجب إلزامي.")
        if self.status == Status.CANCELLED and not self.cancelled_reason.strip():
            errors["cancelled_reason"] = _("سبب الإلغاء إلزامي.")
        if self.status == Status.DONE and self.actual_hours is None:
            errors["actual_hours"] = _("الساعات الفعلية إلزامية عند الإنجاز.")
        if self.assignee_id and self.engagement_id and not self.engagement.members.filter(user_id=self.assignee_id).exists():
            errors["assignee"] = _("المُسنَد إليه عضو من فريق مهمة التدقيق حصراً.")
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self._state.adding:
            if self.status != Status.ASSIGNED:
                raise ValidationError(_("تُنشأ المهمة الفرعية مُسندةً فقط؛ الانتقالات عبر مسار دورة الحياة."))
        else:
            old = Task.objects.get(pk=self.pk)
            if old.status != self.status and self.status not in STATUS_TRANSITIONS.get(old.status, set()):
                raise ValidationError(_("انتقال حالة غير مصرَّح به في دورة حياة المهمة الفرعية."))
            if old.status == Status.DONE and self.status == Status.IN_PROGRESS:
                if not self.reopen_reason.strip():
                    raise ValidationError({"reopen_reason": _("سبب إعادة الفتح إلزامي.")})
                # ن-27: تاريخ الإنجاز السابق لا يبقى على مهمة أُعيد فتحها.
                self.completed_at = None
            if old.status != Status.DONE and self.status == Status.DONE:
                # ن-27: سبب إعادة الفتح السابقة (محفوظ في سجل التدقيق) لا يُجيز إعادة فتح لاحقة بلا سبب جديد.
                self.reopen_reason = ""
        self.clean()
        if self.status == Status.IN_PROGRESS and self.started_at is None:
            self.started_at = timezone.now()
        if self.status == Status.DONE and self.completed_at is None:
            self.completed_at = timezone.now()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(_("لا حذف نهائي للمهام الفرعية؛ الإلغاء حالة."))
