from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.reports.models import ReportType


class CatalogPeriodicity(models.TextChoices):
    MONTHLY = "monthly", _("شهري")
    QUARTERLY = "quarterly", _("فصلي")
    SEMIANNUAL = "semiannual", _("نصف سنوي")
    PER_ENGAGEMENT = "per_engagement", _("بعد كل مهمة")
    ON_EVENT = "on_event", _("بعد الحدث")
    ON_DEMAND = "on_demand", _("عند الحاجة")
    ANNUAL = "annual", _("سنوي")


class CatalogFormat(models.TextChoices):
    PDF_EXCEL = "pdf_excel", _("PDF + Excel")
    PDF = "pdf", _("PDF")
    SCREEN_EXCEL = "screen_excel", _("عرض + Excel")


CATALOG = {
    ReportType.DEPARTMENT_MONTHLY: {
        "periodicity": CatalogPeriodicity.MONTHLY,
        "recipient": _("المدير المفوَّض"),
        "source": _("بيانات الشهر"),
        "format": CatalogFormat.PDF_EXCEL,
    },
    ReportType.QUARTERLY: {
        "periodicity": CatalogPeriodicity.QUARTERLY,
        "recipient": _("المدير المفوَّض"),
        "source": _("ملاحظات ومخاطر وتوصيات + مؤشرات"),
        "format": CatalogFormat.PDF_EXCEL,
    },
    ReportType.COMPLIANCE_SEMIANNUAL: {
        "periodicity": CatalogPeriodicity.SEMIANNUAL,
        "recipient": _("مراقب الامتثال"),
        "source": _("ملاحظات ومخاطر وتوصيات"),
        "format": CatalogFormat.PDF_EXCEL,
    },
    ReportType.ENGAGEMENT_RESULTS: {
        "periodicity": CatalogPeriodicity.PER_ENGAGEMENT,
        "recipient": _("المدير المفوَّض + الامتثال + إدارة المخاطر"),
        "source": _("engagements/findings"),
        "format": CatalogFormat.PDF,
    },
    ReportType.EXTERNAL_EVENT: {
        "periodicity": CatalogPeriodicity.ON_EVENT,
        "recipient": _("المدير المفوَّض"),
        "source": _("إدخال يدوي"),
        "format": CatalogFormat.PDF_EXCEL,
    },
    ReportType.OPS_PROGRESS: {
        "periodicity": CatalogPeriodicity.ON_DEMAND,
        "recipient": _("داخل القسم"),
        "source": _("engagements/findings/followup"),
        "format": CatalogFormat.SCREEN_EXCEL,
    },
    ReportType.OPS_FOLLOWUP: {
        "periodicity": CatalogPeriodicity.ON_DEMAND,
        "recipient": _("داخل القسم"),
        "source": _("engagements/findings/followup"),
        "format": CatalogFormat.SCREEN_EXCEL,
    },
    ReportType.OPS_CRITICAL: {
        "periodicity": CatalogPeriodicity.ON_DEMAND,
        "recipient": _("داخل القسم"),
        "source": _("engagements/findings/followup"),
        "format": CatalogFormat.SCREEN_EXCEL,
    },
    ReportType.ROLE_EXCHANGE: {
        "periodicity": CatalogPeriodicity.ANNUAL,
        "recipient": _("داخل القسم"),
        "source": _("engagements (تاريخ التدقيق)"),
        "format": CatalogFormat.SCREEN_EXCEL,
    },
    ReportType.ANNUAL_INTERNAL_AUDIT: {
        "periodicity": CatalogPeriodicity.ANNUAL,
        "recipient": _("المدير المفوض"),
        "source": _("مؤشرات المتابعة + الرأي المهني المستقل + خطة السنة التالية"),
        "format": CatalogFormat.PDF,
    },
    ReportType.MANAGEMENT_PACK: {
        "periodicity": CatalogPeriodicity.ON_DEMAND,
        "recipient": _("رئيس التدقيق الداخلي"),
        "source": _("الملخص التنفيذي + مؤشرات المتابعة + الجوهرية + المتأخرات + الخطة السنوية + رسوم المؤشرات"),
        "format": CatalogFormat.PDF,
    },
}
