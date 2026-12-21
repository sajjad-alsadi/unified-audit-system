import re

from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.contrib.auth.password_validation import MinimumLengthValidator as DjangoMinimumLengthValidator
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from apps.accounts.models import PasswordHistory


class MinimumLengthValidator(DjangoMinimumLengthValidator):
    """حد أدنى للطول بالقاعدة نفسها (POL-IS02) لكن بنص مصدره عربي في كتالوج المشروع.

    رسالة Django المدمجة لا يغطيها كتالوجه العربي فكانت تظهر إنكليزية في الواجهة العربية.
    """

    def validate(self, password, user=None):
        if len(password) < self.min_length:
            raise ValidationError(
                _("كلمة المرور قصيرة جداً؛ يجب ألا تقل عن %(min_length)d رمزاً."),
                code="password_too_short",
                params={"min_length": self.min_length},
            )

    def get_help_text(self):
        return _("يجب ألا تقل كلمة المرور عن %(min_length)d رمزاً.") % {"min_length": self.min_length}


class CharacterClassValidator:
    def validate(self, password, user=None):
        if not (
            re.search(r"[a-z]", password)
            and re.search(r"[A-Z]", password)
            and re.search(r"[0-9]", password)
            and re.search(r"[^A-Za-z0-9]", password)
        ):
            raise ValidationError(
                _("يجب أن تحتوي كلمة المرور على حروف كبيرة وصغيرة وأرقام ورموزاً خاصة."),
                code="password_no_character_classes",
            )

    def get_help_text(self):
        return _("يجب أن تحتوي كلمة المرور على الحروف الكبيرة والصغيرة والأرقام والرموز الخاصة.")


class PasswordHistoryValidator:
    def validate(self, password, user=None):
        if user is None or not getattr(user, "pk", None):
            return
        # الكلمة الحالية نفسها ممنوعة (م-03، POL-IS02): وإلا بقيت المؤقتة التي اختارها المدير وتجدّدت مدة الـ90 يوماً
        # دون تغيير فعلي. تُقارن بالتجزئة مباشرة لا بـuser.check_password الذي قد يعيد حفظ التجزئة جانبياً.
        current_hash = getattr(user, "password", "") or ""
        if current_hash and check_password(password, current_hash):
            raise ValidationError(
                _("لا يمكن استخدام إحدى كلمات المرور الأربع الأخيرة."),
                code="password_reused",
            )
        depth = settings.PASSWORD_HISTORY_DEPTH
        for history in PasswordHistory.objects.filter(user=user).order_by("-created_at")[:depth]:
            if check_password(password, history.password_hash):
                raise ValidationError(
                    _("لا يمكن استخدام إحدى كلمات المرور الأربع الأخيرة."),
                    code="password_reused",
                )

    def get_help_text(self):
        return _("لا يجوز إعادة استخدام إحدى كلمات المرور الأربع الأخيرة.")
