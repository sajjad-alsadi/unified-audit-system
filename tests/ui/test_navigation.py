"""القائمة الجانبية لكل دور (P3-أ، tasks/plan-ui-shell-interaction.md): تُبنى من سجل واحد وتُصفّى على الخادم."""
import re

from django.test import Client, override_settings
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from tests.base import TEST_PASSWORD, BaseUserTestCase, enable_mfa, make_user, totp_now

FAST = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])

ROLE_USERS = {
    "head1": "head",
    "sup1": "supervisor",
    "aud1": "auditor",
    "view1": "viewer",
    "sys1": "sysadmin",
    "client1": "auditee",
}

# بيانات ذهبية للقائمة الجانبية الحالية لكل دور (التقطت قبل P3-أ)؛ (href, icon, label) بالترتيب.
GOLDEN = {
    "head1": [
        ("/", "layout-dashboard", "لوحة المؤشرات"),
        ("/universe/", "building-2", "عالم التدقيق"),
        ("/planning/", "calendar-days", "الخطة السنوية"),
        ("/engagements/", "clipboard-check", "مهام التدقيق"),
        ("/tasks/", "list-checks", "مهامي"),
        ("/findings/followup/", "file-search", "متابعة الملاحظات"),
        ("/notifications/", "bell", "التنبيهات"),
        ("/periodic-review/", "calendar-sync", "الأعمال الرقابية الدورية"),
        ("/audit-log/", "shield-check", "سجل التدقيق"),
        ("/retention/register/", "archive", "سجل الاحتفاظ"),
        ("/retention/requests/", "archive", "طلبات الإتلاف"),
        ("/retention/records/", "archive", "سجل الإتلاف"),
        ("/profile/", "user-round", "الملف الشخصي"),
    ],
    "sup1": [
        ("/", "layout-dashboard", "لوحة المؤشرات"),
        ("/universe/", "building-2", "عالم التدقيق"),
        ("/planning/", "calendar-days", "الخطة السنوية"),
        ("/engagements/", "clipboard-check", "مهام التدقيق"),
        ("/tasks/", "list-checks", "مهامي"),
        ("/findings/followup/", "file-search", "متابعة الملاحظات"),
        ("/notifications/", "bell", "التنبيهات"),
        ("/periodic-review/", "calendar-sync", "الأعمال الرقابية الدورية"),
        ("/audit-log/", "shield-check", "سجل التدقيق"),
        ("/retention/register/", "archive", "سجل الاحتفاظ"),
        ("/retention/requests/", "archive", "طلبات الإتلاف"),
        ("/retention/records/", "archive", "سجل الإتلاف"),
        ("/profile/", "user-round", "الملف الشخصي"),
    ],
    "aud1": [
        ("/", "layout-dashboard", "لوحة المؤشرات"),
        ("/universe/", "building-2", "عالم التدقيق"),
        ("/engagements/", "clipboard-check", "مهام التدقيق"),
        ("/tasks/", "list-checks", "مهامي"),
        ("/findings/followup/", "file-search", "متابعة الملاحظات"),
        ("/notifications/", "bell", "التنبيهات"),
        ("/periodic-review/", "calendar-sync", "الأعمال الرقابية الدورية"),
        ("/retention/register/", "archive", "سجل الاحتفاظ"),
        ("/retention/requests/", "archive", "طلبات الإتلاف"),
        ("/retention/records/", "archive", "سجل الإتلاف"),
        ("/profile/", "user-round", "الملف الشخصي"),
    ],
    "view1": [
        ("/", "layout-dashboard", "لوحة المؤشرات"),
        ("/universe/", "building-2", "عالم التدقيق"),
        ("/planning/", "calendar-days", "الخطة السنوية"),
        ("/engagements/", "clipboard-check", "مهام التدقيق"),
        ("/findings/followup/", "file-search", "متابعة الملاحظات"),
        ("/notifications/", "bell", "التنبيهات"),
        ("/periodic-review/", "calendar-sync", "الأعمال الرقابية الدورية"),
        ("/profile/", "user-round", "الملف الشخصي"),
    ],
    "sys1": [
        ("/", "layout-dashboard", "لوحة المؤشرات"),
        ("/notifications/", "bell", "التنبيهات"),
        ("/audit-log/", "shield-check", "سجل التدقيق"),
        ("/ops/health/", "heart-pulse", "الصحة التشغيلية"),
        ("/admin/users/", "users-round", "الإدارة"),
        ("/settings/", "sliders-horizontal", "الإعدادات"),
        ("/profile/", "user-round", "الملف الشخصي"),
    ],
    "client1": [
        ("/", "layout-dashboard", "لوحة المؤشرات"),
        ("/responses/my/", "inbox", "ملاحظات جهتي"),
        ("/notifications/", "bell", "التنبيهات"),
        ("/profile/", "user-round", "الملف الشخصي"),
    ],
}

def sidebar_items(html):
    nav = re.search(r'(?s)<nav class="uas-nav".*?</nav>', html).group(0)
    found = re.findall(r'<a class="uas-nav__link" href="([^"]+)"[^>]*>.*?href="#i-([a-z0-9-]+)".*?<span class="uas-nav__label">([^<(]+)', nav, re.S)
    return [(href, icon, label.strip()) for href, icon, label in found]


@FAST
class SidebarPerRoleTests(BaseUserTestCase):
    @classmethod
    def setUpTestData(cls):
        SeedRoles().handle()

    def _html_for(self, username):
        user = User.objects.filter(username=username).first() or make_user(username, ROLE_USERS[username])
        client = Client()
        client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
        if not user.mfa_enabled:
            enable_mfa(user)
        client.post(reverse("accounts:login_totp"), {"code": totp_now(User.objects.get(pk=user.pk))})
        response = client.get("/")
        self.assertEqual(response.status_code, 200, username)
        return response.content.decode()

    def test_sidebar_matches_golden_for_every_role(self):
        for username in ROLE_USERS:
            with self.subTest(role=username):
                self.assertEqual(sidebar_items(self._html_for(username)), GOLDEN[username])


class NavRegistryTests(BaseUserTestCase):
    @classmethod
    def setUpTestData(cls):
        SeedRoles().handle()

    def _keys(self, user):
        from apps.core.navigation import nav_for

        return [i.key for g in nav_for(user) for i in g["items"]]

    def test_every_item_url_name_resolves(self):
        from apps.core.navigation import NAV_ITEMS

        for item in NAV_ITEMS:
            self.assertTrue(reverse(item.url_name), item.key)

    def test_item_keys_are_unique(self):
        from apps.core.navigation import NAV_ITEMS

        keys = [i.key for i in NAV_ITEMS]
        self.assertEqual(len(keys), len(set(keys)))

    def test_anonymous_gets_nothing(self):
        from django.contrib.auth.models import AnonymousUser

        from apps.core.navigation import nav_for

        self.assertEqual(nav_for(AnonymousUser()), [])

    def test_user_without_role_sees_only_ungated_items(self):
        user = make_user("norole", "auditor")
        user.role = None
        self.assertEqual(self._keys(user), ["dashboard", "notifications"])

    def test_superuser_sees_every_permission_gated_item(self):
        user = make_user("root", "auditor")
        user.is_superuser = True
        keys = self._keys(user)
        self.assertIn("settings", keys)
        self.assertIn("retention_register", keys)
        self.assertNotIn("responses", keys)  # مقيَّد بدور الجهة لا بالصلاحية

    def test_permissions_are_loaded_in_one_query(self):
        user = make_user("onequery", "head")
        user = User.objects.select_related("role").get(pk=user.pk)
        with self.assertNumQueries(1):
            self._keys(user)

    def test_sections_hide_when_empty(self):
        from apps.core.navigation import nav_for

        for username, role, expected in (("auditee_x", "auditee", ["operations", "followup"]),):
            user = User.objects.select_related("role").get(pk=make_user(username, role).pk)
            self.assertEqual([g["key"] for g in nav_for(user)], expected)
