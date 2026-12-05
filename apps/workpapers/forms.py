from django import forms
from django.utils.translation import gettext_lazy as _

from apps.workpapers.models import Workpaper


class EvidenceUploadForm(forms.Form):
    file = forms.FileField(label=_("ملف الدليل (إلزامي)"))
    pan_attestation = forms.BooleanField(
        label=_("أُقرّ بأن الملف واسمه خاليان من أرقام البطاقات الكاملة وقد قُنِّعت أي أرقام (أول 6 وآخر 4 أرقام فقط) (B11)."),
        required=True,
    )


class WorkpaperForm(forms.ModelForm):
    class Meta:
        model = Workpaper
        fields = ["title_ar", "title_en", "description"]
        labels = {
            "title_ar": _("عنوان ورقة العمل (إلزامي)"),
            "title_en": _("العنوان بالإنكليزية (اختياري)"),
            "description": _("وصف ورقة العمل"),
        }


class WorkpaperReviewForm(forms.Form):
    review_notes = forms.CharField(
        label=_("ملاحظات المراجعة (اختياري)"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class WorkpaperReturnForm(forms.Form):
    return_reason = forms.CharField(
        label=_("سبب الإعادة للتعديل (إلزامي)"),
        max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
