from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.core.widgets import UasDateInput
from apps.reports.models import MEETING_FIELDS, PERIOD_FIELDS, PeriodicReport, ReportState


class AttendeesField(forms.CharField):
    """المتصفح يرسل السطر بمحرفين ويعدّه واحداً، فيُوحَّد قبل فحص الطول والمقارنة بالمحفوظ."""

    def to_python(self, value):
        return super().to_python(value).replace("\r\n", "\n")


class CorrectionReasonForm(forms.Form):
    reason = forms.CharField(
        label=_("سبب التصحيح (إلزامي)"), max_length=500, error_messages={"required": _("سبب التصحيح مطلوب.")}
    )


class RejectionReasonForm(forms.Form):
    reason = forms.CharField(
        label=_("سبب الرفض"),
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 2}),
        error_messages={"required": _("سبب الرفض إلزامي.")},
    )


class ReportDetailsForm(forms.Form):
    """فترة التقرير واجتماع مناقشة ملاحظاته. المسودة تُحفظ ناقصة، والفترة لازمة أثناء المراجعة، ولما اعتُمد قبل الترقية الاجتماع وحده."""

    covers_from = forms.DateField(label=_("بداية الفترة"), widget=UasDateInput(), required=False)
    covers_to = forms.DateField(label=_("نهاية الفترة"), widget=UasDateInput(), required=False)
    discussion_held_on = forms.DateField(label=_("تاريخ الاجتماع"), widget=UasDateInput(), required=False)
    discussion_attendees = AttendeesField(
        label=_("حضور الاجتماع"),
        widget=forms.Textarea(attrs={"rows": 4}),
        max_length=PeriodicReport._meta.get_field("discussion_attendees").max_length,
        required=False,
        help_text=_("اكتب كل اسم في سطر. لا تُطبع الأسماء في التقرير، ويراها مُعدّوه ومن يراجعه أو يعتمده."),
    )
    seen_fingerprint = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, report, **kwargs):
        saved = {name: getattr(report, name) for name in (*PERIOD_FIELDS, *MEETING_FIELDS)}
        super().__init__(*args, initial={**saved, "seen_fingerprint": report.details_fingerprint()}, **kwargs)
        required = ()
        if report.approved_without_period:
            for name in PERIOD_FIELDS:
                del self.fields[name]
            required = MEETING_FIELDS
            self.fields["discussion_attendees"].help_text = _(
                "اكتب كل اسم في سطر. لا تُطبع الأسماء في التقرير، ويراها مُعدّوه ومن يراجعه أو يعتمده، وحامل صلاحية إصداره حتى يصدر."
            )
        elif report.state == ReportState.UNDER_REVIEW:
            required = PERIOD_FIELDS
        for name in required:
            self.fields[name].required = True

    @property
    def sections(self):
        for title, names in ((_("فترة التقرير"), PERIOD_FIELDS), (_("اجتماع مناقشة الملاحظات"), MEETING_FIELDS)):
            if fields := [self[name] for name in names if name in self.fields]:
                yield {"title": title, "fields": fields}

    def clean_discussion_held_on(self):
        held_on = self.cleaned_data["discussion_held_on"]
        if held_on is not None and held_on > timezone.localdate():
            raise forms.ValidationError(_("لم يحن هذا التاريخ بعد. أدخل تاريخ اجتماع انعقد."))
        return held_on

    def clean(self):
        cleaned = super().clean()
        self._require_both(PERIOD_FIELDS, _("أدخل بداية الفترة ونهايتها معاً."))
        self._require_both(MEETING_FIELDS, _("أدخل تاريخ الاجتماع وأسماء الحضور معاً."))
        start, end = cleaned.get("covers_from"), cleaned.get("covers_to")
        if start and end and start > end:
            self.add_error("covers_to", _("نهاية الفترة قبل بدايتها."))
        return cleaned

    @property
    def changed_values(self):
        """ما يخالف المحفوظ الآن من القيم المقبولة."""
        return {name: self.cleaned_data[name] for name in (*PERIOD_FIELDS, *MEETING_FIELDS)
                if name in self.fields and self.cleaned_data[name] != self.initial[name]}

    @property
    def is_stale(self):
        """هل يكتب فوق تعديل حُفظ بعد فتحه؟"""
        return bool(self.changed_values) and self.cleaned_data["seen_fingerprint"] != self.initial["seen_fingerprint"]

    def show_as_current(self):
        """بعد عرض المحفوظ الآن بجانب ما كُتب: الحفظ التالي مقصود، فيحمل بصمة ما عُرض."""
        self.data = self.data.copy()
        self.data["seen_fingerprint"] = self.initial["seen_fingerprint"]

    def _require_both(self, names, message):
        """الخطأ على الحقل الناقص؛ وحقل له خطؤه يكفيه."""
        if any(name in self.errors or name not in self.fields for name in names):
            return
        empty = [name for name in names if not self.cleaned_data[name]]
        if len(empty) == 1:
            self.add_error(empty[0], message)
