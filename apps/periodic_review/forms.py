from django import forms
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User
from apps.findings.models import Finding
from apps.periodic_review.models import PeriodicReview
from apps.universe.models import AuditableEntity


class PeriodicReviewForm(forms.ModelForm):
    class Meta:
        model = PeriodicReview
        fields = [
            "transaction_type",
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
            "transaction_date": forms.DateInput(attrs={"type": "date"}),
            "review_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["entity"].queryset = AuditableEntity.objects.filter(is_deleted=False)
        self.fields["auditor"].queryset = User.objects.filter(is_active=True)
        self.fields["finding"].queryset = Finding.objects.filter(is_deleted=False)
        self.fields["finding"].required = False
