from django import forms
from django.utils.translation import gettext_lazy as _

from apps.findings.models import Finding
from apps.findings.models import Recommendation


class FindingForm(forms.ModelForm):
    class Meta:
        model = Finding
        fields = [
            "workpaper",
            "title_ar",
            "title_en",
            "finding_type",
            "likelihood",
            "impact",
            "source",
            "risk_category",
            "cause",
            "effect",
            "statement",
            "recommendation_summary",
        ]
        labels = {
            "workpaper": _("ورقة العمل المرتبطة (اختياري — قرار ف3)"),
            "title_ar": _("العنوان العربي (إلزامي)"),
            "title_en": _("العنوان بالإنجليزية (اختياري)"),
            "finding_type": _("نوع الملاحظة"),
            "likelihood": _("الاحتمالية"),
            "impact": _("الأثر"),
            "source": _("المصدر (إلزامي)"),
            "risk_category": _("فئة الخطورة"),
            "cause": _("السبب الجذري (إلزامي)"),
            "effect": _("الأثر الوصفي (إلزامي)"),
            "statement": _("نص الملاحظة (إلزامي)"),
            "recommendation_summary": _("التوصية المختصرة (إلزامي)"),
        }


class FindingReturnForm(forms.Form):
    return_reason = forms.CharField(
        label=_("سبب الإعادة للتعديل (إلزامي — ف4)"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class RecommendationForm(forms.ModelForm):
    class Meta:
        model = Recommendation
        fields = ["title_ar", "title_en", "text_ar", "text_en"]
        labels = {
            "title_ar": _("عنوان التوصية بالعربية (إلزامي)"),
            "title_en": _("عنوان التوصية بالإنجليزية (اختياري)"),
            "text_ar": _("نص التوصية بالعربية (إلزامي)"),
            "text_en": _("نص التوصية بالإنجليزية (اختياري)"),
        }


class FindingMaterialityForm(forms.Form):
    is_material = forms.BooleanField(
        label=_("وسم الملاحظة جوهرية يدوياً"),
        required=False,
    )
    materiality_override_reason = forms.CharField(
        label=_("سبب وسم الجوهرية اليدوي (إلزامي — D20)"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class ToleranceBreachForm(forms.Form):
    tolerance_breach = forms.BooleanField(
        label=_("وضع علامة «تجاوز حد التحمّل»"),
        required=False,
    )
    reason = forms.CharField(
        label=_("سبب قرار تجاوز حد التحمّل (إلزامي — §4.6)"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
