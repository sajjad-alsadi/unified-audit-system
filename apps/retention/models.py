from django.db import models
from django.utils.translation import gettext_lazy as _


class RetentionCategory(models.Model):
    """فئة احتفاظ وفق PRD §8.5 (قرارات D-04/D-05) — قراءة فقط في M6-03a."""

    class StartEvent(models.TextChoices):
        ENGAGEMENT_CLOSED = "engagement_closed", _("إقفال المهمة")
        REPORT_ISSUED = "report_issued", _("صدور التقرير")
        PERMANENT = "permanent", _("دائم — بلا نقطة بداية")

    code = models.CharField(max_length=64, unique=True)
    name_ar = models.CharField(max_length=128)
    name_en = models.CharField(max_length=128)
    retention_years = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=_("عدد سنوات الاحتفاظ؛ اتركه فارغًا للاحتفاظ الدائم."),
    )
    start_event = models.CharField(max_length=32, choices=StartEvent.choices)
    destruction_allowed = models.BooleanField(default=True)

    class Meta:
        verbose_name = _("فئة احتفاظ")
        verbose_name_plural = _("فئات الاحتفاظ")
        ordering = ["id"]

    def __str__(self):
        return self.name_ar

    def display_name(self, language):
        return self.name_en if language == "en" else self.name_ar
