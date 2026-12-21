import re

from django.core import mail
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import PasswordResetToken
from apps.accounts.models import hash_reset_token

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user


class PasswordResetTests(BaseUserTestCase):
    NEW_PASSWORD = "N3w!Secure#Passphrase"

    def _request_reset(self, username):
        return self.client.post(reverse("accounts:forgot_password"), {"username": username})

    def test_forgot_password_page_sets_no_store_and_referrer_policy(self):
        response = self.client.get(reverse("accounts:forgot_password"))
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertEqual(response.headers.get("Referrer-Policy"), "no-referrer")

    def test_password_reset_page_sets_no_store_and_referrer_policy(self):
        make_user("reset_user")
        self._request_reset("reset_user")
        token = self._latest_link()
        response = self.client.get(reverse("accounts:password_reset", args=[token]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertEqual(response.headers.get("Referrer-Policy"), "no-referrer")

    def test_invalid_reset_page_also_sets_headers(self):
        response = self.client.get(reverse("accounts:password_reset", args=["bad-token"]))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertEqual(response.headers.get("Referrer-Policy"), "no-referrer")

    def _latest_link(self):
        body = mail.outbox[-1].body
        match = re.search(r"/password/reset/([^/\s]+)/", body)
        self.assertIsNotNone(match, "لم يُعثر على رابط إعادة الضبط في الرسالة")
        return match.group(1)

    def test_generic_response_and_email_sent(self):
        make_user("reset_user")
        response = self._request_reset("reset_user")
        self.assertContains(response, "إن كان الحساب موجوداً")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("reset_user@alsaqi.iq", mail.outbox[0].to)
        self.assertNotIn(TEST_PASSWORD, mail.outbox[0].body)

    def test_email_failure_recorded_in_audit_log(self):
        from unittest.mock import patch

        from apps.auditlog.models import AuditEvent

        make_user("reset_user")
        with patch("apps.accounts.views.send_mail", side_effect=Exception("smtp down")):
            response = self._request_reset("reset_user")
        self.assertContains(response, "إن كان الحساب موجوداً")
        row = AuditEvent.objects.filter(event_code="email_send_failed").latest("created_at")
        self.assertEqual(row.result, AuditEvent.RESULT_FAILED)
        self.assertEqual(row.username_snapshot, "reset_user")
        self.assertNotIn("target", row.detail)
        self.assertEqual(row.detail.get("error"), "Exception")
        self.assertNotIn("smtp down", str(row.detail))

    def test_unknown_user_same_generic_response(self):
        response = self._request_reset("ghost_user")
        self.assertContains(response, "إن كان الحساب موجوداً")
        self.assertEqual(len(mail.outbox), 0)

    def _complete_reset(self, token):
        url = reverse("accounts:password_reset", args=[token])
        page = self.client.get(url)
        self.assertEqual(page.status_code, 200)
        return self.client.post(url, {"new_password1": self.NEW_PASSWORD, "new_password2": self.NEW_PASSWORD})

    def test_reset_link_works_once(self):
        make_user("reset_user")
        self._request_reset("reset_user")
        token = self._latest_link()

        response = self._complete_reset(token)
        self.assertRedirects(response, reverse("accounts:login"))

        user = PasswordResetToken.objects.latest("requested_at").user
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.NEW_PASSWORD))
        row = PasswordResetToken.objects.latest("requested_at")
        self.assertIsNotNone(row.used_at)

        reuse = self.client.get(reverse("accounts:password_reset", args=[token]))
        self.assertEqual(reuse.status_code, 400)

    def test_consuming_reset_invalidates_other_active_tokens(self):
        user = make_user("reset_user")
        self._request_reset("reset_user")
        token = self._latest_link()
        other_raw = "another-active-reset-token"
        other = PasswordResetToken.objects.create(
            user=user,
            token_hash=hash_reset_token(other_raw),
            expires_at=timezone.now() + timezone.timedelta(minutes=10),
        )

        response = self._complete_reset(token)

        self.assertEqual(response.status_code, 302)
        other.refresh_from_db()
        self.assertIsNotNone(other.used_at)
        self.assertEqual(
            PasswordResetToken.objects.filter(user=user, used_at__isnull=True).count(),
            0,
        )

    def test_expired_link_rejected(self):
        make_user("reset_user")
        self._request_reset("reset_user")
        token = self._latest_link()
        row = PasswordResetToken.objects.latest("requested_at")
        row.expires_at = timezone.now() - timezone.timedelta(minutes=1)
        row.save(update_fields=["expires_at"])
        response = self.client.get(reverse("accounts:password_reset", args=[token]))
        self.assertEqual(response.status_code, 400)

    def test_invalid_link_rejected(self):
        make_user("reset_user")
        self._request_reset("reset_user")
        response = self.client.get(reverse("accounts:password_reset", args=["bogus-token-value"]))
        self.assertEqual(response.status_code, 400)
        self._request_reset("reset_user")
        token = self._latest_link()
        self.assertEqual(self.client.get(reverse("accounts:password_reset", args=[token])).status_code, 200)

    def test_rate_limit_3_per_hour(self):
        make_user("reset_user")
        for _ in range(3):
            self._request_reset("reset_user")
        self.assertEqual(PasswordResetToken.objects.count(), 3)
        self.assertEqual(len(mail.outbox), 3)

        blocked = self._request_reset("reset_user")
        # ن-01: بلوغ الحد لا يُعلن (كان يكشف وجود الحساب)؛ الرد العام نفسه ولا رمز ولا بريد جديد
        self.assertNotContains(blocked, "تم تجاوز عدد الطلبات", status_code=200)
        self.assertContains(blocked, "إن كان الحساب موجوداً")
        self.assertEqual(PasswordResetToken.objects.count(), 3)
        self.assertEqual(len(mail.outbox), 3)

    def test_reset_does_not_unlock_or_touch_mfa(self):
        user = make_user("reset_user")
        enable_mfa(user)
        user.locked_until = timezone.now() + timezone.timedelta(minutes=30)
        user.save(update_fields=["locked_until"])

        self._request_reset("reset_user")
        token = self._latest_link()
        self._complete_reset(token)

        user.refresh_from_db()
        self.assertIsNotNone(user.locked_until)
        self.assertTrue(user.mfa_enabled)

    def test_reset_enforces_policy_and_invalidates_sessions(self):
        from apps.accounts.models import UserSession

        user = make_user("reset_user")
        self._request_reset("reset_user")
        token = self._latest_link()

        weak = self.client.post(
            reverse("accounts:password_reset", args=[token]),
            {"new_password1": "11chars!aa", "new_password2": "11chars!aa"},
        )
        self.assertEqual(weak.status_code, 200)
        self.assertTrue(weak.context["form"].errors)

        self._complete_reset(token)
        user.refresh_from_db()
        self.assertTrue(user.check_password(self.NEW_PASSWORD))
        self.assertFalse(UserSession.objects.filter(user=user, invalidated_reason="").exists())
