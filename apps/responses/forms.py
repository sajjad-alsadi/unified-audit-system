from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.widgets import UasDateInput
from apps.findings.forms import reject_pan_fields
from apps.responses.models import (
    ALLOWED_REVIEW_DECISIONS,
    ManagementResponse,
    ReviewDecision,
    decision_allowed_for_stance,
)


class ManagementResponseForm(forms.ModelForm):
    class Meta:
        model = ManagementResponse
        fields = ["stance", "objection_justification", "processing_plan", "target_date"]
        labels = {
            "stance": _("الموقف من الملاحظة"),
            "objection_justification": _("مبررات الاعتراض (إلزامية عند الاعتراض)"),
            "processing_plan": _("خطة المعالجة (إلزامية عند الموافقة)"),
            "target_date": _("التاريخ المستهدف للإنجاز (إلزامي عند الموافقة)"),
        }
        widgets = {
            "objection_justification": forms.Textarea(attrs={"rows": 3}),
            "processing_plan": forms.Textarea(attrs={"rows": 3}),
            "target_date": UasDateInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["target_date"].widget.attrs["min"] = timezone.localdate().isoformat()

    def clean(self):
        cleaned = super().clean()
        target_date = cleaned.get("target_date")
        if target_date is not None and target_date < timezone.localdate():
            self.add_error(
                "target_date",
                _("التاريخ المستهدف للإنجاز لا يسبق تاريخ تقديم الرد."),
            )
        reject_pan_fields(self, ("objection_justification", "processing_plan"))
        return cleaned


class ResponseReviewForm(forms.Form):
    decision = forms.ChoiceField(
        label=_("قرار مراجعة الرد"),
        choices=ReviewDecision.choices,
        widget=forms.RadioSelect,
    )
    comment = forms.CharField(
        label=_("التعليق المرافق"),
        max_length=1000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, stance=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.stance = stance
        if stance in ALLOWED_REVIEW_DECISIONS:
            allowed = ALLOWED_REVIEW_DECISIONS[stance]
            self.fields["decision"].choices = [
                (value, label) for value, label in ReviewDecision.choices if value in allowed
            ]

    def clean_comment(self):
        return (self.cleaned_data.get("comment") or "").strip()

    def clean(self):
        cleaned = super().clean()
        decision = cleaned.get("decision")
        comment = cleaned.get("comment") or ""
        reject_pan_fields(self, ("comment",))
        if decision == ReviewDecision.CLARIFICATION_REQUESTED and not comment:
            self.add_error("comment", _("سبب طلب الاستيضاح إلزامي مسجَّل."))
        if (
            decision
            and self.stance is not None
            and not decision_allowed_for_stance(self.stance, decision)
        ):
            self.add_error("decision", _("قرار المراجعة لا يتوافق مع موقف عميل التدقيق من الملاحظة."))
        return cleaned


class ResponseAttachmentForm(forms.Form):
    file = forms.FileField(label=_("ملف الدليل (بحد أقصى 10MB)"))
    # م-17: الإقرار نفسه المطلوب عند رفع أدلة أوراق العمل.
    pan_attestation = forms.BooleanField(
        label=_("أُقرّ بأن الملف واسمه خاليان من أرقام البطاقات الكاملة وقد قُنِّعت أي أرقام (أول 6 وآخر 4 أرقام فقط)."),
        required=True,
    )
