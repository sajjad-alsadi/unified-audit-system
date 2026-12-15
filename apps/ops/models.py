from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class OpsStatus(models.Model):
    class Status(models.TextChoices):
        OK = "ok", _("سليم")
        FAILED = "failed", _("فشل")
        UNKNOWN = "unknown", _("غير معروف")

    class Component(models.TextChoices):
        BACKUP = "backup", _("النسخ الاحتياطي")
        RESTORE_TEST = "restore_test", _("اختبار الاستعادة")
        AUDIT_CHAIN = "audit_chain", _("سلامة سلسلة التدقيق")
        NTP = "ntp", _("مزامنة الوقت")
        NOTIFICATIONS_SCAN = "notifications_scan", _("المسح الدوري للتنبيهات")
        CLAMAV = "clamav", _("فحص البرمجيات الخبيثة")

    component = models.CharField(
        _("المكوِّن"), max_length=32, choices=Component.choices, unique=True
    )
    status = models.CharField(
        _("الحالة"), max_length=16, choices=Status.choices, default=Status.UNKNOWN
    )
    source = models.CharField(_("المصدر"), max_length=64)
    detail = models.CharField(_("وصف قصير"), max_length=255, blank=True)
    checked_at = models.DateTimeField(_("وقت المراقبة"), default=timezone.now)

    class Meta:
        verbose_name = _("حالة تشغيلية")
        verbose_name_plural = _("الحالات التشغيلية")

    def __str__(self):
        return f"{self.component}: {self.status} ({self.checked_at:%Y-%m-%d %H:%M})"


Component = OpsStatus.Component
Status = OpsStatus.Status
