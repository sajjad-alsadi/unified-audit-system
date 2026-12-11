from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import UserSession

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _full_login(client, username):
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = UserSession._meta.get_field("user").related_model.objects.get(username=username)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class SessionPolicyTests(BaseUserTestCase):
    def _login(self, username):
        client = self.client
        client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
        from apps.accounts.models import User as UserModel

        user = UserModel.objects.get(username=username)
        if not user.mfa_enabled:
            enable_mfa(user)
        client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})
        return user

    def test_idle_session_timeout(self):
        make_user("idle_user")
        user = self._login("idle_user")
        key = self.client.session.session_key
        row = UserSession.objects.get(session_key=key)
        row.last_seen_at = timezone.now() - timedelta(minutes=16)
        row.save(update_fields=["last_seen_at"])
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response.url)
        row.refresh_from_db()
        self.assertEqual(row.invalidated_reason, UserSession.REASON_IDLE_TIMEOUT)
        self.assertInAuditLog("session_invalidated", username="idle_user")

    def test_active_session_not_timed_out(self):
        make_user("active_user")
        self._login("active_user")
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)

    def test_deactivated_user_sessions_invalidated(self):
        make_user("gone_user")
        user = self._login("gone_user")
        UserSession.invalidate_user_sessions(user, UserSession.REASON_ADMIN)
        row = UserSession.objects.get(session_key=self.client.session.session_key)
        self.assertEqual(row.invalidated_reason, UserSession.REASON_ADMIN)

    def test_must_change_password_gate(self):
        user = make_user("fresh_user")
        enable_mfa(user)
        user.must_change_password = True
        user.save(update_fields=["must_change_password"])
        _full_login(self.client, "fresh_user")
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:force_change_password"), response.url)

    def test_force_change_clears_flag_and_records_event(self):
        user = make_user("fresh_user")
        enable_mfa(user)
        user.must_change_password = True
        user.save(update_fields=["must_change_password"])
        _full_login(self.client, "fresh_user")
        self.client.post(
            reverse("accounts:force_change_password"),
            {"new_password1": "N3w!Passphrase#9", "new_password2": "N3w!Passphrase#9"},
        )
        user.refresh_from_db()
        self.assertFalse(user.must_change_password)
        self.assertInAuditLog("password_forced_change", username="fresh_user")

    def test_password_expiry_90_days(self):
        from django.conf import settings as s

        user = make_user("old_pass_user")
        enable_mfa(user)
        user.password_changed_at = timezone.now() - timedelta(days=s.PASSWORD_EXPIRY_DAYS + 1)
        user.save(update_fields=["password_changed_at"])
        self.assertTrue(user.password_expired())
        self.client.post(reverse("accounts:login"), {"username": "old_pass_user", "password": TEST_PASSWORD})
        user.refresh_from_db()
        self.assertTrue(user.must_change_password)


    def test_unknown_session_row_forces_relogin(self):
        make_user("orphan_session_user")
        user = self._login("orphan_session_user")
        UserSession.objects.filter(user=user).delete()
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response.url)

class ClientIpTests(BaseUserTestCase):
    def _request(self, remote, real_ip=None):
        from django.test import RequestFactory

        factory = RequestFactory()
        meta = {"REMOTE_ADDR": remote}
        if real_ip is not None:
            meta["HTTP_X_REAL_IP"] = real_ip
        return factory.get("/login", **meta)

    def test_untrusted_proxy_ignores_header(self):
        from unittest.mock import patch

        from apps.accounts.middleware import client_ip

        request = self._request("203.0.113.10", real_ip="9.9.9.9")
        with patch("apps.accounts.middleware.settings") as mock_settings:
            mock_settings.TRUSTED_PROXIES = ()
            self.assertEqual(client_ip(request), "203.0.113.10")

    def test_trusted_proxy_reads_real_ip(self):
        import ipaddress
        from unittest.mock import patch

        from apps.accounts.middleware import client_ip

        request = self._request("172.28.0.5", real_ip="10.1.2.3")
        with patch("apps.accounts.middleware.settings") as mock_settings:
            mock_settings.TRUSTED_PROXIES = (ipaddress.ip_network("172.28.0.0/24"),)
            self.assertEqual(client_ip(request), "10.1.2.3")

    def test_no_trusted_proxies_keeps_remote_addr(self):
        from unittest.mock import patch

        from apps.accounts.middleware import client_ip

        request = self._request("192.168.1.7")
        with patch("apps.accounts.middleware.settings") as mock_settings:
            mock_settings.TRUSTED_PROXIES = ()
            self.assertEqual(client_ip(request), "192.168.1.7")

    def test_trusted_proxy_drops_invalid_real_ip(self):
        import ipaddress
        from unittest.mock import patch

        from apps.accounts.middleware import client_ip

        request = self._request("172.28.0.5", real_ip="not-an-ip; malicious")
        with patch("apps.accounts.middleware.settings") as mock_settings:
            mock_settings.TRUSTED_PROXIES = (ipaddress.ip_network("172.28.0.0/24"),)
            self.assertEqual(client_ip(request), "172.28.0.5")


class SessionKeepaliveTests(BaseUserTestCase):
    def _login(self, username):
        client = self.client
        client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
        from apps.accounts.models import User as UserModel

        user = UserModel.objects.get(username=username)
        if not user.mfa_enabled:
            enable_mfa(user)
        client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})
        return user

    def test_keepalive_updates_last_seen_and_reports_idle_limit(self):
        make_user("keepalive_user")
        self._login("keepalive_user")
        row = UserSession.objects.get(session_key=self.client.session.session_key)
        row.last_seen_at = timezone.now() - timedelta(minutes=10)
        row.save(update_fields=["last_seen_at"])
        response = self.client.get(reverse("accounts:session_keepalive"))
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {"authenticated": True, "idle_minutes": 15})
        row.refresh_from_db()
        self.assertLess((timezone.now() - row.last_seen_at).total_seconds(), 60)

    def test_keepalive_requires_authentication(self):
        response = self.client.get(reverse("accounts:session_keepalive"))
        self.assertEqual(response.status_code, 401)

    def test_must_change_password_gate_english_path(self):
        user = make_user("fresh_en_user")
        enable_mfa(user)
        user.must_change_password = True
        user.save(update_fields=["must_change_password"])
        _full_login(self.client, "fresh_en_user")
        response = self.client.get("/en/", follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("/en/password/force-change/", response.redirect_chain[-1][0])

    def test_must_change_password_gate_arabic_path(self):
        user = make_user("fresh_ar_user")
        enable_mfa(user)
        user.must_change_password = True
        user.save(update_fields=["must_change_password"])
        _full_login(self.client, "fresh_ar_user")
        response = self.client.get("/", follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn("/password/force-change/", response.redirect_chain[-1][0])
