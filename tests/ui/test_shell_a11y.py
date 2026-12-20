"""إمكانية الوصول في صدفة الواجهة (الختامي P4، tasks/plan-ui-page-migration.md §2).

كشفتهما المصفوفة G4 بقاعدتي axe من درجة «serious» على كل صفحة مسجَّلة الدخول:
- `label-content-name-mismatch` (WCAG 2.5.3): رابط الجرس اسمه «التنبيهات» بينما يُظهر عدداً مرئياً لا يتضمنه الاسم.
- `link-name` (WCAG 2.4.4): رابط اللغة يُخفى نصه على الجوال بـ`display:none` فيبقى بلا اسم.
"""
import re

from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import User
from apps.notifications.models import Notification

from tests.base import TEST_PASSWORD, enable_mfa, make_user, totp_now


class ShellAccessibleNamesTests(TestCase):
    def setUp(self):
        self.user = make_user("shell_a11y", role_code="auditor")
        for index in range(3):  # ثلاثة تنبيهات مميَّزة بالهدف (التنبيه المكرَّر للهدف نفسه ممنوع في قاعدة البيانات الآن)
            Notification.objects.create(recipient=self.user, event_code="response_started", target_type="finding", target_id=str(index))

    def _page(self, lang_prefix=""):
        self.client.post(reverse("accounts:login"), {"username": "shell_a11y", "password": TEST_PASSWORD})
        user = User.objects.get(username="shell_a11y")
        if not user.mfa_enabled:
            enable_mfa(user)
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})
        return self.client.get(f"{lang_prefix}{reverse('accounts:profile')}").content.decode()

    def test_bell_accessible_name_contains_the_visible_unread_count(self):
        html = self._page()
        bell = re.search(r'<a class="uas-topbar__btn" href="[^"]*notifications/"[^>]*>', html).group(0)
        visible = re.search(r'<span class="uas-topbar__count">(\d+)</span>', html).group(1)
        self.assertEqual(visible, "3")
        label = re.search(r'aria-label="([^"]*)"', bell).group(1)
        self.assertIn(visible, label.split(), "الاسم المتاح يجب أن يتضمن العدد المرئي (WCAG 2.5.3)")

    def test_language_link_has_a_name_that_survives_hiding_its_text_on_mobile(self):
        for prefix, text in (("", "English"), ("/en", "العربية")):
            with self.subTest(prefix=prefix):
                html = self._page(prefix)
                link = re.search(r'<a class="uas-topbar__btn" id="uas-lang"[^>]*>', html).group(0)
                label = re.search(r'aria-label="([^"]*)"', link)
                self.assertIsNotNone(label, "رابط اللغة بلا aria-label")
                self.assertEqual(label.group(1), text, "الاسم المتاح يطابق النص المرئي (WCAG 2.5.3)")
