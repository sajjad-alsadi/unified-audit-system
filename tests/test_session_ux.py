"""P0-د (tasks/plan-ui-session-ux.md): تجربة الجلسة — no-store (J-C)، رسائل الانتهاء والخروج وnext (J-B/J-B2)، قفل TOTP (J-D).

لا تغيير في منطق المصادقة: الاختبارات تثبّت الرسائل والترويسات ووجهة ما بعد الدخول فقط.
"""
from django.conf import settings
from django.test import TestCase, override_settings

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import UserSession
from tests.base import TEST_PASSWORD, enable_mfa, make_user

FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])


def sign_in(client, user):
    client.force_login(user)
    UserSession.objects.create(session_key=client.session.session_key, user=user, ip_address="127.0.0.1")


@FAST_HASHER
class NoStoreTests(TestCase):
    """J-C: لا تخزين لأي استجابة ديناميكية، ومنها صفحات الدخول والإعداد المعلَّقة التي تحمل سرّ MFA."""

    def setUp(self):
        SeedRoles().handle()

    def assertNoStore(self, response, label):
        cache = response.headers.get("Cache-Control", "")
        self.assertIn("no-store", cache, f"{label}: {cache!r}")
        self.assertIn("private", cache, f"{label}: {cache!r}")

    def test_authenticated_pages_are_not_stored(self):
        user = make_user("ns_auth", "head")
        enable_mfa(user)
        sign_in(self.client, user)
        for path in ["/", "/engagements/", "/profile/", "/mfa/recovery-codes/", "/session/keepalive/"]:
            self.assertNoStore(self.client.get(path), path)

    def test_login_and_pending_pages_are_not_stored(self):
        self.assertNoStore(self.client.get("/login/"), "/login/")
        enrolled = make_user("ns_totp", "auditor")
        enable_mfa(enrolled)
        self.client.post("/login/", {"username": "ns_totp", "password": TEST_PASSWORD})
        self.assertNoStore(self.client.get("/login/totp/"), "/login/totp/")
        self.assertNoStore(self.client.get("/login/recovery/"), "/login/recovery/")

    def test_mfa_setup_page_with_the_qr_secret_is_not_stored(self):
        make_user("ns_setup", "auditor")
        self.client.post("/login/", {"username": "ns_setup", "password": TEST_PASSWORD})
        response = self.client.get("/mfa/setup/")
        self.assertEqual(response.status_code, 200)
        self.assertNoStore(response, "/mfa/setup/")

    def test_error_and_redirect_responses_are_not_stored(self):
        self.assertNoStore(self.client.get("/no-such-page/"), "404")
        self.assertNoStore(self.client.get("/engagements/"), "redirect to login")

    def test_middleware_sits_behind_whitenoise_so_static_files_keep_their_caching(self):
        # WhiteNoise يردّ على الملفات الثابتة قبل بلوغ الوسطاء التالية؛ وضع الوسيط قبله يمنع تخزينها
        order = settings.MIDDLEWARE
        self.assertGreater(order.index("apps.accounts.middleware.NoStoreMiddleware"), order.index("whitenoise.middleware.WhiteNoiseMiddleware"))

    def test_referrer_policy_is_sent_on_authenticated_pages(self):
        user = make_user("ns_ref", "head")
        enable_mfa(user)
        sign_in(self.client, user)
        self.assertEqual(self.client.get("/").headers.get("Referrer-Policy"), "same-origin")
