from django import forms
from django.utils.translation import gettext_lazy as _

from apps.findings.models import Finding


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
