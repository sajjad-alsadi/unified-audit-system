"""سياسة كلمة المرور (م-03، ن-10): لا إعادة للكلمة الحالية، والتشابه يشمل الاسم الكامل."""
from unittest import mock

from django.contrib.auth.password_validation import validate_password
from django.contrib.sessions.backends.db import SessionStore
from django.core.exceptions import ValidationError
from django.test import RequestFactory
from django.urls import reverse

from apps.accounts.models import PasswordHistory
from apps.accounts.models import User
from apps.accounts.models import UserSession
from apps.accounts.views import _apply_password_change

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


class CurrentPasswordReuseTests(BaseUserTestCase):
    def test_validator_rejects_the_current_password(self):
        user = make_user("reuse1")
        with self.assertRaises(ValidationError) as ctx:
            validate_password(TEST_PASSWORD, user)
        self.assertIn("password_reused", [e.code for e in ctx.exception.error_list])

    def test_forced_change_cannot_keep_the_temporary_password(self):
        user = make_user("reuse2")
        enable_mfa(user)
        User.objects.filter(pk=user.pk).update(must_change_password=True)
        self.client.post(reverse("accounts:login"), {"username": "reuse2", "password": TEST_PASSWORD})
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})
        before = User.objects.get(pk=user.pk).password_changed_at
        response = self.client.post(
            reverse("accounts:force_change_password"),
            {"new_password1": TEST_PASSWORD, "new_password2": TEST_PASSWORD},
        )
        self.assertEqual(response.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.must_change_password)
        self.assertEqual(user.password_changed_at, before)

    def test_unusable_password_does_not_block_a_new_one(self):
        user = make_user("reuse3")
        user.set_unusable_password()
        user.save()
        validate_password(TEST_PASSWORD, user)


class CurrentSessionAfterChangeTests(BaseUserTestCase):
    def login(self, client, user):
        client.post(reverse("accounts:login"), {"username": user.username, "password": TEST_PASSWORD})
        User.objects.filter(pk=user.pk).update(totp_last_timestep=None)
        client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})

    def test_the_changing_session_survives_with_a_new_key_and_others_end(self):
        """المستخدم الذي غيّر كلمة مروره كان يُطرد إلى الدخول وتضيع رسالة النجاح رغم استثناء جلسته من الإبطال."""
        new = "Fresh-Pass-2026!"
        for forced in (False, True):
            with self.subTest(forced=forced):
                user = make_user(f"keep{int(forced)}")
                enable_mfa(user)
                User.objects.filter(pk=user.pk).update(must_change_password=forced)
                self.client.logout()
                self.login(self.client, user)
                old_key = self.client.session.session_key
                other = UserSession.objects.create(user=user, session_key=f"other-device-{int(forced)}")
                name = "accounts:force_change_password" if forced else "accounts:password_change"
                self.client.post(reverse(name), {"old_password": TEST_PASSWORD, "new_password1": new, "new_password2": new})
                self.assertEqual(self.client.get(reverse("accounts:profile")).status_code, 200)
                self.assertNotEqual(self.client.session.session_key, old_key)
                other.refresh_from_db()
                self.assertTrue(other.invalidated_reason)


class StalePasswordChangeTests(BaseUserTestCase):
    def test_stale_old_hash_is_rejected_inside_transaction(self):
        user = make_user("stale_password_user")
        stale = User.objects.get(pk=user.pk)
        other = User.objects.get(pk=user.pk)
        other.set_password("0ther!Secure#Pass")
        other.save()
        request = RequestFactory().post(reverse("accounts:password_change"))
        request.user = stale
        request.session = SessionStore()

        with (
            mock.patch("apps.accounts.views.record"),
            mock.patch("apps.accounts.views.messages.success"),
            mock.patch("apps.accounts.views._send_password_changed_email"),
        ):
            with self.assertRaises(ValidationError):
                _apply_password_change(
                    request,
                    stale,
                    "N3w!Secure#Passphrase",
                    forced=False,
                )

        self.assertEqual(PasswordHistory.objects.filter(user=user).count(), 0)
