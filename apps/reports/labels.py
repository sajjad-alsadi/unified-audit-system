"""تسميات المؤشرات المشتركة بين لوحة المؤشرات وحزمة التقرير الإداري (M7-03)."""

# gettext_lazy (ن-17): القواميس تُبنى عند استيراد الوحدة، فتُترجم التسمية عند العرض بلغة الطلب لا بلغة أول استيراد.
from django.utils.translation import gettext_lazy as _

REGULATORY_LABELS = {
    "regulatory_unprocessed": _("ملاحظات الجهة الرقابية غير المعالجة"),
    "material_open": _("الملاحظات الجوهرية المفتوحة"),
    "aml_material_open": _("قصور AML/CFT الجوهري"),
    "aml_minor_open": _("ضعف التوثيق غير الجوهري (AML/CFT)"),
}

REGULATORY_HINTS = {
    "regulatory_unprocessed": _("الحد: صفر"),
    "material_open": _("الحد: 3 حالات، وعمر أي منها ≤ 30 يوماً"),
    "aml_material_open": _("غير مقبول"),
    "aml_minor_open": _("الحد: 3 حالات خلال 30 يوماً"),
}

PERFORMANCE_LABELS = {
    "closure_rate": _("نسبة إغلاق الملاحظات"),
    "avg_closure_days": _("متوسط مدة الإغلاق"),
    "repeat_rate": _("تكرار الملاحظات"),
    "plan_compliance": _("الالتزام بالخطة"),
    "high_severity_trend": _("ملاحظات عالية الخطورة — الاتجاه الربعي"),
}
