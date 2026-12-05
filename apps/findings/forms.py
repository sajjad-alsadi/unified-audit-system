from django import forms
from django.utils.translation import gettext_lazy as _

from apps.findings.models import Finding
from apps.findings.models import FollowupRound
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


class FindingSendForm(forms.Form):
    deadline_days = forms.IntegerField(
        label=_("مدة مهلة الرد بالأيام (الافتراضية 3 أيام — §2.3)"),
        min_value=3,
        initial=3,
        required=False,
    )
    deadline_reason = forms.CharField(
        label=_("سبب تخصيص مهلة أطول من الافتراضية (إلزامي عند التخصيص — §2.3)"),
        max_length=300,
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def clean(self):
        cleaned = super().clean()
        days = cleaned.get("deadline_days") or 3
        reason = (cleaned.get("deadline_reason") or "").strip()
        if days > 3 and not reason:
            raise forms.ValidationError(
                _("سبب تخصيص مهلة أطول من الافتراضية إلزامي مسجَّل (§2.3).")
            )
        return cleaned


class DeadlineExtendForm(forms.Form):
    deadline_days = forms.IntegerField(
        label=_("المدة الجديدة لمهلة الرد بالأيام"),
        min_value=1,
    )
    reason = forms.CharField(
        label=_("سبب تمديد مهلة الرد (إلزامي — §2.8)"),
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


class FollowupRoundForm(forms.ModelForm):
    class Meta:
        model = FollowupRound
        fields = ["status", "progress_notes", "target_date"]
        labels = {
            "status": _("حالة جولة المتابعة"),
            "progress_notes": _("ملاحظات التقدم"),
            "target_date": _("التاريخ المستهدف للإغلاق (اختياري)"),
        }


class FindingRepeatForm(forms.Form):
    previous_finding = forms.ModelChoiceField(
        label=_("الملاحظة السابقة التي يتكرر عنها"),
        queryset=Finding.objects.none(),
        required=True,
    )

    def __init__(self, *args, previous_finding_queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        if previous_finding_queryset is not None:
            self.fields["previous_finding"].queryset = previous_finding_queryset
