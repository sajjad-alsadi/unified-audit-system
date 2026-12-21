"""سر TOTP قبل التسجيل يتجدد في كل زيارة لصفحة الإعداد، فلا يبقى صالحاً سرٌّ نسخه زائر سابق (م-06)."""
import pyotp
from django.urls import reverse

from apps.accounts.models import User

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import make_user


class PendingSecretRotationTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user("rot1", "auditor")
        self.client.post(reverse("accounts:login"), {"username": "rot1", "password": TEST_PASSWORD})

    def _secret(self):
        return User.objects.get(pk=self.user.pk).mfa_secret_plaintext

    def test_each_visit_issues_a_new_secret_and_old_one_is_rejected(self):
        self.client.get(reverse("accounts:mfa_setup"))
        copied = self._secret()
        self.client.get(reverse("accounts:mfa_setup"))
        self.assertNotEqual(self._secret(), copied)
        response = self.client.post(reverse("accounts:mfa_setup"), {"code": pyotp.TOTP(copied).now()})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.get(pk=self.user.pk).mfa_enabled)

    def test_failed_attempt_keeps_the_displayed_secret(self):
        self.client.get(reverse("accounts:mfa_setup"))
        shown = self._secret()
        self.client.post(reverse("accounts:mfa_setup"), {"code": "000000"})
        self.assertEqual(self._secret(), shown)
        self.client.post(reverse("accounts:mfa_setup"), {"code": pyotp.TOTP(shown).now()})
        self.assertTrue(User.objects.get(pk=self.user.pk).mfa_enabled)

    def test_late_setup_visit_does_not_overwrite_confirmed_secret(self):
        """زيارة إعداد قرأت الحالة قبل اعتماد التأكيد لا تدوّر السر بعده، لأن التدوير يعيد الفحص تحت القفل."""
        from unittest import mock

        self.client.get(reverse("accounts:mfa_setup"))
        stale = User.objects.get(pk=self.user.pk)
        confirmed = self._secret()
        self.client.post(reverse("accounts:mfa_setup"), {"code": pyotp.TOTP(confirmed).now()})
        self.assertTrue(User.objects.get(pk=self.user.pk).mfa_enabled)
        self.assertFalse(stale.mfa_enabled)
        with mock.patch("apps.accounts.views._pending_user", return_value=stale):
            self.client.get(reverse("accounts:mfa_setup"))
        self.assertEqual(self._secret(), confirmed)
