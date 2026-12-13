from django import forms
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import EMAIL_DOMAIN, AccessRequest, Division, Permission, Role
from apps.universe.models import AuditableEntity


class LoginForm(forms.Form):
    username = forms.CharField(
        label=_("اسم المستخدم"), max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "username", "autofocus": "autofocus"}),
    )
    password = forms.CharField(
        label=_("كلمة المرور"),
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )


class TotpForm(forms.Form):
    code = forms.CharField(
        label=_("رمز المصادقة"),
        max_length=12,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "autofocus": "autofocus"}),
    )


class RecoveryCodeForm(forms.Form):
    code = forms.CharField(
        label=_("رمز الاسترداد"), max_length=12,
        widget=forms.TextInput(attrs={"autocomplete": "one-time-code", "autofocus": "autofocus"}),
    )


class SetNewPasswordForm(forms.Form):
    new_password1 = forms.CharField(
        label=_("كلمة المرور الجديدة"),
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    new_password2 = forms.CharField(
        label=_("تأكيد كلمة المرور الجديدة"),
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean(self):
        cleaned = super().clean()
        password1 = cleaned.get("new_password1", "")
        password2 = cleaned.get("new_password2", "")
        if password1 and password2 and password1 != password2:
            raise forms.ValidationError(_("كلمتا المرور غير متطابقتين."))
        if self.user is not None and password1:
            from django.contrib.auth.password_validation import validate_password

            validate_password(password1, self.user)
        return cleaned


class PasswordChangeForm(SetNewPasswordForm):
    old_password = forms.CharField(
        label=_("كلمة المرور الحالية"),
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )

    def clean_old_password(self):
        old = self.cleaned_data["old_password"]
        if self.user is None or not self.user.check_password(old):
            raise forms.ValidationError(_("كلمة المرور الحالية غير صحيحة."))
        return old


class ForgotPasswordForm(forms.Form):
    username = forms.CharField(
        label=_("اسم المستخدم"), max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "username"}),
    )


class UserCreateForm(forms.Form):
    username = forms.CharField(
        label=_("اسم المستخدم"), max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    email = forms.EmailField(
        label=_("البريد الإلكتروني (@%(domain)s)") % {"domain": EMAIL_DOMAIN},
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    full_name = forms.CharField(
        label=_("الاسم الكامل"), max_length=200,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    role = forms.ModelChoiceField(label=_("الدور"), queryset=Role.objects.all())
    division = forms.ChoiceField(label=_("الشعبة"), choices=Division.choices, required=False)
    entity = forms.ModelChoiceField(
        label=_("الكيان"),
        queryset=AuditableEntity.objects.filter(is_deleted=False),
        required=False,
    )
    temporary_password = forms.CharField(
        label=_("كلمة المرور المؤقتة"),
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if not email.endswith("@" + EMAIL_DOMAIN):
            raise forms.ValidationError(_("يجب أن يكون البريد على نطاق @%(domain)s.") % {"domain": EMAIL_DOMAIN})
        return email

    def clean(self):
        cleaned = super().clean()
        role = cleaned.get("role")
        division = cleaned.get("division")
        entity = cleaned.get("entity")
        if role and role.code == "auditee" and division:
            raise forms.ValidationError(_("لا تُحدَّد الشعبة لعميل التدقيق."))
        if entity and (not role or role.code != "auditee"):
            raise forms.ValidationError(_("لا يُربط الكيان إلا بحساب عميل التدقيق."))
        return cleaned


class AccessRequestForm(forms.ModelForm):
    class Meta:
        model = AccessRequest
        fields = ["request_type", "target_username", "target_role", "target_permission", "reference"]
        labels = {
            "request_type": _("نوع الطلب"),
            "target_username": _("اسم المستخدم المستهدف"),
            "target_role": _("الدور المطلوب"),
            "target_permission": _("الصلاحية المطلوبة"),
            "reference": _("مرجع الموافقة الأصلية"),
        }
        widgets = {
            "target_username": forms.TextInput(attrs={"autocomplete": "off"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["target_role"].queryset = Role.objects.order_by("code")
        self.fields["target_permission"].queryset = Permission.objects.order_by("code")
        self.fields["target_role"].required = False
        self.fields["target_permission"].required = False

    def clean(self):
        cleaned = super().clean()
        request_type = cleaned.get("request_type")
        target_role = cleaned.get("target_role")
        target_permission = cleaned.get("target_permission")
        if request_type == AccessRequest.TYPE_CHANGE_ROLE:
            if target_role is None:
                raise forms.ValidationError(_("يجب تحديد الدور المطلوب عند طلب تغيير دور."))
            cleaned["target_permission"] = None
        elif request_type == AccessRequest.TYPE_GRANT_PERMISSION:
            if target_permission is None:
                raise forms.ValidationError(_("يجب تحديد الصلاحية المطلوبة عند طلب منح صلاحية."))
            cleaned["target_role"] = None
        else:
            cleaned["target_role"] = None
            cleaned["target_permission"] = None
        return cleaned


class ApproveAccessRequestForm(forms.Form):
    decision = forms.ChoiceField(choices=[("approve", _("اعتماد")), ("reject", _("رفض"))])
