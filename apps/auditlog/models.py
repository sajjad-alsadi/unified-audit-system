from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class AuditEvent(models.Model):
    RESULT_SUCCESS = "success"
    RESULT_FAILED = "failed"
    RESULT_CHOICES = [(RESULT_SUCCESS, _("نجاح")), (RESULT_FAILED, _("فشل"))]

    id = models.UUIDField(primary_key=True, editable=False)
    event_code = models.CharField(max_length=64, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="audit_events",
    )
    username_snapshot = models.CharField(max_length=150, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    object_type = models.CharField(max_length=64, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    result = models.CharField(max_length=16, choices=RESULT_CHOICES, default=RESULT_SUCCESS)
    detail = models.JSONField(default=dict, blank=True)
    prev_hash = models.CharField(max_length=64, null=True, blank=True, editable=False)
    entry_hash = models.CharField(max_length=64, null=True, blank=True, editable=False)
    hash_version = models.PositiveSmallIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True, editable=False)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["event_code", "-created_at"]),
            models.Index(fields=["username_snapshot", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.event_code} {self.username_snapshot} {self.created_at:%Y-%m-%d %H:%M}"
