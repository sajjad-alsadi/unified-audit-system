"""أدوات نماذج مشتركة."""
from django import forms
from django.utils.translation import gettext_lazy as _

from apps.core.parsing import normalize_digits

# سمات حقل التاريخ المحلي: نص لاتيني `yyyy/mm/dd` من اليسار لليمين؛ القناع والتقويم تحسين تدريجي في app.js (`data-date`)
DATE_ATTRS = {"dir": "ltr", "inputmode": "numeric", "placeholder": "yyyy/mm/dd", "maxlength": "10", "autocomplete": "off", "data-date": True, "data-date-label": _("اختيار التاريخ من التقويم")}


class UasDateInput(forms.DateInput):
    """حقل تاريخ يعرض ويقبل `yyyy/mm/dd` بدل `type=date` الأصلي (الذي يعرض `mm/dd/yyyy` ويخالف PRD F5).

    الضابط خادمي: DATE_INPUT_FORMATS المغلقة في config/formats؛ هنا فقط تُحوَّل الأرقام الهندية إلى لاتينية قبل التحقق.
    """

    input_type = "text"

    def __init__(self, attrs=None, format=None):
        super().__init__(attrs={**DATE_ATTRS, **(attrs or {})}, format=format)

    def value_from_datadict(self, data, files, name):
        value = super().value_from_datadict(data, files, name)
        return normalize_digits(value) if isinstance(value, str) else value
