"""زر إظهار كلمة المرور في كل الحقول عبر مكوّن `field` (tasks/plan-password-field-ux.md §3، قرار المالك §8.1).

ساكن: الغلاف `.uas-pw` والزر `data-pw-toggle` يأتيان من مقتطف واحد `components/password_toggle.html` لكل حقل `PasswordInput`
ولا يظهران لحقل نص؛ وحقل كلمة المرور اليدوي في رموز الاسترداد يستخدم المقتطف نفسه.
"""
import re

from django import forms
from django.core import mail
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.urls import reverse

from apps.accounts.forms import PasswordChangeForm
from apps.accounts.models import User
from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from tests.base import BaseUserTestCase
from tests.base import TEST_PASSWORD
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


class _Demo(forms.Form):
    secret = forms.CharField(label="s", widget=forms.PasswordInput)
    name = forms.CharField(label="n")


class FieldComponentTests(SimpleTestCase):
    def _render(self, name):
        form = _Demo()
        return render_to_string("components/field.html", {"field": form[name]})

    def test_password_widget_gets_wrapper_and_one_toggle(self):
        html = self._render("secret")
        self.assertEqual(html.count('class="uas-pw"'), 1)
        self.assertEqual(html.count("data-pw-toggle"), 1)
        self.assertRegex(html, r'<div class="uas-pw"><input[^>]*type="password"[^>]*>\s*<button type="button" class="uas-pw-toggle"')
        self.assertIn('aria-pressed="false"', html)
        self.assertIn("data-label-show=", html)
        self.assertIn("data-label-hide=", html)

    def test_text_widget_has_no_toggle(self):
        html = self._render("name")
        self.assertNotIn("uas-pw", html)
        self.assertNotIn("data-pw-toggle", html)

    def test_toggle_markup_comes_from_a_single_component(self):
        self.assertIn("components/password_toggle.html", open("templates/components/field.html", encoding="utf-8").read())
        self.assertIn("data-pw-toggle", render_to_string("components/password_toggle.html"))


class PagesWithPasswordFieldsTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.user = make_user("chief", "head")

    def _login(self):
        self.client.post(reverse("accounts:login"), {"username": "chief", "password": TEST_PASSWORD})
        if not self.user.mfa_enabled:
            enable_mfa(self.user)
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(self.user)})

    def _assert_every_password_input_has_a_toggle(self, html):
        inputs = re.findall(r'<input[^>]*type="password"[^>]*>', html)
        self.assertGreaterEqual(len(inputs), 1)
        self.assertEqual(html.count("data-pw-toggle"), len(inputs), "كل حقل كلمة مرور يلزمه زر واحد")
        for tag in inputs:
            self.assertRegex(html, r'<div class="uas-pw">\s*' + re.escape(tag))

    def test_password_change_page_has_a_toggle_on_each_field(self):
        self._login()
        html = self.client.get(reverse("accounts:password_change")).content.decode()
        self.assertEqual(len(re.findall(r'type="password"', html)), len(PasswordChangeForm().fields))
        self._assert_every_password_input_has_a_toggle(html)

    def test_recovery_codes_password_prompt_has_a_toggle(self):
        self._login()
        html = self.client.get(reverse("accounts:mfa_recovery_codes")).content.decode()
        self._assert_every_password_input_has_a_toggle(html)


class AuthPagesMatchTextTests(BaseUserTestCase):
    """ملاحظة Codex على PR #142: صفحتا إعادة الضبط والتغيير الإلزامي ترثان `base_auth.html` لا `base.html`، فيجب أن تحملا نصّي التطابق أيضاً
    وإلا يُنشأ مؤشر التطابق بنص فارغ (لا تغذية راجعة ولا إعلان لقارئ الشاشة)."""

    def _assert_match_texts(self, html, same, diff):
        self.assertIn(f'data-pw-match="{same}"', html)
        self.assertIn(f'data-pw-mismatch="{diff}"', html)

    def _reset_page(self, prefix=""):
        if not User.objects.filter(username="reset_user").exists():
            make_user("reset_user")
        self.client.post(reverse("accounts:forgot_password"), {"username": "reset_user"})
        token = re.search(r"/password/reset/([^/\s]+)/", mail.outbox[-1].body).group(1)
        path = reverse("accounts:password_reset", args=[token])
        return self.client.get(prefix + path if prefix else path)

    def test_reset_page_has_match_texts_in_arabic_and_english(self):
        self._assert_match_texts(self._reset_page().content.decode(), "متطابقة", "غير متطابقة")
        self._assert_match_texts(self._reset_page("/en").content.decode(), "Match", "Do not match")

    def test_force_change_page_has_match_texts_in_arabic_and_english(self):
        user = make_user("fresh_user")
        user.must_change_password = True
        user.save(update_fields=["must_change_password"])
        enable_mfa(user)
        self.client.post(reverse("accounts:login"), {"username": "fresh_user", "password": TEST_PASSWORD})
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})
        for path, same, diff in (("/password/force-change/", "متطابقة", "غير متطابقة"), ("/en/password/force-change/", "Match", "Do not match")):
            with self.subTest(path=path):
                html = self.client.get(path).content.decode()
                self.assertIn('name="new_password2"', html, "الصفحة لم تُعرض (إعادة توجيه؟)")
                self._assert_match_texts(html, same, diff)
