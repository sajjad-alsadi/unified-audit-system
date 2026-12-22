"""بروتوكول النوافذ على الخادم: تحويل واحد لا يستهلك الرسالة، ورفض داخل النافذة، والصفحة الكاملة كما هي."""
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from tests.base import TEST_PASSWORD, BaseUserTestCase, enable_mfa, make_user, totp_now
from tests.ui.fixtures import build_demo_dataset

EDITOR = {"HTTP_X_UAS_EDITOR": "1"}


class EditorRequestTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()

    def login(self, role):
        user = make_user(f"{role}9", role)
        enable_mfa(user)
        self.client.post(reverse("accounts:login"), {"username": user.username, "password": TEST_PASSWORD})
        self.client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})

    def test_view_dialogs_keep_the_server_permission(self):
        self.login("auditee")
        for name, args in (("auditlog:object_history", ["Finding", "1"]), ("reports:report_create", []), ("txn_analysis:import_create", [])):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name, args=args), **EDITOR).status_code, 403)

    def test_rejection_is_inside_the_dialog_or_a_message_on_the_page(self):
        self.login("head")
        url = reverse("txn_analysis:import_create")
        response = self.client.post(url, {}, **EDITOR)
        self.assertIn("error", response.json())
        self.assertFalse(list(get_messages(response.wsgi_request)))
        self.assertRedirects(self.client.post(url, {}), url)

    def test_unexpected_error_text_never_reaches_the_user(self):
        """ملف csv بترميز Windows-1256: رسالة مفهومة لا نص UnicodeDecodeError."""
        self.login("head")
        engagement = build_demo_dataset().engagements[0]
        file = SimpleUploadedFile("c.csv", "معرّف\nفاتورة-1\n".encode("cp1256", "ignore"), "text/csv")
        response = self.client.post(reverse("sampling:run_create", args=[engagement.pk]), {
            "method": "judgmental", "community_file": file, "population_source": "كشف", "sample_size": "1"}, **EDITOR)
        self.assertEqual(response.json()["error"], "تعذّرت قراءة ملف csv — قد يكون تالفاً أو بصيغة غير مدعومة.")

    def test_expired_session_becomes_one_navigation(self):
        response = self.client.get(reverse("reports:report_create"), **EDITOR)
        self.assertEqual(response.status_code, 200)
        self.assertIn(reverse("accounts:login"), response["HX-Redirect"])
        self.assertFalse(response.content)
