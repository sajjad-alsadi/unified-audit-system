"""تشريح واحد لصفحات المصادقة (P2-ب، tasks/plan-ui-auth-forms.md §2.1): بطاقة `header` (شارة/عنوان/سطر توضيحي) + `section` (النموذج والروابط).

تغيير عرض فقط: لا منطق ولا رسائل تتغير (تحرسها اختبارات المصادقة القائمة بلا تعديل). هنا نثبت أن كل صفحات الفرع تشترك في الهيكل
`layouts/auth.html`، وأن صفحات البوابة (التفعيل والتغيير الإلزامي) لم تعد تعرض قائمة التنقل لمن لا يملك غير هاتين الصفحتين.
"""
import re
from pathlib import Path

from django.contrib.auth.models import AnonymousUser
from django.template import engines
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse

from apps.accounts.models import UserSession
from tests.base import BaseUserTestCase, TEST_PASSWORD, enable_mfa, make_user
from tests.ui import lint

ROOT = Path(__file__).resolve().parents[2]
CSS = (ROOT / "static/css/app.css").read_text(encoding="utf-8")
AUTH_PAGES = ("login", "login_totp", "login_recovery", "forgot", "reset", "reset_invalid", "mfa_setup", "recovery_codes", "force_change")


def render_layout(body=""):
    source = '{% extends "layouts/auth.html" %}{% block auth_title %}عنوان تجريبي{% endblock %}' + body
    request = RequestFactory().get("/")
    request.user = AnonymousUser()
    return engines["django"].from_string(source).render({}, request)


class AuthLintRuleTests(SimpleTestCase):
    def test_page_not_on_the_auth_layout_is_reported(self):
        self.assertEqual(lint.auth_page_off_auth_layout('{% extends "base_auth.html" %}\n'), [1])
        self.assertEqual(lint.auth_page_off_auth_layout('{% extends "base.html" %}{% load i18n %}'), [1])

    def test_page_on_the_auth_layout_is_clean(self):
        self.assertEqual(lint.auth_page_off_auth_layout('{% extends "layouts/auth.html" %}'), [])

    def test_every_auth_page_extends_the_auth_layout(self):
        for name in AUTH_PAGES:
            text = (ROOT / f"templates/accounts/{name}.html").read_text(encoding="utf-8")
            self.assertEqual(lint.auth_page_off_auth_layout(text), [], name)


class AuthLayoutContractTests(SimpleTestCase):
    def test_renders_one_h1_inside_a_card_with_header_and_section(self):
        html = render_layout()
        self.assertEqual(len(re.findall(r"<h1\b", html)), 1)
        card = re.search(r'<div class="card">\s*<header>(.*?)</header>\s*<section>(.*?)</section>\s*</div>', html, re.S)
        self.assertIsNotNone(card, "بطاقة header + section")
        self.assertRegex(card.group(1), r"<h1[^>]*>\s*عنوان تجريبي\s*</h1>")

    def test_unfilled_slots_are_empty_elements_hidden_by_css(self):
        html = render_layout()
        for cls in ("uas-auth__eyebrow", "uas-auth__lead", "uas-links"):
            self.assertRegex(html, r'class="%s"[^>]*></(?:p|div)>' % cls, cls)
        self.assertRegex(CSS, r":is\(\.uas-auth__eyebrow,\.uas-auth__lead,\.uas-links\):empty\{display:none\}")

    def test_slots_render_in_order(self):
        html = render_layout(
            "{% block auth_eyebrow %}EYEBROW{% endblock %}{% block auth_lead %}LEAD{% endblock %}"
            "{% block auth_body %}BODY{% endblock %}{% block auth_links %}LINKS{% endblock %}"
        )
        self.assertTrue(html.index("EYEBROW") < html.index("عنوان تجريبي") < html.index("LEAD") < html.index("BODY") < html.index("LINKS"))


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class AuthPagesRenderOnTheLayoutTests(BaseUserTestCase):
    """كل صفحة تُعرض فعلاً بالتشريح الواحد داخل إطار الدخول، بلا هيكل التطبيق."""

    def assertAuthCard(self, response, status=200):
        self.assertEqual(response.status_code, status)
        html = response.content.decode()
        self.assertIn('class="uas-auth__box"', html)
        self.assertEqual(len(re.findall(r"<h1\b", html)), 1)
        self.assertRegex(html, r'(?s)<div class="card">\s*<header>.*?</header>\s*<section>', msg="بطاقة header + section")
        self.assertNotIn("uas-nav", html, "إطار الدخول لا قائمة تنقل فيه")

    def pending(self, user):
        session = self.client.session
        session["pending_user_id"] = str(user.id)
        session.save()

    def test_login_forgot_and_invalid_reset_pages(self):
        self.assertAuthCard(self.client.get(reverse("accounts:login")))
        self.assertAuthCard(self.client.get(reverse("accounts:forgot_password")))
        self.assertAuthCard(self.client.get("/password/reset/invalid-token/"), status=400)

    def test_totp_and_recovery_login_pages_for_a_pending_user(self):
        user = make_user("authcard1", "auditor")
        enable_mfa(user)
        self.pending(user)
        self.assertAuthCard(self.client.get(reverse("accounts:login_totp")))
        self.assertAuthCard(self.client.get(reverse("accounts:login_recovery")))

    def test_mfa_setup_for_a_pending_user_is_on_the_auth_frame(self):
        self.pending(make_user("authcard2", "auditor"))
        response = self.client.get(reverse("accounts:mfa_setup"))
        self.assertAuthCard(response)
        self.assertContains(response, "data:image/svg+xml")  # QR كما هو

    def test_forced_password_change_is_on_the_auth_frame(self):
        user = make_user("authcard3", "auditor", must_change_password=True)
        enable_mfa(user)
        self.client.force_login(user)
        UserSession.objects.create(session_key=self.client.session.session_key, user=user, ip_address="127.0.0.1")
        self.assertAuthCard(self.client.get(reverse("accounts:force_change_password")))

    def test_recovery_codes_page_is_on_the_auth_frame(self):
        user = make_user("authcard4", "auditor")
        enable_mfa(user)
        self.client.force_login(user)
        UserSession.objects.create(session_key=self.client.session.session_key, user=user, ip_address="127.0.0.1")
        self.assertAuthCard(self.client.get(reverse("accounts:mfa_recovery_codes")))


class RecoveryCodesSpacingTests(SimpleTestCase):
    """القائمة والأزرار لا تلتصق بالتنبيه والرموز (ظهر في معاينة المالك للقطات P2)."""

    def test_codes_list_has_block_spacing_from_the_scale(self):
        self.assertRegex(CSS, r"\.codes\{[^}]*margin-block:var\(--space-4\)")


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ForceChangeActionsTests(BaseUserTestCase):
    """«تغيير» (رئيسي) أولاً ثم «تسجيل الخروج» (ثانوي) في صف واحد، لا زران مرصوصان في سطرين."""

    def test_submit_then_logout_in_one_actions_row(self):
        user = make_user("authcard5", "auditor", must_change_password=True)
        enable_mfa(user)
        self.client.force_login(user)
        UserSession.objects.create(session_key=self.client.session.session_key, user=user, ip_address="127.0.0.1")
        html = self.client.get(reverse("accounts:force_change_password")).content.decode()
        row = re.search(r'(?s)<div class="uas-actions">(.*?)</div>', html)
        self.assertIsNotNone(row, "صف أزرار واحد")
        self.assertLess(row.group(1).index('data-variant="primary"'), row.group(1).index('data-variant="outline"'))
        self.assertIn('form="uas-logout-form"', row.group(1))
        form = re.search(r'(?s)<form[^>]*id="uas-logout-form"[^>]*>', html)
        self.assertIsNotNone(form)
        self.assertIn(reverse("accounts:logout"), form.group(0))
        self.assertIn("csrfmiddlewaretoken", html[form.end():form.end() + 400])
