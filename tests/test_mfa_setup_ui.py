"""صفحة تفعيل المصادقة بخطوتين (P2-ج، tasks/plan-ui-auth-forms.md §2.1): مفتاح الإعداد النصي بجانب QR ومربعات OTP نفسها.

تغيير عرض: المفتاح النصي هو السر نفسه المشفَّر في QR (لا سر جديد) ويُعرض لصاحب الجلسة المعلَّقة وحده في صفحة `no-store`،
ولا يغيّر شيء منطق التحقق أو حدوده (تحرسه test_mfa_setup_view وtest_mfa_totp بلا تعديل).
"""
import re
from pathlib import Path

from django.test import SimpleTestCase
from django.urls import reverse

from apps.accounts import totp as totp_service
from apps.auditlog.models import AuditEvent
from tests.base import BaseUserTestCase, make_user

ROOT = Path(__file__).resolve().parents[1]


class FormatSetupKeyTests(SimpleTestCase):
    def test_groups_of_four_uppercase_separated_by_spaces(self):
        self.assertEqual(totp_service.format_setup_key("jbswy3dpehpk3pxp"), "JBSW Y3DP EHPK 3PXP")

    def test_short_or_odd_lengths_keep_all_characters(self):
        self.assertEqual(totp_service.format_setup_key("ABCDEF"), "ABCD EF")
        self.assertEqual(totp_service.format_setup_key(""), "")

    def test_the_key_round_trips_to_the_secret(self):
        secret = totp_service.generate_secret()
        self.assertEqual(totp_service.format_setup_key(secret).replace(" ", ""), secret.upper())


class MfaSetupPageTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user("setupkey1", "auditor")
        session = self.client.session
        session["pending_user_id"] = str(self.user.id)
        session.save()

    def secret_key(self):
        self.user.refresh_from_db()
        return totp_service.format_setup_key(self.user.mfa_secret_plaintext)

    def test_page_shows_the_setup_key_next_to_the_qr(self):
        response = self.client.get(reverse("accounts:mfa_setup"))
        self.assertContains(response, "data:image/svg+xml")
        key = self.secret_key()
        self.assertContains(response, f'<code class="uas-setupkey__value" dir="ltr" id="uas-setup-key">{key}</code>', html=False)
        self.assertEqual(response.content.decode().count(key), 1, "المفتاح يظهر مرة واحدة")

    def test_the_key_is_still_shown_when_a_wrong_code_re_renders_the_page(self):
        self.client.get(reverse("accounts:mfa_setup"))
        response = self.client.post(reverse("accounts:mfa_setup"), {"code": "000000"})
        self.assertContains(response, self.secret_key())

    def test_page_is_never_cached(self):
        response = self.client.get(reverse("accounts:mfa_setup"))
        self.assertIn("no-store", response["Cache-Control"])

    def test_the_secret_never_reaches_the_audit_log(self):
        self.client.get(reverse("accounts:mfa_setup"))
        self.client.post(reverse("accounts:mfa_setup"), {"code": "000000"})
        self.user.refresh_from_db()
        raw = self.user.mfa_secret_plaintext
        for event in AuditEvent.objects.all():
            self.assertNotIn(raw, str(event.details or ""))

    def test_an_enrolled_user_does_not_get_the_key(self):
        from tests.base import enable_mfa

        enable_mfa(self.user)
        response = self.client.get(reverse("accounts:mfa_setup"))
        self.assertEqual(response.status_code, 302)

    def test_two_steps_use_the_shared_otp_component_not_a_plain_code_field(self):
        html = self.client.get(reverse("accounts:mfa_setup")).content.decode()
        self.assertEqual(len(re.findall(r"data-otp-box", html)), 6)
        self.assertIn("الخطوة 1 من 2", html)
        self.assertIn("الخطوة 2 من 2", html)


class OtpComponentSharedTests(SimpleTestCase):
    def test_login_totp_and_mfa_setup_include_the_same_otp_component(self):
        for name in ("login_totp", "mfa_setup"):
            text = (ROOT / f"templates/accounts/{name}.html").read_text(encoding="utf-8")
            self.assertIn("components/otp_input.html", text, name)
            self.assertNotIn("data-otp-box", text, f"{name}: المربعات من المكوّن لا مكرّرة")


class AuthenticatedEnrollmentShowsCodesTests(BaseUserTestCase):
    """تفعيل المصادقة من جلسة مصادَقة يعرض الرموز مباشرة كالمسار المعلَّق (قرار المالك، الخيار أ)،
    بدل تحويل إلى صفحة كلمة المرور تُخفيها وتُولِّد غيرها (ظهر في فحص P2-ج)."""

    def setUp(self):
        super().setUp()
        from apps.accounts.models import UserSession

        self.user = make_user("authenroll1", "auditor")
        self.client.force_login(self.user)
        UserSession.objects.create(session_key=self.client.session.session_key, user=self.user, ip_address="127.0.0.1")
        self.session_key = self.client.session.session_key
        self.client.get(reverse("accounts:mfa_setup"))
        self.user.refresh_from_db()

    def enroll(self):
        from tests.base import totp_now

        return self.client.post(reverse("accounts:mfa_setup"), {"code": totp_now(self.user)})

    def shown_codes(self, response):
        return re.findall(r"<li><code>([^<]+)</code></li>", response.content.decode())

    def test_codes_are_shown_in_the_same_response_not_redirected(self):
        response = self.enroll()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.shown_codes(response)), 8)
        self.assertTemplateUsed(response, "accounts/recovery_codes.html")

    def test_the_shown_codes_are_the_stored_ones(self):
        from apps.accounts.models import RecoveryCode

        shown = self.shown_codes(self.enroll())
        rows = list(RecoveryCode.objects.filter(user=self.user))
        self.assertEqual(len(shown), 8, "الرموز تُعرض في الاستجابة نفسها")
        self.assertEqual(len(rows), 8)
        for code in shown:
            self.assertTrue(any(row.check_and_consume(code) for row in rows), code)

    def test_the_audit_log_records_one_generation_the_user_actually_saw(self):
        self.enroll()
        self.assertEqual(AuditEvent.objects.filter(event_code="recovery_codes_generated").count(), 1)
        self.assertInAuditLog("mfa_enrolled", username="authenroll1")

    def test_the_session_is_kept_and_the_page_is_never_cached(self):
        response = self.enroll()
        self.assertEqual(self.client.session.session_key, self.session_key, "لا جلسة جديدة: المستخدم مسجَّل دخوله أصلاً")
        self.assertIn("no-store", response["Cache-Control"])

    def test_the_regeneration_page_is_still_password_gated(self):
        self.enroll()
        page = self.client.get(reverse("accounts:mfa_recovery_codes"))
        self.assertContains(page, 'name="current_password"')
        self.assertNotContains(page, 'id="uas-codes"')
