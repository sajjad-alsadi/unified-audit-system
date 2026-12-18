"""رحلة J-E (P2-ج): تفعيل المصادقة الثنائية من أول دخول حتى المتابعة إلى اللوحة، في المتصفح الحقيقي.

الخطوتان واضحتان، ومفتاح الإعداد يُنسخ بدقة، والرمز بمربعات OTP نفسها، ورموز الاسترداد تُنسخ وتُطبع، ولا تُتابع إلا بعد «حفظتها».
تحسين تدريجي فوق صفحات صالحة بلا JS؛ المنطق الأمني (حدود المحاولات والرمز لمرة واحدة) تحرسه اختبارات MFA القائمة.
"""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, override_settings

from tests.base import make_user, totp_now
from tests.ui.browser.harness import BrowserTestCase

FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])


@FAST_HASHER
class MfaEnrollmentJourneyTests(BrowserTestCase):
    def setUp(self):
        self.user = make_user("journeye1", "auditor")
        client = Client()
        session = client.session
        session["pending_user_id"] = str(self.user.id)  # كما بعد نجاح كلمة المرور وقبل التفعيل
        session.save()
        cookie = {"name": settings.SESSION_COOKIE_NAME, "value": session.session_key, "url": self.live_server_url}
        self.ctx = self.new_context(width=1100, height=900, locale="ar", dark=False, cookies=[cookie])
        self.ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=self.live_server_url)
        self.page = self.ctx.new_page()
        self.external = []
        self.page.on("request", lambda r: self.external.append(r.url) if not r.url.startswith(self.live_server_url) and not r.url.startswith("data:") else None)
        self.page.goto(f"{self.live_server_url}/mfa/setup/", wait_until="networkidle")

    def secret(self):
        return get_user_model().objects.get(pk=self.user.pk).mfa_secret_plaintext

    def test_two_labelled_steps_with_qr_and_setup_key(self):
        titles = self.page.locator(".uas-step__title").all_inner_texts()
        self.assertEqual(len(titles), 2)
        self.assertIn("الخطوة 1 من 2", titles[0])
        self.assertIn("الخطوة 2 من 2", titles[1])
        self.assertEqual(self.page.locator(".qr img").count(), 1)
        shown = self.page.locator("#uas-setup-key").inner_text()
        self.assertEqual(shown.replace(" ", ""), self.secret().upper())
        self.assertEqual(self.page.locator("#uas-setup-key").get_attribute("dir"), "ltr")

    def test_the_second_step_uses_the_otp_boxes_like_the_login_page(self):
        self.assertEqual(self.page.locator("[data-otp-box]").count(), 6)
        self.assertEqual(self.page.locator("input[name=code]").first.get_attribute("type"), "hidden")

    def test_copy_key_puts_the_exact_secret_on_the_clipboard(self):
        self.page.click("[data-copy='#uas-setup-key']")
        self.page.wait_for_function("document.querySelector('[data-copy-status]').textContent.length > 0")
        self.assertEqual(self.page.evaluate("navigator.clipboard.readText()"), self.secret().upper())

    def test_full_enrollment_then_copy_print_and_acknowledge_before_continuing(self):
        self.page.locator("[data-otp-box]").first.click()
        self.page.keyboard.type(totp_now(get_user_model().objects.get(pk=self.user.pk)))
        try:
            self.page.wait_for_selector("#uas-codes", timeout=2500)
        except Exception:
            self.page.click("button[type=submit]")
            self.page.wait_for_selector("#uas-codes", timeout=8000)
        codes = self.page.locator("#uas-codes li").all_inner_texts()
        self.assertEqual(len(codes), settings.RECOVERY_CODES_COUNT)
        self.page.click("[data-copy='#uas-codes']")
        self.page.wait_for_function("document.querySelector('[data-copy-status]').textContent.length > 0")
        self.assertEqual(self.page.evaluate("navigator.clipboard.readText()"), "\n".join(c.strip() for c in codes))
        self.page.evaluate("window.__printed = 0; window.print = () => { window.__printed += 1; }; null")  # null: لئلا يستدعي Playwright الدالة المُسنَدة
        self.page.click("[data-print]")
        self.assertEqual(self.page.evaluate("window.__printed"), 1)
        go = self.page.locator("[data-ack-target]")
        self.assertEqual(go.get_attribute("aria-disabled"), "true")
        go.click(force=True)
        self.assertIn("/mfa/setup/", self.page.url, "المتابعة ممنوعة قبل الإقرار")
        self.page.check(".uas-ack input[type=checkbox]")
        self.assertEqual(go.get_attribute("aria-disabled"), "false")
        go.click()
        self.page.wait_for_load_state("networkidle")
        self.assertNotIn("/mfa/setup/", self.page.url)
        self.assertEqual(self.external, [], "لا طلبات خارجية في الرحلة كلها")
