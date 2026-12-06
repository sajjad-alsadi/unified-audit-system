from django.conf import settings
from django.db import models
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy


WORKING_WEEKDAYS = (
    (0, _lazy("الأحد")),
    (1, _lazy("الإثنين")),
    (2, _lazy("الثلاثاء")),
    (3, _lazy("الأربعاء")),
    (4, _lazy("الخميس")),
)


class SystemSettings(models.Model):
    company_name = models.CharField(_lazy("اسم الشركة"), max_length=200)
    division_name = models.CharField(_lazy("اسم القسم"), max_length=200)
    report_footer_text = models.CharField(_lazy("نص تذييل التقارير"), max_length=200, default=_lazy("محدود التداول"))
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="system_settings_updates",
    )
    updated_at = models.DateTimeField(auto_now=True, editable=False)

    class Meta:
        verbose_name = _lazy("إعدادات النظام")
        verbose_name_plural = _lazy("إعدادات النظام")

    @classmethod
    def load(cls):
        obj = cls.objects.first()
        if obj is None:
            obj = cls.objects.create(
                company_name=_("شركة الساقي لخدمات الدفع الإلكتروني"),
                division_name=_("قسم الرقابة والتدقيق الداخلي"),
            )
        return obj

    def __str__(self):
        return self.company_name


class OfficialHoliday(models.Model):
    date = models.DateField(_lazy("التاريخ"), unique=True)
    name_ar = models.CharField(_lazy("اسم العطلة"), max_length=200)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="official_holidays_created",
    )
    created_at = models.DateTimeField(auto_now_add=True, editable=False)

    class Meta:
        ordering = ["date"]
        verbose_name = _lazy("عطلة رسمية")
        verbose_name_plural = _lazy("العطل الرسمية")

    def __str__(self):
        return f"{self.name_ar} {self.date:%Y-%m-%d}"
