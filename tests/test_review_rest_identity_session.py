"""ن-10: التحقق من التشابه يشمل الاسم الكامل، وللجلسة مدة مطلقة."""
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import UserSession

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


class FullNameSimilarityTests(BaseUserTestCase):
    def test_password_resembling_full_name_is_rejected(self):
        user = make_user("simuser")
        user.full_name = "Mustafa Kadhimiyah"
        with self.assertRaises(ValidationError):
            validate_password("MustafaKadhimiyah1!", user)


class AbsoluteSessionLifetimeTests(BaseUserTestCase):
    def test_session_older_than_absolute_limit_is_ended(self):
        user = make_user("abs1")
        enable_mfa(user)
        self.client.post(reverse("accounts:login"), {"username": "abs1", "password": TEST_PASSWORD})
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})
        self.assertEqual(self.client.get(reverse("accounts:profile")).status_code, 200)
        UserSession.objects.filter(user=user, invalidated_reason="").update(
            created_at=timezone.now() - timedelta(hours=settings.ABSOLUTE_SESSION_HOURS, minutes=1)
        )
        response = self.client.get(reverse("accounts:profile"))
        self.assertNotEqual(response.status_code, 200)
        self.assertFalse(UserSession.objects.filter(user=user, invalidated_reason="").exists())
        self.assertInAuditLog("session_invalidated", username="abs1")
