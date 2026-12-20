"""عداد قفل الحساب يُحدَّث على الصف المقفل لا على نسخة قديمة (م-04، PRD A7)."""
from unittest.mock import patch

from django.urls import reverse

from apps.accounts.models import User

from tests.base import BaseUserTestCase
from tests.base import make_user


def _concurrent_failure(user_pk):
    """يحاكي طلباً موازياً فشل بين قراءة المستخدم وتحديث العداد ثم يعيد فشل المصادقة."""

    def fake_authenticate(request, username=None, password=None):
        User.objects.filter(pk=user_pk).update(failed_login_count=1)
        return None

    return fake_authenticate


class LockoutCounterRaceTests(BaseUserTestCase):
    def test_parallel_failure_is_not_lost(self):
        user = make_user("race_lock")
        with patch("apps.accounts.views.authenticate", side_effect=_concurrent_failure(user.pk)):
            self.client.post(reverse("accounts:login"), {"username": "race_lock", "password": "Wrong!Password1"})
        user.refresh_from_db()
        self.assertEqual(user.failed_login_count, 2)

    def test_lock_engages_when_db_value_reaches_limit(self):
        user = make_user("race_lock3")

        def bump_to_two(request, username=None, password=None):
            User.objects.filter(pk=user.pk).update(failed_login_count=2)
            return None

        with patch("apps.accounts.views.authenticate", side_effect=bump_to_two):
            self.client.post(reverse("accounts:login"), {"username": "race_lock3", "password": "Wrong!Password1"})
        user.refresh_from_db()
        self.assertTrue(user.is_locked())
        self.assertInAuditLog("account_locked", username="race_lock3", result="failed")
