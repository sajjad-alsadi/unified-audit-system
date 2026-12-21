"""P0-د (tasks/plan-ui-session-ux.md): تجربة الجلسة — no-store (J-C)، رسائل الانتهاء والخروج وnext (J-B/J-B2)، قفل TOTP (J-D).

لا تغيير في منطق المصادقة: الاختبارات تثبّت الرسائل والترويسات ووجهة ما بعد الدخول فقط.
"""
from datetime import timedelta
from urllib.parse import quote

from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import UserSession
from tests.base import TEST_PASSWORD, enable_mfa, make_user, totp_now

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


def expire(user):
    UserSession.objects.filter(user=user).update(last_seen_at=timezone.now() - timedelta(minutes=settings.IDLE_SESSION_MINUTES + 1))


IDLE_MESSAGE = "انتهت جلستك بسبب الخمول"
ENDED_MESSAGE = "انتهت جلستك؛ سجّل الدخول من جديد."
LOGOUT_MESSAGE = "تم تسجيل خروجك."


@FAST_HASHER
class SessionEndedMessageTests(TestCase):
    """J-B/J-B2: لماذا هبطت على الدخول، ومن أين أتيت."""

    def setUp(self):
        SeedRoles().handle()
        self.user = make_user("se_user", "head")
        enable_mfa(self.user)
        sign_in(self.client, self.user)

    def test_idle_expiry_explains_why_and_keeps_the_destination(self):
        expire(self.user)
        response = self.client.get("/engagements/", follow=True)
        self.assertEqual(response.redirect_chain, [("/login/?next=/engagements/", 302)])
        self.assertContains(response, IDLE_MESSAGE)

    def test_the_explanation_is_shown_once(self):
        expire(self.user)
        self.client.get("/engagements/", follow=True)
        self.assertNotContains(self.client.get("/login/"), IDLE_MESSAGE)

    def test_idle_expiry_keeps_the_query_string_of_a_get(self):
        expire(self.user)
        response = self.client.get("/engagements/?page=2", follow=True)
        self.assertEqual(response.redirect_chain[0][0], "/login/?next=/engagements/%3Fpage%3D2")

    def test_idle_expiry_on_post_does_not_keep_a_destination(self):
        expire(self.user)
        response = self.client.post("/policy-ack/", follow=True)
        self.assertEqual(response.redirect_chain, [("/login/", 302)])
        self.assertContains(response, IDLE_MESSAGE)

    def test_idle_expiry_on_auth_endpoints_does_not_loop_or_keep_next(self):
        expire(self.user)
        response = self.client.get("/login/", follow=True)
        self.assertEqual(response.redirect_chain, [("/login/", 302)])
        self.assertContains(response, IDLE_MESSAGE)

    def test_idle_expiry_for_htmx_asks_the_browser_to_navigate_instead_of_swapping_a_login_page(self):
        expire(self.user)
        response = self.client.get("/engagements/?page=2", HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["HX-Redirect"], "/login/")
        self.assertNotIn("<html", response.content.decode().lower())
        self.assertContains(self.client.get("/login/"), IDLE_MESSAGE)

    def test_idle_expiry_for_a_json_fetch_returns_401_and_keeps_the_message_for_the_navigation(self):
        expire(self.user)
        response = self.client.get("/session/keepalive/", HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"authenticated": False})
        self.assertContains(self.client.get("/login/"), IDLE_MESSAGE)

    def test_a_session_ended_for_another_reason_gets_a_generic_message_without_the_reason(self):
        UserSession.objects.filter(user=self.user).update(invalidated_reason=UserSession.REASON_NEW_LOGIN)
        response = self.client.get("/engagements/", follow=True)
        self.assertEqual(response.redirect_chain, [("/login/?next=/engagements/", 302)])
        self.assertContains(response, ENDED_MESSAGE)
        self.assertNotContains(response, IDLE_MESSAGE)

    def test_logout_confirms_to_the_user(self):
        response = self.client.post("/logout/", follow=True)
        self.assertEqual(response.redirect_chain, [("/login/", 302)])
        self.assertContains(response, LOGOUT_MESSAGE)
        self.assertNotContains(self.client.get("/login/"), LOGOUT_MESSAGE)

    def test_anonymous_logout_post_shows_no_confirmation(self):
        self.client.logout()
        self.assertNotContains(self.client.post("/logout/", follow=True), LOGOUT_MESSAGE)

    def test_messages_follow_the_language_of_the_request(self):
        expire(self.user)
        response = self.client.get("/en/engagements/", follow=True)
        self.assertEqual(response.redirect_chain, [("/en/login/?next=/en/engagements/", 302)])
        self.assertContains(response, "Your session ended because of inactivity. Please sign in again.")


@FAST_HASHER
class PostLoginDestinationTests(TestCase):
    """J-B2: next يمرّ بخطوات الدخول كلها ويُستهلك مرة واحدة، ولا يقبل إلا وجهة داخلية آمنة."""

    def setUp(self):
        SeedRoles().handle()
        self.user = make_user("pn_user", "head")
        self.codes = enable_mfa(self.user)
        self.user.policy_notice_version = settings.POLICY_NOTICE_VERSION
        self.user.save()

    def password_step(self, next_url=None, password=TEST_PASSWORD):
        suffix = f"?next={quote(next_url, safe='/')}" if next_url is not None else ""
        return self.client.post("/login/" + suffix, {"username": "pn_user", "password": password})

    def totp_step(self):
        self.user.refresh_from_db()
        return self.client.post("/login/totp/", {"code": totp_now(self.user)})

    def test_destination_survives_password_and_totp_steps(self):
        self.assertRedirects(self.password_step("/engagements/"), "/login/totp/", fetch_redirect_response=False)
        self.assertRedirects(self.totp_step(), "/engagements/", fetch_redirect_response=False)

    def test_destination_survives_the_recovery_code_path(self):
        self.password_step("/findings/followup/")
        response = self.client.post("/login/recovery/", {"code": self.codes[0]})
        self.assertRedirects(response, "/findings/followup/", fetch_redirect_response=False)

    def test_destination_keeps_its_query_string(self):
        self.password_step("/engagements/?page=2")
        self.assertRedirects(self.totp_step(), "/engagements/?page=2", fetch_redirect_response=False)

    def test_without_a_destination_the_dashboard_is_used(self):
        self.password_step()
        self.assertRedirects(self.totp_step(), "/", fetch_redirect_response=False)

    def test_destination_is_used_once(self):
        self.password_step("/engagements/")
        self.totp_step()
        self.client.post("/logout/")
        self.password_step()
        self.assertRedirects(self.totp_step(), "/", fetch_redirect_response=False)

    def test_a_later_login_without_next_clears_a_stale_destination(self):
        self.password_step("/engagements/")
        self.password_step()
        self.assertRedirects(self.totp_step(), "/", fetch_redirect_response=False)

    def test_destination_is_not_remembered_when_the_password_is_wrong(self):
        self.password_step("/engagements/", password="wrong-password-1!")
        self.assertNotIn("post_login_next", self.client.session)

    def test_forced_password_change_takes_precedence_over_the_destination(self):
        self.user.must_change_password = True
        self.user.save()
        self.password_step("/engagements/")
        self.assertRedirects(self.totp_step(), "/password/force-change/", fetch_redirect_response=False)

    def test_hostile_or_unusable_destinations_are_ignored(self):
        hostile = [
            "//evil.example/x",
            "https://evil.example/x",
            "http://testserver/engagements/",
            "/\\evil.example",
            "javascript:alert(1)",
            "/login/",
            "/logout/",
            "/login/totp/",
            "/no-such-path/",
            "engagements/",
        ]
        for candidate in hostile:
            with self.subTest(candidate=candidate):
                self.client.logout()
                self.password_step(candidate)
                self.assertRedirects(self.totp_step(), "/", fetch_redirect_response=False)
                self.client.post("/logout/")

    def test_the_destination_is_not_echoed_into_the_login_page(self):
        response = self.client.get("/login/?next=/engagements/<b>x</b>")
        self.assertNotContains(response, "<b>x</b>")  # يظهر مرمَّزاً في رابط تبديل اللغة القائم فقط
        self.assertNotContains(response, 'name="next"')

    def test_destination_without_permission_still_gets_the_server_side_refusal(self):
        auditee = make_user("pn_auditee", "auditee")
        enable_mfa(auditee)
        auditee.policy_notice_version = settings.POLICY_NOTICE_VERSION
        auditee.save()
        self.client.post("/login/?next=/admin/users/", {"username": "pn_auditee", "password": TEST_PASSWORD})
        auditee.refresh_from_db()
        response = self.client.post("/login/totp/", {"code": totp_now(auditee)})
        self.assertRedirects(response, "/admin/users/", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/admin/users/").status_code, 403)


LOCK_MESSAGE = "تم تجاوز عدد المحاولات. أعد المحاولة بعد 15 دقيقة."
# م-05 (قرار س6.4): بلوغ حد TOTP عند الدخول يُنهي الحالة المعلّقة ويعيد إلى صفحة الدخول مع هذا الإعلان
LOGIN_LOCK_MESSAGE = "تم تجاوز عدد محاولات رمز المصادقة؛ أعد تسجيل الدخول بعد 15 دقيقة."


@FAST_HASHER
class TotpLockAnnouncementTests(TestCase):
    """J-D: المحاولة الثالثة نفسها تُعلن القفل ومدته (لا الرابعة)؛ المنطق والعدّادات كما هي."""

    def setUp(self):
        SeedRoles().handle()

    def wrong_attempts(self, url, count):
        return [self.client.post(url, {"code": "000000"}) for _ in range(count)]

    def test_third_wrong_totp_code_announces_the_lock_and_its_duration(self):
        user = make_user("tl_user", "auditor")
        enable_mfa(user)
        self.client.post("/login/", {"username": "tl_user", "password": TEST_PASSWORD})
        first, second = self.wrong_attempts("/login/totp/", 2)
        third = self.client.post("/login/totp/", {"code": "000000"}, follow=True)
        self.assertNotContains(first, LOGIN_LOCK_MESSAGE)
        self.assertContains(first, "المحاولات المتبقية: 2")
        self.assertNotContains(second, LOGIN_LOCK_MESSAGE)
        self.assertContains(second, "المحاولات المتبقية: 1")
        self.assertContains(third, LOGIN_LOCK_MESSAGE)
        self.assertNotContains(third, "المحاولات المتبقية")
        self.assertNotIn("pending_user_id", self.client.session)
        user.refresh_from_db()
        self.assertTrue(user.is_totp_blocked())
        self.assertEqual(user.totp_failed_count, 0)

    def test_the_lock_is_still_enforced_on_the_next_attempt(self):
        user = make_user("tl_user2", "auditor")
        enable_mfa(user)
        self.client.post("/login/", {"username": "tl_user2", "password": TEST_PASSWORD})
        self.wrong_attempts("/login/totp/", 3)
        # الحالة المعلّقة انتهت؛ بعد إعادة كلمة المرور يبقى الحظر نافذاً حتى برمز صحيح
        self.client.post("/login/", {"username": "tl_user2", "password": TEST_PASSWORD})
        fourth = self.client.post("/login/totp/", {"code": totp_now(user)}, follow=True)
        self.assertContains(fourth, LOGIN_LOCK_MESSAGE)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_third_wrong_code_during_mfa_enrolment_announces_the_lock(self):
        user = make_user("tl_setup", "auditor")
        self.client.post("/login/", {"username": "tl_setup", "password": TEST_PASSWORD})
        first, second, third = self.wrong_attempts("/mfa/setup/", 3)
        self.assertNotContains(first, LOCK_MESSAGE)
        self.assertNotContains(second, LOCK_MESSAGE)
        self.assertContains(third, LOCK_MESSAGE)
        user.refresh_from_db()
        self.assertTrue(user.is_totp_blocked())

    def test_the_announcement_is_translated(self):
        user = make_user("tl_en", "auditor")
        enable_mfa(user)
        self.client.post("/en/login/", {"username": "tl_en", "password": TEST_PASSWORD})
        self.wrong_attempts("/en/login/totp/", 2)
        third = self.client.post("/en/login/totp/", {"code": "000000"}, follow=True)
        self.assertContains(third, "Too many authentication code attempts; sign in again after 15 minutes.")
