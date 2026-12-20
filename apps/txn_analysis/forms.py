"""نموذج تصنيف الاستثناء قبل تحويله إلى ملاحظة مسودة (ع-08).

لا يُخترَع تقييم: نوع الملاحظة والاحتمالية والأثر وفئة الخطورة وتصنيف السبب الجذري يختارها المستخدم صراحة
بلا قيمة مسبقة، والخطورة تُشتق منها في نموذج الملاحظة وفق مصفوفة الاحتمالية × الأثر.
"""

from django import forms
from django.db.models.fields import BLANK_CHOICE_DASH
from django.utils.translation import gettext_lazy as _

from apps.findings.models import FindingType, Impact, Likelihood, RiskCategory, RootCauseCategory


def _explicit_choice(label, choices):
    return forms.ChoiceField(label=label, choices=BLANK_CHOICE_DASH + list(choices), required=True)


class ExemptionConversionForm(forms.Form):
    finding_type = _explicit_choice(_("نوع الملاحظة"), FindingType.choices)
    likelihood = _explicit_choice(_("الاحتمالية"), Likelihood.choices)
    impact = _explicit_choice(_("الأثر"), Impact.choices)
    risk_category = _explicit_choice(_("فئة الخطورة"), RiskCategory.choices)
    root_cause_category = forms.ModelChoiceField(
        label=_("تصنيف السبب الجذري (إلزامي)"),
        queryset=RootCauseCategory.objects.none(),
        required=True,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["root_cause_category"].queryset = RootCauseCategory.selectable()
