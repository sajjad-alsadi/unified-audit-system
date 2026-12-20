"""زر إظهار كلمة المرور في كل الحقول عبر مكوّن `field` (tasks/plan-password-field-ux.md §3، قرار المالك §8.1).

ساكن: الغلاف `.uas-pw` والزر `data-pw-toggle` يأتيان من مقتطف واحد `components/password_toggle.html` لكل حقل `PasswordInput`
ولا يظهران لحقل نص؛ وحقل كلمة المرور اليدوي في رموز الاسترداد يستخدم المقتطف نفسه.
"""
import re

from django import forms
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.urls import reverse

from apps.accounts.forms import PasswordChangeForm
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
