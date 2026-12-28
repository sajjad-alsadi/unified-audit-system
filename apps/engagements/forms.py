from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User
from apps.correspondence.services import NEUTRAL_REFERENCE, commission_choices, entry_label, unknown_commission_message
from apps.engagements.models import (
    TEAM_ROLES,
    Engagement,
    EngagementMember,
    WorkProgramProcedure,
)
from apps.planning.models import PlanItem
from apps.universe.models import AuditableEntity


def effective_plan_items():
    return PlanItem.objects.filter(annual_plan__status="effective", is_deleted=False).select_related("annual_plan")


class EngagementScheduledForm(forms.ModelForm):
    class Meta:
        model = Engagement
        fields = ["plan_item", "division", "title_ar", "title_en", "objective", "scope"]
        labels = {
            "plan_item": _("بند الخطة (خطة فعّالة فقط)"),
            "division": _("الشعبة المنفِّذة"),
            "title_ar": _("عنوان المهمة بالعربية"),
            "title_en": _("عنوان المهمة بالإنكليزية (اختياري)"),
            "objective": _("الهدف العام"),
            "scope": _("النطاق"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["plan_item"].queryset = effective_plan_items()

    def clean_plan_item(self):
        item = self.cleaned_data["plan_item"]
        if item.annual_plan.status != "effective":
            raise forms.ValidationError(_("لا تُنشأ مهمة من بند خطة قبل تسجيل قرار الإدارة العليا وفعالية الخطة."))
        return item


class CommissionField(forms.ModelChoiceField):
    """الوارد المكلِّف من نطاق المستخدم، برقمه وموضوعه. ورفض واحد لما هو محجوب أو مربوط أو غير موجود."""

    def label_from_instance(self, entry):
        return entry_label(entry)

    def to_python(self, value):
        try:
            return super().to_python(value)
        except forms.ValidationError:  # ومنه ما ليس معرّفاً أصلاً
            raise forms.ValidationError(unknown_commission_message())


class EngagementUnscheduledForm(forms.ModelForm):
    commission = CommissionField(
        label=_("الوارد المكلِّف (اختياري)"),
        queryset=None,
        required=False,
        empty_label=_("بلا وارد في السجل"),
        help_text=_("يُربط الوارد بالمهمة، ويُؤخذ منه مرجع التكليف إن تركته فارغاً."),
    )

    class Meta:
        model = Engagement
        fields = [
            "engagement_year",
            "quarter",
            "commission",
            "commission_ref",
            "division",
            "linked_entity",
            "title_ar",
            "title_en",
            "engagement_type",
            "audit_method",
            "planned_hours",
            "objective",
            "scope",
        ]
        labels = {
            "engagement_year": _("سنة المهمة"),
            "quarter": _("الربع المستهدف"),
            "commission_ref": _("مرجع التكليف"),
            "division": _("الشعبة المنفِّذة"),
            "linked_entity": _("الجهة الخاضعة للتدقيق"),
            "title_ar": _("عنوان المهمة بالعربية"),
            "title_en": _("عنوان المهمة بالإنكليزية (اختياري)"),
            "engagement_type": _("نوع التدقيق"),
            "audit_method": _("أسلوب التدقيق"),
            "planned_hours": _("الساعات المخططة (اختياري)"),
            "objective": _("الهدف العام"),
            "scope": _("النطاق"),
        }
        help_texts = {
            "commission_ref": _("إلزامي إن لم تختر وارداً. ويراه كل من يرى المهمة ويُطبع في كتبها، فلا تكتب فيه رقم كتاب «سري للغاية»."),
        }
        widgets = {
            "planned_hours": forms.NumberInput(attrs={"min": 1}),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["commission"].queryset = commission_choices(user).order_by("-dated_on", "-number")
        # ن-34: لا تُربط مهمة جديدة بكيان معطَّل أو محذوف من عالم التدقيق.
        self.fields["linked_entity"].queryset = AuditableEntity.objects.filter(is_active=True, is_deleted=False)

    def clean_engagement_year(self):
        # ن-34: المهمة غير المجدولة تكليف للسنة الجارية أو المجاورة لها، لا سنة اعتباطية.
        year = self.cleaned_data.get("engagement_year")
        current = timezone.localdate().year
        if year is not None and not (current - 1 <= year <= current + 1):
            raise forms.ValidationError(_("سنة المهمة غير المجدولة السنة الجارية أو السابقة أو التالية لها."))
        return year

    def clean(self):
        cleaned = super().clean()
        self.instance.is_unscheduled = True
        # المهمة تُحفظ قبل قفل الوارد واشتقاق مرجعها منه، والمرجع إلزامي في النموذج والقاعدة
        self.derives_reference = not cleaned.get("commission_ref") and bool(cleaned.get("commission") or "commission" in self.errors)
        if self.derives_reference:
            cleaned["commission_ref"] = NEUTRAL_REFERENCE
        return cleaned


class EngagementEditForm(forms.ModelForm):
    class Meta:
        model = Engagement
        fields = ["division", "title_ar", "title_en", "objective", "scope"]
        labels = {
            "division": _("الشعبة المنفِّذة"),
            "title_ar": _("عنوان المهمة بالعربية"),
            "title_en": _("عنوان المهمة بالإنكليزية (اختياري)"),
            "objective": _("الهدف العام"),
            "scope": _("النطاق"),
        }

    def __init__(self, *args, can_change_division=True, **kwargs):
        super().__init__(*args, **kwargs)
        if not can_change_division:
            # تغيير الشعبة ينقل نطاق المهمة؛ من صلاحية مدير القسم وحده (ع-06، PRD 9.1). الحقل المعطَّل يتجاهل المُرسَل.
            self.fields["division"].disabled = True
            self.fields["division"].help_text = _("تغيير الشعبة المنفِّذة من صلاحية مدير القسم وحده.")


class MemberAssignForm(forms.ModelForm):
    class Meta:
        model = EngagementMember
        fields = ["user", "role_in_team"]
        labels = {
            "user": _("العضو"),
            "role_in_team": _("الدور في الفريق"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = User.objects.filter(role__code__in=TEAM_ROLES, is_active=True).select_related("role")


class DeclarationSignForm(forms.Form):
    confirm = forms.BooleanField(
        label=_("أقر بأنه لا يوجد تضارب مصالح بيني وبين هذه المهمة"),
        required=True,
    )


class CancelEngagementForm(forms.Form):
    cancelled_reason = forms.CharField(
        label=_("سبب الإلغاء (إلزامي)"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class ReopenEngagementForm(forms.Form):
    reason = forms.CharField(
        label=_("سبب إعادة الفتح"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class WorkProgramProcedureForm(forms.ModelForm):
    class Meta:
        model = WorkProgramProcedure
        fields = ["sequence", "description"]
        labels = {
            "sequence": _("التسلسل"),
            "description": _("وصف الإجراء"),
        }
