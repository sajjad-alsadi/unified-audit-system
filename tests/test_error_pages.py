"""اختبارات صفحات الأخطاء المخصصة 403/404/500 ونِسَب autocomplete في نماذج الحسابات."""
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django.test import TestCase
from django.test import override_settings

from apps.core.views import permission_denied
from apps.core.views import server_error

from tests.base import make_user


@override_settings(DEBUG=False)
class ErrorPagesTest(TestCase):
    def test_404_uses_custom_page(self):
        response = self.client.get("/no-such-page-xyz/")
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "الصفحة غير موجودة", status_code=404)
        self.assertContains(response, "العودة إلى لوحة المؤشرات", status_code=404)

    def test_403_handler_renders_custom_page(self):
        request = RequestFactory().get("/private/")
        request.user = AnonymousUser()
        response = permission_denied(request)
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "غير مصرَّح بالوصول", status_code=403)

    def test_403_page_reachable_for_logged_in_user_without_permission(self):
        auditor = make_user("auditor403", role_code="auditor")
        self.client.force_login(auditor)
        request = RequestFactory().get("/private/")
        request.user = auditor
        response = permission_denied(request)
        self.assertEqual(response.status_code, 403)

    def test_500_handler_renders_standalone_page(self):
        request = RequestFactory().get("/")
        response = server_error(request)
        self.assertEqual(response.status_code, 500)
        self.assertIn("خطأ في الخادم", response.content.decode())
        self.assertIn("uas-error", response.content.decode())


class FormsAutocompleteTest(TestCase):
    def test_login_form_autocomplete(self):
        from apps.accounts.forms import LoginForm

        self.assertIn('autocomplete="username"', str(LoginForm()["username"]))
        self.assertIn('autocomplete="current-password"', str(LoginForm()["password"]))

    def test_new_password_forms_use_new_password(self):
        from apps.accounts.forms import PasswordChangeForm
        from apps.accounts.forms import SetNewPasswordForm

        self.assertIn('autocomplete="new-password"', str(SetNewPasswordForm()["new_password1"]))
        self.assertIn('autocomplete="current-password"', str(PasswordChangeForm()["old_password"]))

    def test_recovery_code_is_one_time_code(self):
        from apps.accounts.forms import RecoveryCodeForm

        self.assertIn('autocomplete="one-time-code"', str(RecoveryCodeForm()["code"]))

    def test_admin_created_user_fields_do_not_autocomplete(self):
        from apps.accounts.forms import UserCreateForm

        form = UserCreateForm()
        self.assertIn('autocomplete="off"', str(form["username"]))
        # ع-12: لا يضع المدير كلمة مرور للحساب الجديد؛ يُرسل رابط تعيين لمرة واحدة إلى البريد المعتمد.
        self.assertNotIn("temporary_password", form.fields)

    def test_login_page_renders_autocomplete_attributes(self):
        response = self.client.get("/login/")
        self.assertContains(response, 'autocomplete="username"')
        self.assertContains(response, 'autocomplete="current-password"')
