"""حاجز G5: رحلة المستخدم من الدخول إلى الخروج (tasks/plan-ui-reimagine.md §1.2).

العيوب المؤكدة (J-A..J-D) مُعلَّمة `expectedFailure` بمرجع الشريحة التي تصلحها: حين تُصلَح يصير
الاختبار «نجاحاً غير متوقع» فتفشل الحزمة حتى يُزال التعليم، فلا يبقى عيب مُصلَح بلا حارس.
"""
import unittest
from datetime import timedelta

from django.conf import settings
from django.test import override_settings
from django.utils import timezone

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import UserSession
from tests.base import enable_mfa, make_user, totp_now, TEST_PASSWORD
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie

FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])


def account(username, role="auditor", *, mfa=True, acknowledged=True, must_change=False):
    user = make_user(username, role)
    if mfa:
        enable_mfa(user)
    user.policy_notice_version = settings.POLICY_NOTICE_VERSION if acknowledged else ""
    user.must_change_password = must_change
    user.save()
    user.refresh_from_db()
    return user


@FAST_HASHER
class JourneyTests(BrowserTestCase):
    def setUp(self):
        SeedRoles().handle()

    # أدوات
    def url(self, path):
        return self.live_server_url + path

    def password_login(self, page, username, password=TEST_PASSWORD):
        page.goto(self.url("/login/"))
        page.fill("input[name=username]", username)
        page.fill("input[name=password]", password)
        with page.expect_navigation():
            page.click("button[type=submit]")

    def submit_code(self, page, code):
        with page.expect_navigation():
            page.evaluate("c => { const i = document.querySelector('input[name=code]'); i.value = c; i.form.submit(); }", code)

    def alert_text(self, page):
        return (page.locator("[role=alert]").first.inner_text() if page.locator("[role=alert]").count() else "").strip()

    def logged_in_page(self, user, **kw):
        return self.new_page(cookies=[session_cookie(user, self.live_server_url)], **kw)

    # J1
    def test_anonymous_visit_redirects_to_login_with_next(self):
        page = self.new_page()
        page.goto(self.url("/engagements/"))
        self.assertIn("/login/", page.url)
        self.assertIn("next=/engagements/", page.url)

    # J2
    def test_wrong_password_message_does_not_reveal_account_existence(self):
        account("known1")
        page = self.new_page()
        self.password_login(page, "known1", "Wrong!Passphrase#1")
        existing = self.alert_text(page)
        focused = page.evaluate("document.activeElement.matches('[role=alert], [data-focus-error]')")
        self.password_login(page, "nobody_here", "Wrong!Passphrase#1")
        missing = self.alert_text(page)
        self.assertTrue(existing)
        self.assertEqual(existing, missing, "رسالة الفشل تكشف وجود الحساب")
        self.assertTrue(focused, "التركيز لا ينتقل إلى رسالة الخطأ")

    # J3
    def test_totp_wrong_codes_count_down_and_lock_blocks_correct_code(self):
        user = account("totp1")
        page = self.new_page()
        self.password_login(page, "totp1")
        self.assertIn("/login/totp/", page.url)
        self.submit_code(page, "000000")
        self.assertIn("المحاولات المتبقية: 2", page.inner_text("body"))
        self.submit_code(page, "000000")
        self.assertIn("المحاولات المتبقية: 1", page.inner_text("body"))
        self.submit_code(page, "000000")
        self.submit_code(page, totp_now(user))
        self.assertIn("/login/totp/", page.url, "الرمز الصحيح قُبل أثناء القفل")
        self.assertIn("15 دقيقة", page.inner_text("body"))

    @unittest.expectedFailure  # J-D: الرسالة في المحاولة الثالثة لا تقول إنه قُفل؛ تُصلَح في P0-د
    def test_third_wrong_code_announces_the_lock(self):
        account("totp2")
        page = self.new_page()
        self.password_login(page, "totp2")
        for _ in range(3):
            self.submit_code(page, "000000")
        self.assertIn("15 دقيقة", page.inner_text("body"))

    # J4
    def test_new_user_goes_through_mfa_setup_and_sees_recovery_codes(self):
        user = account("fresh1", mfa=False, acknowledged=False, must_change=True)
        page = self.new_page()
        self.password_login(page, "fresh1")
        self.assertIn("/mfa/setup/", page.url)
        user.refresh_from_db()
        self.submit_code(page, totp_now(user))
        self.assertIn("رموز الاسترداد", page.inner_text("body"))

    # J5
    def test_policy_notice_is_shown_until_acknowledged(self):
        user = account("policy1", acknowledged=False)
        page = self.logged_in_page(user)
        page.goto(self.url("/"))
        button = page.get_by_role("button", name="أقر بالاطلاع")
        self.assertEqual(button.count(), 1)
        with page.expect_navigation():
            button.click()
        self.assertEqual(page.get_by_role("button", name="أقر بالاطلاع").count(), 0)
        user.refresh_from_db()
        self.assertEqual(user.policy_notice_version, settings.POLICY_NOTICE_VERSION)

    # J6
    def test_language_switch_persists_across_navigation(self):
        user = account("lang1", "head")
        page = self.logged_in_page(user)
        page.goto(self.url("/"))
        page.click(".uas-topbar__btn[lang='en']")
        page.wait_for_load_state("networkidle")
        self.assertIn("/en/", page.url)
        page.click(".uas-nav__link[href*='notifications']")
        page.wait_for_load_state("networkidle")
        self.assertIn("/en/notifications/", page.url)
        self.assertEqual(page.evaluate("document.documentElement.dir + '/' + document.documentElement.lang"), "ltr/en")

    # J7
    def test_theme_choice_survives_reload(self):
        user = account("theme1", "head")
        page = self.new_context(cookies=[session_cookie(user, self.live_server_url)], pin_theme=False).new_page()
        page.goto(self.url("/"))
        before = page.evaluate("document.documentElement.getAttribute('data-theme-state')")
        page.click("#theme-toggle")
        after = page.evaluate("document.documentElement.getAttribute('data-theme-state')")
        self.assertNotEqual(before, after, "زر المظهر لم يغيّر الحالة")
        page.reload()
        self.assertEqual(page.evaluate("document.documentElement.getAttribute('data-theme-state')"), after)

    # J8 (J-A)
    @unittest.expectedFailure  # J-A حرج: تنبيه الخمول خارج الشاشة في RTL؛ يُصلَح في P0-ج
    def test_idle_warning_is_visible_inside_the_viewport(self):
        user = account("idle1", "head")
        page = self.new_page(cookies=[session_cookie(user, self.live_server_url)])
        page.clock.install()
        page.goto(self.url("/"))
        page.clock.fast_forward((13 * 60 + 16) * 1000)  # بعد عتبة التحذير (حد الخمول 15 دقيقة)
        page.wait_for_timeout(200)
        box = page.locator("#uas-session-banner").bounding_box()
        self.assertIsNotNone(box)
        self.assertGreaterEqual(box["x"], -1)
        self.assertLessEqual(box["x"] + box["width"], 1441)

    # J9
    def test_server_side_idle_expiry_redirects_to_login(self):
        user = account("idle2", "head")
        page = self.logged_in_page(user)
        UserSession.objects.filter(user=user).update(last_seen_at=timezone.now() - timedelta(minutes=settings.IDLE_SESSION_MINUTES + 1))
        page.goto(self.url("/engagements/"))
        self.assertIn("/login/", page.url)

    @unittest.expectedFailure  # J-B2: وسيط الجلسة يعيد إلى /login/ بلا next فيفقد المستخدم وجهته؛ يُصلَح في P0-د
    def test_idle_expiry_preserves_destination(self):
        user = account("idle4", "head")
        page = self.logged_in_page(user)
        UserSession.objects.filter(user=user).update(last_seen_at=timezone.now() - timedelta(minutes=settings.IDLE_SESSION_MINUTES + 1))
        page.goto(self.url("/engagements/"))
        self.assertIn("next=/engagements/", page.url)

    @unittest.expectedFailure  # J-B: لا رسالة تشرح سبب الهبوط على الدخول؛ تُصلَح في P0-د
    def test_idle_expiry_explains_why(self):
        user = account("idle3", "head")
        page = self.logged_in_page(user)
        UserSession.objects.filter(user=user).update(last_seen_at=timezone.now() - timedelta(minutes=settings.IDLE_SESSION_MINUTES + 1))
        page.goto(self.url("/engagements/"))
        self.assertIn("الخمول", page.inner_text("body"))

    # J10
    def test_logout_returns_to_login_and_back_button_shows_no_data(self):
        user = account("out1", "head")
        page = self.logged_in_page(user)
        page.goto(self.url("/findings/followup/"))
        with page.expect_navigation():
            page.click("form[action*='logout'] button")
        self.assertIn("/login/", page.url)
        page.go_back()
        page.wait_for_load_state("networkidle")
        self.assertIn("/login/", page.url, "زر الرجوع بعد الخروج يعرض صفحة محمية")

    @unittest.expectedFailure  # J-B: لا رسالة «تم تسجيل الخروج»؛ تُصلَح في P0-د
    def test_logout_confirms_to_the_user(self):
        user = account("out2", "head")
        page = self.logged_in_page(user)
        page.goto(self.url("/"))
        with page.expect_navigation():
            page.click("form[action*='logout'] button")
        messages = page.locator(".uas-toast, [role=status]")
        self.assertGreater(messages.count(), 0, "لا رسالة تؤكد الخروج للمستخدم")
        self.assertIn("خروج", messages.first.inner_text())

    # J11
    def test_post_without_csrf_returns_designed_403_page(self):
        user = account("csrf1", "head")
        context = self.new_context(cookies=[session_cookie(user, self.live_server_url)])
        response = context.request.post(self.url("/logout/"))
        self.assertEqual(response.status, 403)
        self.assertIn("<html", response.text().lower())
