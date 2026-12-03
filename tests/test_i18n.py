from django.test import TestCase
from django.utils import translation

from apps.accounts.forms import LoginForm
from apps.accounts.models import Division

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


class I18nTests(BaseUserTestCase):
    def test_lazy_labels_translate_in_english(self):
        with translation.override("en"):
            self.assertEqual(str(LoginForm().fields["username"].label), "Username")
            self.assertEqual(str(LoginForm().fields["password"].label), "Password")
            self.assertEqual(str(Division.FINANCIAL_AUDIT.label), "Financial Audit Division")
        with translation.override("ar"):
            self.assertEqual(str(LoginForm().fields["username"].label), "اسم المستخدم")

    def test_login_page_renders_in_both_languages(self):
        ar = self.client.get("/login/")
        self.assertContains(ar, "تسجيل الدخول")
        self.assertContains(ar, 'dir="rtl"')
        self.assertContains(ar, 'lang="ar"')
        en = self.client.get("/en/login/")
        self.assertContains(en, "Sign in")
        self.assertContains(en, "Username")
        self.assertContains(en, 'dir="ltr"')
        self.assertContains(en, 'lang="en"')
        self.assertNotContains(en, "تسجيل الدخول")

    def test_english_dashboard_and_notice(self):
        user = make_user("i18n_user")
        enable_mfa(user)
        self.client.post("/en/login/", {"username": "i18n_user", "password": TEST_PASSWORD})
        self.client.post("/en/login/totp/", {"code": totp_now(user)})
        response = self.client.get("/en/")
        self.assertContains(response, "Dashboard")
        self.assertContains(response, "Secure-use policy notice")
