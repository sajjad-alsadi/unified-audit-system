"""اختبارات صفحتي «الأدوار والصلاحيات» و«طلبات الصلاحية» — إصلاح 2026-12-05."""
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import AccessRequest
from apps.accounts.models import Permission
from apps.accounts.models import Role
from apps.accounts.models import RolePermission
from apps.accounts.models import User

from tests.base import TEST_PASSWORD
from tests.base import BaseUserTestCase
from tests.base import enable_mfa
from tests.base import make_user
from tests.base import totp_now


def _login(client, username):
    client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
    user = User.objects.get(username=username)
    if not user.mfa_enabled:
        enable_mfa(user)
    client.post(reverse("accounts:login_totp"), {"code": totp_now(user)})


class AdminTemplatesTests(BaseUserTestCase):
    def setUp(self):
        super().setUp()
        SeedRoles().handle()
        self.head = make_user("head_user", "head")
        self.admin = make_user("admin_user", "sysadmin")
        _login(self.client, self.admin.username)

    def test_admin_editors_respect_permissions_and_validate_in_place(self):
        for name in ("admin_user_create", "admin_access_requests"):
            path = reverse("accounts:" + name)
            response = self.client.post(path, {"username": "x"}, HTTP_X_UAS_EDITOR="1")
            self.assertContains(response, "data-editor-content")
            self.assertNotContains(response, "<html")
            self.assertTrue(response.context["form"].errors)
        self.client.logout()
        _login(self.client, self.head.username)
        self.assertEqual(self.client.get(reverse("accounts:admin_user_create"), HTTP_X_UAS_EDITOR="1").status_code, 403)

    def test_access_requests_page_renders(self):
        response = self.client.get(reverse("accounts:admin_access_requests"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "طلبات الصلاحية")
        self.assertContains(response, 'name="request_type"')
        self.assertContains(response, 'name="target_username"')
        self.assertContains(response, 'name="reference"')

    def test_pending_request_shows_decide_actions_for_others(self):
        requester = self.head
        row = AccessRequest.objects.create(
            request_type=AccessRequest.TYPE_CREATE_ACCOUNT,
            target_username="new_person",
            reference="REF-1",
            requested_by=requester,
        )
        response = self.client.get(reverse("accounts:admin_access_requests"))
        decide_url = reverse("accounts:admin_access_request_decide", args=[row.id])
        execute_url = reverse("accounts:admin_access_request_execute", args=[row.id])
        self.assertContains(response, decide_url)
        self.assertContains(response, "بانتظار الموافقة")
        self.assertNotContains(response, execute_url)

    def test_own_pending_request_hides_decide_actions(self):
        row = AccessRequest.objects.create(
            request_type=AccessRequest.TYPE_CREATE_ACCOUNT,
            target_username="self_person",
            requested_by=self.admin,
        )
        response = self.client.get(reverse("accounts:admin_access_requests"))
        self.assertNotContains(response, reverse("accounts:admin_access_request_decide", args=[row.id]))

    def test_approved_request_shows_execute_action(self):
        requester = make_user("requester_user", "sysadmin")
        approver = make_user("approver_user", "sysadmin")
        row = AccessRequest.objects.create(
            request_type=AccessRequest.TYPE_CREATE_ACCOUNT,
            target_username="approved_person",
            requested_by=requester,
            status=AccessRequest.STATUS_APPROVED,
            approved_by=approver,
        )
        response = self.client.get(reverse("accounts:admin_access_requests"))
        self.assertContains(response, reverse("accounts:admin_access_request_execute", args=[row.id]))
        self.assertNotContains(response, reverse("accounts:admin_access_request_decide", args=[row.id]))

    def test_approved_request_hides_execute_from_approver(self):
        requester = self.head
        row = AccessRequest.objects.create(
            request_type=AccessRequest.TYPE_CREATE_ACCOUNT,
            target_username="approver_person",
            requested_by=requester,
            status=AccessRequest.STATUS_APPROVED,
            approved_by=self.admin,
        )
        response = self.client.get(reverse("accounts:admin_access_requests"))
        self.assertNotContains(response, reverse("accounts:admin_access_request_execute", args=[row.id]))
        self.assertContains(response, "بانتظار التنفيذ من جهة أخرى.")

    def test_mfa_reset_action_has_confirmation(self):
        make_user("mfa_target_user", "auditor")
        response = self.client.get(reverse("accounts:admin_users"))
        self.assertContains(response, 'data-confirm')
        self.assertContains(response, "إعادة ضبط MFA لهذا المستخدم")

    def test_user_status_badges_show_text_not_empty(self):
        # انحدار: translate-as خارج block جعل نص الشارة فارغاً فلا يرى المدير حالة الحساب
        inactive = make_user("inactive_target", "auditor")
        inactive.is_active = False
        inactive.save(update_fields=["is_active"])
        response = self.client.get(reverse("accounts:admin_users"))
        self.assertNotContains(response, '<span class="badge" data-variant="primary"></span>')
        self.assertNotContains(response, '<span class="badge" data-variant="secondary"></span>')
        self.assertContains(response, '>نشط</span>')
        self.assertContains(response, '>معطّل</span>')
        english = self.client.get("/en/admin/users/")
        self.assertContains(english, ">Active</span>")
        self.assertContains(english, ">Disabled</span>")

    def test_search_box_shown_only_to_roles_allowed_to_search(self):
        # انحدار: مربع البحث كان يظهر للجميع بينما /search/ يتطلب dashboard.view فيعيد 403 لمدير النظام وعميل التدقيق
        self.assertEqual(self.client.get(reverse("core:search"), {"q": "x"}).status_code, 403)
        self.assertNotContains(self.client.get(reverse("accounts:profile")), 'role="search"')
        make_user("search_auditee", "auditee")
        self.client.logout()
        _login(self.client, "search_auditee")
        self.assertNotContains(self.client.get(reverse("accounts:profile")), 'role="search"')
        make_user("search_head", "head")
        self.client.logout()
        _login(self.client, "search_head")
        self.assertContains(self.client.get(reverse("accounts:profile")), 'role="search"')
        self.assertEqual(self.client.get(reverse("core:search"), {"q": "x"}).status_code, 200)

    def test_english_add_button_reads_add_not_addition(self):
        response = self.client.get("/en/settings/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, ">Add</button>")
        self.assertNotContains(response, "Addition")

    def test_roles_page_renders_matrix_matching_grants(self):
        response = self.client.get(reverse("accounts:admin_roles"))
        self.assertEqual(response.status_code, 200)
        total_cells = Permission.objects.count() * Role.objects.count()
        granted = RolePermission.objects.count()
        content = response.content.decode()
        self.assertEqual(content.count("✓"), granted)
        self.assertEqual(content.count("—"), total_cells - granted)
        self.assertContains(response, "users.manage")
        self.assertContains(response, "مدير القسم ومعاونه")

    def test_admin_pages_render_in_english(self):
        roles = self.client.get("/en/admin/roles/")
        self.assertEqual(roles.status_code, 200)
        self.assertContains(roles, "Roles & Permissions")
        self.assertContains(roles, "Head of Department")
        self.assertContains(roles, "Manage users and roles")
        requests_page = self.client.get("/en/admin/access-requests/")
        self.assertEqual(requests_page.status_code, 200)
        self.assertContains(requests_page, "Permission Requests")
