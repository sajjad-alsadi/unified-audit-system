from django import forms
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User, users_with_permission_q
from apps.core.widgets import UasDateInput
from apps.findings.models import Finding
from apps.periodic_review.models import Advance, AdvanceNote, PeriodicReview, Result, GENERAL, ENTRIES, LEGACY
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

    # صلاحية الاعتماد الإشرافي (head/supervisor في مصفوفة 9.2) تخوّل إسناد القيد لمدقق آخر
    # وتعديل نتيجة «مخالفة» أو فك ربط ملاحظتها (م-34)
    SUPERVISORY_PERMISSION = "finding.approve"

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if "transaction_type" in self.fields:
            self.fields["transaction_type"].choices = [("", "---------")] + [(t.value, t.label) for t in GENERAL]
        existing = not self.instance._state.adding  # المعرّف UUID يُولَّد قبل الحفظ فلا يدل pk على وجود القيد
        self._original_result = self.instance.result if existing else None
        self._original_finding_id = self.instance.finding_id if existing else None
        self.fields["entity"].queryset = AuditableEntity.objects.filter(is_deleted=False)
        self.fields["auditor"].queryset = User.objects.filter(
            users_with_permission_q("periodic_review.write"),
            is_active=True,
            is_deleted=False,
        ).distinct()
        self.fields["finding"].queryset = Finding.objects.filter(is_deleted=False)
        self.fields["finding"].required = False
        if user is not None and not self.is_supervisory():
            # المدقق يسجّل قيوده باسمه فقط ولا يعيد نسبة قيد قائم لغيره
            self.fields["auditor"].disabled = True
            if not existing:
                self.initial["auditor"] = user.pk

    def is_supervisory(self):
        return self.user is not None and self.user.has_permission(self.SUPERVISORY_PERMISSION)

    def clean(self):
        cleaned = super().clean()
        if self._original_result == Result.VIOLATION and not self.is_supervisory():
            finding = cleaned.get("finding")
            finding_id = finding.pk if finding else None
            if cleaned.get("result") != Result.VIOLATION or finding_id != self._original_finding_id:
                raise forms.ValidationError(
                    _("تغيير نتيجة «مخالفة» أو ربط ملاحظتها يتطلب صلاحية الاعتماد الإشرافي.")
                )
        return cleaned


class FinanceForm(PeriodicReviewForm):
    class Meta(PeriodicReviewForm.Meta):
        fields = ["reference", "entry_year", "transaction_date", "entity", "amount_iqd", "title",
                  "auditor", "review_date", "result", "notes", "finding"]

    def __init__(self, *args, kind, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.transaction_type = kind
        if kind in LEGACY:
            del self.fields["amount_iqd"]
        if kind not in ENTRIES:
            del self.fields["entry_year"]
        else:
            self.fields["reference"].label = _("رقم القيد")
            self.fields["title"].label = _("بيان القيد")
            self.fields["transaction_date"].label = _("تاريخ القيد")
            for field in ("entry_year", "title"):
                self.fields[field].required = self.instance._state.adding or bool(getattr(self.instance, field))
        if kind not in LEGACY:
            for field in ("reference", "amount_iqd"):
                self.fields[field].required = self.instance._state.adding or bool(getattr(self.instance, field))

    def clean(self):
        data = super().clean()
        if self.data.get("transaction_type", self.instance.transaction_type) != self.instance.transaction_type:
            raise forms.ValidationError(_("نوع المعاملة غير صالح."))
        if self.data.get("currency", "IQD") != "IQD":
            raise forms.ValidationError(_("العملة المعتمدة هي الدينار العراقي."))
        if data.get("amount_iqd") is not None and data["amount_iqd"] <= 0:
            self.add_error("amount_iqd", _("يجب أن يكون المبلغ موجبًا."))
        year = data.get("entry_year")
        if year is not None:
            if not 1000 <= year <= 9999:
                self.add_error("entry_year", _("أدخل سنة من أربعة أرقام."))
            if not data.get("reference") and "reference" in data:
                self.add_error("reference", _("أدخل رقم القيد."))
            if PeriodicReview.objects.filter(transaction_type=self.instance.transaction_type,
                    entity=data.get("entity"), entry_year=year, reference=data.get("reference")
                    ).exclude(pk=self.instance.pk).exists():
                self.add_error("reference", _("القيد مسجّل سابقًا لهذه الجهة والسنة."))
        return data


class AdvanceForm(forms.ModelForm):
    class Meta:
        model = Advance
        fields = ("entity", "year", "number", "paid_on", "beneficiary", "purpose", "amount")
        labels = {"amount": _("المبلغ بالدينار العراقي")}
        widgets = {"paid_on": UasDateInput()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["entity"].queryset = AuditableEntity.objects.filter(is_deleted=False)

    def clean(self):
        data = super().clean()
        if self.data.get("currency", "IQD") != "IQD":
            raise forms.ValidationError(_("العملة المعتمدة هي الدينار العراقي."))
        self.instance.currency = "IQD"
        return data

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
