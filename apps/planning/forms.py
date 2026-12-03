from django import forms
from django.utils.translation import gettext_lazy as _

from apps.planning.models import AnnualPlan
from apps.planning.models import ChangeType
from apps.planning.models import MandatoryReference
from apps.planning.models import PlanItem
from apps.universe.models import AuditableEntity


class AnnualPlanForm(forms.ModelForm):
    class Meta:
        model = AnnualPlan
        fields = ["year", "title_ar", "title_en"]
        labels = {
            "year": _("سنة الخطة الميلادية"),
            "title_ar": _("عنوان الخطة بالعربية"),
            "title_en": _("عنوان الخطة بالإنكليزية (اختياري)"),
        }


class DecisionRecordForm(forms.Form):
    external_decision_date = forms.DateField(
        label=_("تاريخ قرار الإدارة العليا"),
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    external_decision_ref = forms.CharField(
        label=_("مرجع القرار/المحضر"),
        max_length=200,
    )


class PlanItemForm(forms.ModelForm):
    class Meta:
        model = PlanItem
        fields = [
            "sequence",
            "activity_name",
            "quarter",
            "linked_entity",
            "concerned_departments",
            "core_processes",
            "deliverables",
            "audit_type",
            "audit_method",
            "mandatory_reference",
            "planned_hours",
            "objective",
        ]
        labels = {
            "sequence": _("التسلسل"),
            "activity_name": _("اسم النشاط التدقيقي"),
            "quarter": _("الربع"),
            "linked_entity": _("الجهة الرئيسة الخاضعة للتدقيق"),
            "concerned_departments": _("الأقسام المعنية"),
            "core_processes": _("العمليات الأساسية"),
            "deliverables": _("المخرجات المنتظرة"),
            "audit_type": _("نوع التدقيق"),
            "audit_method": _("أسلوب التدقيق"),
            "mandatory_reference": _("المرجعية الإلزامية (الملحق رقم 2)"),
            "planned_hours": _("الساعات المخططة (اختياري)"),
            "objective": _("الهدف العام"),
        }
        widgets = {
            "concerned_departments": forms.Textarea(attrs={"rows": 2}),
            "core_processes": forms.Textarea(attrs={"rows": 3}),
            "deliverables": forms.Textarea(attrs={"rows": 3}),
            "objective": forms.Textarea(attrs={"rows": 3}),
            "planned_hours": forms.NumberInput(attrs={"min": 1}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["linked_entity"].queryset = AuditableEntity.objects.filter(
            is_deleted=False, is_active=True
        )
        self.fields["mandatory_reference"].queryset = MandatoryReference.objects.filter(is_active=True)


class PlanItemChangeForm(forms.Form):
    change_reason = forms.CharField(
        label=_("سبب تعديل الملحق التشغيلي (إلزامي)"),
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    discussion_ref = forms.CharField(
        label=_("مرجع مناقشة الإدارة العليا (عند إعادة الترتيب)"),
        max_length=200,
        required=False,
    )

    def __init__(self, *args, prospective_type=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.prospective_type = prospective_type

    def clean(self):
        cleaned = super().clean()
        if (
            self.prospective_type == ChangeType.PRIORITY_REORDER
            and not (cleaned.get("discussion_ref") or "").strip()
        ):
            self.add_error(
                "discussion_ref",
                _("مرجع مناقشة الإدارة العليا إلزامي عند إعادة ترتيب أولويات الخطة المعتمدة."),
            )
        return cleaned
