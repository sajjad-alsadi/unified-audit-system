from django import forms
from django.utils.translation import gettext_lazy as _

from apps.core.widgets import UasDateInput
from apps.findings.models import Finding, FollowupRound, Recommendation, RootCauseCategory
from apps.workpapers.evidence import contains_pan

# م-17 (PRD 11.1، PCI DSS): لا يُخزَّن رقم بطاقة كامل في الحقول النصية الحرة؛ الفحص نفسه المطبَّق على الأدلة.
PAN_TEXT_ERROR = _("لا يُدخل رقم بطاقة كامل في النص؛ يُقنَّع الرقم (أول 6 وآخر 4 أرقام فقط).")


def reject_pan_fields(form, field_names):
    """يضيف خطأ على كل حقل نصي يحوي رقم بطاقة كاملاً صالحاً (Luhn)."""
    for name in field_names:
        value = form.cleaned_data.get(name)
        if isinstance(value, str) and contains_pan(value):
            form.add_error(name, PAN_TEXT_ERROR)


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
            "root_cause_category",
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
            "root_cause_category": _("تصنيف السبب الجذري (إلزامي)"),
            "effect": _("الأثر الوصفي (إلزامي)"),
            "statement": _("نص الملاحظة (إلزامي)"),
            "recommendation_summary": _("التوصية المختصرة (إلزامي)"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["root_cause_category"].queryset = RootCauseCategory.selectable()

    def clean_root_cause_category(self):
        category = self.cleaned_data.get("root_cause_category")
        if (
            category is not None
            and self.instance.pk
            and self.instance.root_cause_category_id
            and self.instance.root_cause_category.code == "unclassified"
            and category.code == "unclassified"
        ):
            raise forms.ValidationError(
                _(
                    "تصنيف «غير مصنف» للسجلات التاريخية فقط — اختر تصنيفاً مرجعياً حقيقياً."
                )
            )
        return category

    def clean(self):
        cleaned = super().clean()
        reject_pan_fields(
            self,
            ("title_ar", "title_en", "cause", "effect", "statement", "recommendation_summary"),
        )
        return cleaned


class FindingReturnForm(forms.Form):
    return_reason = forms.CharField(
        label=_("سبب الإعادة للتعديل (إلزامي — ف4)"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class FindingSendForm(forms.Form):
    deadline_days = forms.IntegerField(
        label=_("مدة مهلة الرد بالأيام (الافتراضية 3 أيام)"),
        min_value=3,
        initial=3,
        required=False,
    )
    deadline_reason = forms.CharField(
        label=_("سبب تخصيص مهلة أطول من الافتراضية (إلزامي عند التخصيص)"),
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
                _("سبب تخصيص مهلة أطول من الافتراضية إلزامي مسجَّل.")
            )
        return cleaned


class DeadlineExtendForm(forms.Form):
    deadline_days = forms.IntegerField(
        label=_("المدة الجديدة لمهلة الرد بالأيام"),
        # م-15: لا تُقصَّر المهلة دون الحد الأدنى للرد (3 أيام عمل).
        min_value=3,
    )
    reason = forms.CharField(
        label=_("سبب تمديد مهلة الرد (إلزامي)"),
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

    def clean(self):
        cleaned = super().clean()
        reject_pan_fields(self, ("title_ar", "title_en", "text_ar", "text_en"))
        return cleaned


class FindingMaterialityForm(forms.Form):
    is_material = forms.BooleanField(
        label=_("وسم الملاحظة جوهرية يدوياً"),
        required=False,
    )
    materiality_override_reason = forms.CharField(
        label=_("سبب وسم الجوهرية اليدوي (إلزامي)"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class ToleranceBreachForm(forms.Form):
    tolerance_breach = forms.BooleanField(
        label=_("وضع علامة «تجاوز حد التحمّل»"),
        required=False,
    )
    reason = forms.CharField(
        label=_("سبب قرار تجاوز حد التحمّل (إلزامي)"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class RegulatoryHoldLiftForm(forms.Form):
    """م-16: رفع الحجز الرقابي يفتح باب الإتلاف، فسببه إلزامي مسجَّل."""

    reason = forms.CharField(
        label=_("سبب رفع الحجز الرقابي (إلزامي)"),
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
        widgets = {"target_date": UasDateInput()}

    def clean(self):
        cleaned = super().clean()
        reject_pan_fields(self, ("progress_notes",))
        return cleaned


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


class FindingCloseForm(forms.Form):
    """إغلاق الملاحظة قيد المعالجة بعد التحقق من المعالجة: ملاحظة الإغلاق ومرجع دليل التحقق إلزاميان."""

    closing_note = forms.CharField(
        label=_("ملاحظة الإغلاق ونتيجة التحقق من المعالجة (إلزامية)"),
        max_length=1000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    evidence_reference = forms.CharField(
        label=_("مرجع دليل التحقق من المعالجة (إلزامي)"),
        max_length=300,
    )

    def clean(self):
        cleaned = super().clean()
        reject_pan_fields(self, ("closing_note", "evidence_reference"))
        return cleaned
