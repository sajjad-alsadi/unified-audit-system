import time

import pyotp

from django.urls import reverse

from apps.accounts.models import RecoveryCode
from apps.accounts.models import User

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def totp_step_code(user, offset):
    secret = user.mfa_secret_plaintext
    totp = pyotp.TOTP(secret)
    current = int(time.time() // totp.interval)
    return totp.at((current + offset) * totp.interval)


class MfaTotpTests(BaseUserTestCase):
    def _login_password(self, username):
        return self.client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})

    def test_totp_required_and_wrong_code_rejected(self):
        user = make_user("totp_user")
        enable_mfa(user)
        self._login_password("totp_user")
        response = self.client.post(reverse("accounts:login_totp"), {"code": "000000"})
        self.assertContains(response, "غير صحيح")
        self.assertInAuditLog("login_failed", username="totp_user", result="failed")
        self.assertFalse(User.objects.get(pk=user.pk).mfa_enabled is None)

    def test_totp_block_after_3_failures(self):
        from datetime import timedelta

        from django.utils import timezone

        user = make_user("totp_user")
        enable_mfa(user)
        self._login_password("totp_user")
        for _ in range(3):
            self.client.post(reverse("accounts:login_totp"), {"code": "000000"})
        user.refresh_from_db()
        self.assertIsNotNone(user.totp_blocked_until)
        self.assertGreater(user.totp_blocked_until, timezone.now() + timedelta(minutes=14))
        self.assertInAuditLog("totp_blocked", username="totp_user", result="failed")

    def test_recovery_code_single_use(self):
        user = make_user("rec_user")
        codes = enable_mfa(user)
        self._login_password("rec_user")
        response = self.client.post(reverse("accounts:login_recovery"), {"code": codes[0]})
        self.assertRedirects(response, reverse("core:dashboard"), fetch_redirect_response=False)
        self.assertInAuditLog("recovery_codes_used", username="rec_user")
        self.client.logout()
        self._login_password("rec_user")
        response = self.client.post(reverse("accounts:login_recovery"), {"code": codes[0]})
        self.assertContains(response, "غير صحيح")

    def test_session_rotated_after_login(self):
        user = make_user("rot_user")
        enable_mfa(user)
        self._login_password("rot_user")
        key1 = self.client.session.session_key
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})
        key2 = self.client.session.session_key
        self.assertNotEqual(key1, key2)

    def test_single_active_session(self):
        from apps.accounts.models import UserSession

        user = make_user("one_session")
        enable_mfa(user)
        client_b = self.client_class()
        self._login_password("one_session")
        self.client.post(reverse("accounts:login_totp"), {"code": totp_step_code(user, 0)})
        key_a = self.client.session.session_key
        client_b.post(reverse("accounts:login"), {"username": "one_session", "password": TEST_PASSWORD})
        client_b.post(reverse("accounts:login_totp"), {"code": totp_step_code(user, 1)})
        row = UserSession.objects.get(session_key=key_a)
        self.assertEqual(row.invalidated_reason, UserSession.REASON_NEW_LOGIN)

    def test_totp_code_replay_rejected(self):
        user = make_user("replay_user")
        enable_mfa(user)
        self._login_password("replay_user")
        code = totp_step_code(user, 0)
        self.client.post(reverse("accounts:login_totp"), {"code": code})
        self.assertIn("_auth_user_id", self.client.session)
        self.client.logout()
        self._login_password("replay_user")
        self.client.post(reverse("accounts:login_totp"), {"code": code})
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertIn("pending_user_id", self.client.session)
        self.assertInAuditLog("totp_replay", username="replay_user", result="failed")

    def test_consecutive_logins_with_next_step_codes_succeed(self):
        user = make_user("steps_user")
        enable_mfa(user)
        self._login_password("steps_user")
        self.client.post(reverse("accounts:login_totp"), {"code": totp_step_code(user, 0)})
        self.assertIn("_auth_user_id", self.client.session)
        self.client.logout()
        self._login_password("steps_user")
        self.client.post(reverse("accounts:login_totp"), {"code": totp_step_code(user, 1)})
        self.assertIn("_auth_user_id", self.client.session)

    def test_mfa_secret_encrypted_at_rest(self):
        from apps.accounts.models import User as UserModel

        user = make_user("enc_user")
        enable_mfa(user)
        raw = UserModel.objects.get(pk=user.pk).mfa_secret_encrypted
        self.assertNotIn(user.mfa_secret_plaintext.encode(), bytes(raw))


class TotpServiceUnitTests(BaseUserTestCase):
    def test_verify_code_step_rejects_empty_or_nondigit_codes(self):
        from apps.accounts import totp as totp_service

        secret = totp_service.generate_secret()
        self.assertIsNone(totp_service.verify_code_step("", "123456"))
        self.assertIsNone(totp_service.verify_code_step(secret, ""))
        self.assertIsNone(totp_service.verify_code_step(secret, "12a456"))
        self.assertIsNone(totp_service.verify_code_step(secret, "  "))
        self.assertIsNone(totp_service.verify_code_step(secret, "000000"))

    def test_provisioning_uri_contains_issuer_and_account(self):
        from urllib.parse import parse_qs, quote, urlparse

        from apps.accounts import totp as totp_service

        user = make_user("uri_user")
        enable_mfa(user)
        uri = totp_service.provisioning_uri(user)
        parsed = urlparse(uri)
        self.assertEqual(parsed.scheme, "otpauth")
        self.assertIn(quote(user.email), uri)
        self.assertEqual(parse_qs(parsed.query)["issuer"][0], "نظام التدقيق الموحّد")

    def test_qr_svg_data_uri_is_base64_svg(self):
        import base64

        from apps.accounts import totp as totp_service

        data_uri = totp_service.qr_svg_data_uri("otpauth://totp/x")
        self.assertTrue(data_uri.startswith("data:image/svg+xml;base64,"))
        payload = base64.b64decode(data_uri.split(",", 1)[1])
        self.assertIn(b"<svg", payload)
