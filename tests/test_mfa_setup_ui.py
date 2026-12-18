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
