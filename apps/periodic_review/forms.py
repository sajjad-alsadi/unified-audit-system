from django import forms
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User
from apps.core.widgets import UasDateInput
from apps.findings.models import Finding
from apps.periodic_review.models import Advance, AdvanceNote, PeriodicReview, Result
from apps.universe.models import AuditableEntity


class PeriodicReviewForm(forms.ModelForm):
    class Meta:
        model = PeriodicReview
        fields = [
            "transaction_type",
            "title",
            "reference",
            "entity",
            "auditor",
            "transaction_date",
            "review_date",
            "result",
            "notes",
            "finding",
        ]
        labels = {
            "transaction_type": _("نوع المعاملة"),
            "entity": _("الشعبة"),
            "auditor": _("المدقق"),
            "transaction_date": _("تاريخ العملية"),
            "review_date": _("تاريخ التدقيق"),
            "result": _("النتيجة"),
            "notes": _("الملاحظات"),
            "finding": _("الملاحظة المرتبطة (عند المخالفة)"),
        }
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 3}),
            "transaction_date": UasDateInput(),
            "review_date": UasDateInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["entity"].queryset = AuditableEntity.objects.filter(is_deleted=False)
        self.fields["auditor"].queryset = User.objects.filter(is_active=True)
        self.fields["finding"].queryset = Finding.objects.filter(is_deleted=False)
        self.fields["finding"].required = False


class AdvanceForm(forms.ModelForm):
    class Meta:
        model = Advance
        fields = ("entity", "year", "number", "paid_on", "beneficiary", "purpose", "amount", "currency")
        widgets = {"paid_on": UasDateInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["entity"].queryset = AuditableEntity.objects.filter(is_deleted=False)

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if amount <= 0:
            raise forms.ValidationError(_("يجب أن يكون المبلغ موجبًا."))
        return amount


class ReviewForm(forms.Form):
    reviewed_on = forms.DateField(label=_("تاريخ التدقيق"), widget=UasDateInput())
    result = forms.ChoiceField(label=_("النتيجة"), choices=Result.choices)


class NoteForm(forms.ModelForm):
    class Meta:
        model = AdvanceNote
        fields = ("kind", "text")


class MessageForm(forms.Form):
    text = forms.CharField(label=_("نص الرسالة"), max_length=4000, widget=forms.Textarea)


class SettlementForm(forms.Form):
    settlement_number = forms.CharField(label=_("قيد الإطفاء"), max_length=64)
    settled_on = forms.DateField(label=_("تاريخ الإطفاء"), widget=UasDateInput())
