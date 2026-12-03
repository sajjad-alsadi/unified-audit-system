import re

from django.contrib.auth.hashers import check_password
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from apps.accounts.models import PasswordHistory
from django.conf import settings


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
        depth = settings.PASSWORD_HISTORY_DEPTH
        for history in PasswordHistory.objects.filter(user=user).order_by("-created_at")[:depth]:
            if check_password(password, history.password_hash):
                raise ValidationError(
                    _("لا يمكن استخدام إحدى كلمات المرور الأربع الأخيرة."),
                    code="password_reused",
                )

    def get_help_text(self):
        return _("لا يجوز إعادة استخدام إحدى كلمات المرور الأربع الأخيرة.")
