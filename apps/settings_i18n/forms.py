from django import forms
from django.utils.translation import gettext_lazy as _

from apps.core.widgets import UasDateInput
from apps.settings_i18n.models import OfficialHoliday, SystemSettings


class SystemSettingsForm(forms.ModelForm):
    class Meta:
        model = SystemSettings
        fields = ["company_name", "division_name", "report_footer_text"]

    def clean_company_name(self):
        return self.cleaned_data["company_name"].strip()

    def clean_division_name(self):
        return self.cleaned_data["division_name"].strip()

    def clean_report_footer_text(self):
        return self.cleaned_data["report_footer_text"].strip()


class OfficialHolidayForm(forms.ModelForm):
    class Meta:
        model = OfficialHoliday
        fields = ["date", "name_ar"]
        widgets = {
            "date": UasDateInput(),
        }

    def clean_name_ar(self):
        return self.cleaned_data["name_ar"].strip()

    def clean_date(self):
        date = self.cleaned_data["date"]
        if OfficialHoliday.objects.filter(date=date).exists():
            raise forms.ValidationError(_("يوجد عطلة رسمية مسجلة في هذا التاريخ."))
        return date
