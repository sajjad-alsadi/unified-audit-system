from django import forms
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import EMAIL_DOMAIN, AccessRequest, HeadTitle, Permission, Role
from apps.universe.models import AuditableEntity


INELIGIBLE_ROLE_MSG = _("دور المستخدم المستهدف غير مؤهل لهذه الصلاحية؛ لا تُمنح له.")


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
    field_order = ["old_password"]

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
    """يُكمل إنشاء حساب من طلب create_account معتمد ومنفَّذ.

    الدور والبريد والشعبة والكيان تُؤخذ من الطلب المعتمد ولا يختارها المنفّذ (PRD A15)،
    ولا يضع المنفّذ كلمة مرور: يُرسل النظام رابط تعيين لمرة واحدة إلى البريد المعتمد (PRD A13).
    """

    username = forms.CharField(
        label=_("اسم المستخدم"), max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    full_name = forms.CharField(
        label=_("الاسم الكامل"), max_length=200,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )


class HeadTitleForm(forms.Form):
    head_title = forms.ChoiceField(label=_("الصفة"), choices=HeadTitle.choices, required=False)

    def clean_head_title(self):
        # «غير محدد» قيمة صريحة؛ غياب الحقل من الطلب لا يمسح صفة قائمة
        if "head_title" not in self.data:
            raise forms.ValidationError(_("اختر الصفة من القائمة."))
        return self.cleaned_data["head_title"]


class AccessRequestForm(forms.ModelForm):
    class Meta:
        model = AccessRequest
        fields = [
            "request_type",
            "target_username",
            "target_role",
            "target_permission",
            "target_email",
            "target_division",
            "target_entity",
            "reference",
            "reason",
        ]
        labels = {
            "request_type": _("نوع الطلب"),
            "target_username": _("اسم المستخدم المستهدف"),
            "target_role": _("الدور المطلوب"),
            "target_permission": _("الصلاحية المطلوبة"),
            "target_email": _("البريد الإلكتروني (@%(domain)s)") % {"domain": EMAIL_DOMAIN},
            "target_division": _("الشعبة"),
            "target_entity": _("الكيان"),
            "reference": _("مرجع الموافقة الأصلية"),
            "reason": _("سبب الطلب"),
        }
        widgets = {
            "target_username": forms.TextInput(attrs={"autocomplete": "off"}),
            "target_email": forms.TextInput(attrs={"autocomplete": "off"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["target_role"].queryset = Role.objects.order_by("code")
        self.fields["target_permission"].queryset = Permission.objects.order_by("code")
        self.fields["target_entity"].queryset = AuditableEntity.objects.filter(is_deleted=False)
        self.fields["target_role"].required = False
        self.fields["target_permission"].required = False

    def clean_target_email(self):
        return (self.cleaned_data.get("target_email") or "").strip().lower()

    def clean(self):
        cleaned = super().clean()
        request_type = cleaned.get("request_type")
        target_role = cleaned.get("target_role")
        target_permission = cleaned.get("target_permission")
        if request_type == AccessRequest.TYPE_CREATE_ACCOUNT:
            self._clean_create_account(cleaned)
            cleaned["target_permission"] = None
            return cleaned
        cleaned["target_email"] = ""
        cleaned["target_division"] = ""
        cleaned["target_entity"] = None
        if request_type == AccessRequest.TYPE_CHANGE_ROLE:
            if target_role is None:
                raise forms.ValidationError(_("يجب تحديد الدور المطلوب عند طلب تغيير دور."))
            cleaned["target_permission"] = None
        elif request_type == AccessRequest.TYPE_GRANT_PERMISSION:
            if target_permission is None:
                raise forms.ValidationError(_("يجب تحديد الصلاحية المطلوبة عند طلب منح صلاحية."))
            from apps.accounts.models import User

            username = (cleaned.get("target_username") or "").strip()
            target = User.objects.select_related("role").filter(username=username, is_deleted=False).first()
            if target is not None and not target.is_eligible_for(target_permission.code):
                raise forms.ValidationError(INELIGIBLE_ROLE_MSG)
            cleaned["target_role"] = None
        elif request_type == AccessRequest.TYPE_REVOKE_PERMISSION:
            from apps.accounts.models import UserPermission

            if target_permission is None:
                raise forms.ValidationError(_("يجب تحديد الصلاحية المطلوب سحبها."))
            if not (cleaned.get("reason") or "").strip():
                raise forms.ValidationError(_("يجب ذكر سبب سحب الصلاحية."))
            username = (cleaned.get("target_username") or "").strip()
            if not UserPermission.objects.filter(
                user__username=username, user__is_deleted=False, permission=target_permission
            ).exists():
                raise forms.ValidationError(_("لا توجد صلاحية شخصية بهذا الاسم لهذا المستخدم."))
            cleaned["target_role"] = None
        elif request_type == AccessRequest.TYPE_REACTIVATE_ACCOUNT:
            from apps.accounts.models import User

            username = (cleaned.get("target_username") or "").strip()
            if not User.objects.filter(username=username, is_active=False, is_deleted=False).exists():
                raise forms.ValidationError(_("لا يوجد حساب معطَّل بهذا الاسم."))
            cleaned["target_role"] = None
            cleaned["target_permission"] = None
        else:
            cleaned["target_role"] = None
            cleaned["target_permission"] = None
        return cleaned

    def _clean_create_account(self, cleaned):
        """مواصفات الحساب الجديد كاملة في الطلب، فيعتمدها المعتمِد ولا يغيّرها المنفّذ (PRD A15)."""

        from apps.accounts.models import User

        role = cleaned.get("target_role")
        email = cleaned.get("target_email")
        division = cleaned.get("target_division")
        entity = cleaned.get("target_entity")
        if role is None:
            raise forms.ValidationError(_("يجب تحديد الدور المطلوب للحساب الجديد."))
        if not email and "target_email" not in self.errors:
            raise forms.ValidationError(_("يجب تحديد البريد الإلكتروني للحساب الجديد."))
        if email and User.objects.filter(email__iexact=email).exists():
            self.add_error("target_email", _("هذا البريد مستخدم مسبقاً."))
        if role.code == "auditee" and division:
            raise forms.ValidationError(_("لا تُحدَّد الشعبة لعميل التدقيق."))
        if entity and role.code != "auditee":
            raise forms.ValidationError(_("لا يُربط الكيان إلا بحساب عميل التدقيق."))
        if role.code == "auditee" and entity is None:
            raise forms.ValidationError(_("يجب ربط حساب عميل التدقيق بكيان."))
