from django import forms
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User
from apps.core.widgets import UasDateInput
from apps.tasks.models import Task


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = ["title_ar", "title_en", "description", "assignee", "due_date", "planned_hours"]
        labels = {
            "title_ar": _("عنوان المهمة الفرعية"),
            "title_en": _("العنوان بالإنكليزية (اختياري)"),
            "description": _("تفاصيل التنفيذ"),
            "assignee": _("المسؤول (من فريق مهمة التدقيق)"),
            "due_date": _("تاريخ الاستحقاق (إلزامي)"),
            "planned_hours": _("الساعات المخططة (اختياري)"),
        }
        widgets = {"due_date": UasDateInput()}

    def __init__(self, *args, engagement=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.engagement = engagement
        self.fields["assignee"].queryset = User.objects.filter(
            engagement_memberships__engagement=engagement,
            is_active=True,
        ).select_related("role") if engagement is not None else User.objects.none()


class TaskEditForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = ["title_ar", "title_en", "description", "due_date", "planned_hours"]
        labels = {
            "title_ar": _("عنوان المهمة الفرعية"),
            "title_en": _("العنوان بالإنكليزية (اختياري)"),
            "description": _("تفاصيل التنفيذ"),
            "due_date": _("تاريخ الاستحقاق (إلزامي)"),
            "planned_hours": _("الساعات المخططة (اختياري)"),
        }
        widgets = {"due_date": UasDateInput()}


class TaskDoneForm(forms.Form):
    actual_hours = forms.IntegerField(
        label=_("الساعات الفعلية (إلزامية عند الإنجاز)"),
        min_value=1,
    )


class TaskBlockedForm(forms.Form):
    blocked_reason = forms.CharField(
        label=_("سبب الحجب (إلزامي)"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class TaskCancelForm(forms.Form):
    cancelled_reason = forms.CharField(
        label=_("سبب الإلغاء (إلزامي)"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class TaskReopenForm(forms.Form):
    reopen_reason = forms.CharField(
        label=_("سبب إعادة الفتح (إلزامي)"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
