"""القائمة الجانبية لكل دور (P3-أ، tasks/plan-ui-shell-interaction.md): تُبنى من سجل واحد وتُصفّى على الخادم."""
import re

from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from apps.accounts.models import User
from tests.ui import lint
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
        ("/correspondence/", "mail", "سجل البريد"),
        ("/findings/followup/", "file-search", "متابعة الملاحظات"),
        ("/periodic-review/", "calendar-sync", "الأعمال الرقابية الدورية"),
        ("/periodic-review/advances/", "banknote", "السلف والمعاملات المالية"),
        ("/audit-log/", "shield-check", "سجل التدقيق"),
        ("/retention/register/", "archive", "سجل الاحتفاظ"),
        ("/retention/requests/", "trash-2", "طلبات الإتلاف"),
        ("/retention/records/", "file-x", "سجل الإتلاف"),
            ],
    "sup1": [
        ("/", "layout-dashboard", "لوحة المؤشرات"),
        ("/universe/", "building-2", "عالم التدقيق"),
        ("/planning/", "calendar-days", "الخطة السنوية"),
        ("/engagements/", "clipboard-check", "مهام التدقيق"),
        ("/tasks/", "list-checks", "مهامي"),
        ("/correspondence/", "mail", "سجل البريد"),
        ("/findings/followup/", "file-search", "متابعة الملاحظات"),
        ("/periodic-review/", "calendar-sync", "الأعمال الرقابية الدورية"),
        ("/periodic-review/advances/", "banknote", "السلف والمعاملات المالية"),
        ("/audit-log/", "shield-check", "سجل التدقيق"),
        ("/retention/register/", "archive", "سجل الاحتفاظ"),
        ("/retention/requests/", "trash-2", "طلبات الإتلاف"),
        ("/retention/records/", "file-x", "سجل الإتلاف"),
            ],
    "aud1": [
        ("/", "layout-dashboard", "لوحة المؤشرات"),
        ("/universe/", "building-2", "عالم التدقيق"),
        ("/engagements/", "clipboard-check", "مهام التدقيق"),
        ("/tasks/", "list-checks", "مهامي"),
        ("/correspondence/", "mail", "سجل البريد"),
        ("/findings/followup/", "file-search", "متابعة الملاحظات"),
        ("/periodic-review/", "calendar-sync", "الأعمال الرقابية الدورية"),
        ("/periodic-review/advances/", "banknote", "السلف والمعاملات المالية"),
        ("/retention/register/", "archive", "سجل الاحتفاظ"),
        ("/retention/requests/", "trash-2", "طلبات الإتلاف"),
        ("/retention/records/", "file-x", "سجل الإتلاف"),
            ],
    "view1": [
        ("/", "layout-dashboard", "لوحة المؤشرات"),
        ("/universe/", "building-2", "عالم التدقيق"),
        ("/planning/", "calendar-days", "الخطة السنوية"),
        ("/engagements/", "clipboard-check", "مهام التدقيق"),
        ("/findings/followup/", "file-search", "متابعة الملاحظات"),
        ("/periodic-review/", "calendar-sync", "الأعمال الرقابية الدورية"),
            ],
    "sys1": [
        ("/", "layout-dashboard", "لوحة المؤشرات"),
        ("/audit-log/", "shield-check", "سجل التدقيق"),
        ("/ops/health/", "heart-pulse", "الصحة التشغيلية"),
        ("/admin/users/", "users-round", "الإدارة"),
        ("/settings/", "sliders-horizontal", "الإعدادات"),
            ],
    "client1": [
        ("/", "layout-dashboard", "لوحة المؤشرات"),
        ("/responses/my/", "inbox", "ملاحظات جهتي"),
            ],
}

def sidebar_items(html):
    nav = re.search(r'(?s)<nav class="uas-nav".*?</nav>', html).group(0)
    found = re.findall(r'<a class="uas-nav__link"[^>]*? href="([^"]+)"[^>]*>.*?href="#i-([a-z0-9-]+)".*?<span class="uas-nav__label">([^<(]+)', nav, re.S)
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
                items = [i for i in sidebar_items(self._html_for(username)) if i[0] != "/profile/"]
                self.assertEqual(items, GOLDEN[username])

    def test_notifications_are_reached_from_the_topbar_bell_only(self):
        html = self._html_for("aud1")
        nav = re.search(r'(?s)<nav class="uas-nav".*?</nav>', html).group(0)
        self.assertNotIn('href="/notifications/"', nav)
        self.assertIn('href="/notifications/"', html)  # الجرس العلوي

    def test_empty_followup_section_is_hidden_for_sysadmin(self):
        html = self._html_for("sys1")
        nav = re.search(r'(?s)<nav class="uas-nav".*?</nav>', html).group(0)
        self.assertNotIn("المتابعة", nav)

    def test_retention_items_are_current_individually(self):
        client = Client()
        user = make_user("ret_head", "head")
        enable_mfa(user)
        client.post(reverse("accounts:login"), {"username": "ret_head", "password": TEST_PASSWORD})
        client.post(reverse("accounts:login_totp"), {"code": totp_now(User.objects.get(pk=user.pk))})
        nav = re.search(r'(?s)<nav class="uas-nav".*?</nav>', client.get("/retention/requests/").content.decode()).group(0)
        current = re.findall(r'href="([^"]+)" aria-current="page"', nav)
        self.assertEqual(current, ["/retention/requests/"])

    def test_admin_item_is_current_on_admin_pages(self):
        client = Client()
        user = make_user("sys_cur", "sysadmin")
        enable_mfa(user)
        client.post(reverse("accounts:login"), {"username": "sys_cur", "password": TEST_PASSWORD})
        client.post(reverse("accounts:login_totp"), {"code": totp_now(User.objects.get(pk=user.pk))})
        nav = re.search(r'(?s)<nav class="uas-nav".*?</nav>', client.get("/admin/users/").content.decode()).group(0)
        self.assertEqual(re.findall(r'href="([^"]+)" aria-current="page"', nav), ["/admin/users/"])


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
        self.assertEqual(self._keys(user), ["dashboard"])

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

    def test_every_icon_exists_in_the_sprite_and_is_unique(self):
        from pathlib import Path

        from apps.core.navigation import NAV_ITEMS

        sprite = (Path(__file__).resolve().parents[2] / "templates/components/_icons.html").read_text(encoding="utf-8")
        for item in NAV_ITEMS:
            self.assertIn(f'id="i-{item.icon}"', sprite, item.key)
        icons = [i.icon for i in NAV_ITEMS]
        self.assertEqual(len(icons), len(set(icons)), "أيقونة مكررة بين عنصرين في القائمة")

    def test_breadcrumb_label_covers_nav_apps_and_notifications(self):
        from apps.core.navigation import label_for_app

        self.assertEqual(str(label_for_app("ops")), "الصحة التشغيلية")
        self.assertEqual(str(label_for_app("notifications")), "التنبيهات")
        self.assertEqual(label_for_app("no_such_app"), "")


class MobilePriorityTests(BaseUserTestCase):
    """شريط الجوال: أربعة عناصر بحسب أولوية السجل والباقي في «المزيد» (Q5 من الخطة)."""

    @classmethod
    def setUpTestData(cls):
        SeedRoles().handle()

    def _state(self, username, role):
        from apps.core.navigation import mobile_split, nav_for

        user = User.objects.select_related("role").get(pk=make_user(username, role).pk)
        return mobile_split(nav_for(user))

    def test_at_most_four_primary_items_dashboard_always_first(self):
        for role in ("head", "supervisor", "auditor", "viewer", "sysadmin", "auditee"):
            with self.subTest(role=role):
                primary, more = self._state(f"m_{role}", role)
                self.assertLessEqual(len(primary), 4)
                self.assertEqual(primary[0].key, "dashboard")

    def test_auditor_primary_items_are_the_daily_work_pages(self):
        primary, more = self._state("m_aud", "auditor")
        self.assertEqual([i.key for i in primary], ["dashboard", "tasks", "engagements", "findings"])
        self.assertIn("universe", [i.key for i in more])

    def test_auditee_sees_only_their_findings_after_dashboard(self):
        primary, more = self._state("m_cli", "auditee")
        self.assertEqual([i.key for i in primary], ["dashboard", "responses"])
        self.assertEqual(more, [])

    def test_sysadmin_primary_items_are_admin_pages(self):
        primary, more = self._state("m_sys", "sysadmin")
        self.assertEqual([i.key for i in primary], ["dashboard", "auditlog", "ops", "admin_users"])
        self.assertEqual([i.key for i in more], ["settings"])

    def test_every_permitted_item_is_in_exactly_one_bucket(self):
        from apps.core.navigation import mobile_split, nav_for

        user = User.objects.select_related("role").get(pk=make_user("m_all", "head").pk)
        groups = nav_for(user)
        flat = [i.key for g in groups for i in g["items"]]
        primary, more = mobile_split(groups)
        self.assertEqual(sorted(i.key for i in primary + more), sorted(flat))


class NavHardcodedLinkRuleTests(SimpleTestCase):
    def test_hand_written_sidebar_link_is_reported(self):
        html = """<nav>\n<a class="uas-nav__link" href="{% url 'universe:entity_list' %}">x</a></nav>"""
        self.assertEqual(lint.nav_hardcoded_link(html), [2])

    def test_registry_driven_link_and_footer_link_are_clean(self):
        self.assertEqual(lint.nav_hardcoded_link('<a class="uas-nav__link" data-bucket="x" href="{{ item.url }}">x</a>'), [])
        self.assertEqual(lint.nav_hardcoded_link("""<a class="uas-nav__link uas-nav__foot" href="{% url 'accounts:profile' %}">x</a>"""), [])

    def test_the_real_templates_have_no_hand_written_sidebar_links(self):
        from pathlib import Path

        for path in (Path(__file__).resolve().parents[2] / "templates").rglob("*.html"):
            self.assertEqual(lint.nav_hardcoded_link(path.read_text(encoding="utf-8")), [], str(path))


class DownloadLinkRuleTests(SimpleTestCase):
    NAMES = ["planning:plan_export"]

    def test_unprotected_download_link_is_reported(self):
        html = """<p>\n<a class="btn" href="{% url 'planning:plan_export' %}">x</a></p>"""
        self.assertEqual(lint.download_link_boosted(html, self.NAMES), [2])

    def test_link_excluded_from_boost_is_clean(self):
        html = """<a class="btn" hx-boost="false" href="{% url 'planning:plan_export' %}">x</a>"""
        self.assertEqual(lint.download_link_boosted(html, self.NAMES), [])

    def test_other_links_are_not_this_rules_business(self):
        self.assertEqual(lint.download_link_boosted("""<a href="{% url 'planning:plan_list' %}">x</a>""", self.NAMES), [])


@FAST
class PaletteMatchesNavigationTests(BaseUserTestCase):
    """لوحة الأوامر (P3-ج) تُبنى على الخادم من سجل التنقل نفسه: عناصرها = عناصر القائمة لكل دور (+ الملف الشخصي)، لا فلترة صلاحيات على العميل."""

    @classmethod
    def setUpTestData(cls):
        SeedRoles().handle()

    def html_for(self, username):
        user = User.objects.filter(username=username).first() or make_user(username, ROLE_USERS[username])
        client = Client()
        client.post(reverse("accounts:login"), {"username": username, "password": TEST_PASSWORD})
        if not user.mfa_enabled:
            enable_mfa(user)
        client.post(reverse("accounts:login_totp"), {"code": totp_now(User.objects.get(pk=user.pk))})
        return client.get("/").content.decode()

    @staticmethod
    def palette(html):
        block = re.search(r'(?s)<dialog id="uas-palette".*?</dialog>', html)
        return block.group(0) if block else ""

    def test_palette_items_equal_nav_items_for_every_role(self):
        for username in ROLE_USERS:
            with self.subTest(role=username):
                html = self.html_for(username)
                palette = self.palette(html)
                self.assertTrue(palette, "لا لوحة أوامر في الصفحة")
                in_palette = re.findall(r'<a [^>]*class="uas-palette__item"[^>]*href="([^"]+)"', palette)
                expected = [href for href, _icon, _label in GOLDEN[username]] + ["/profile/"]
                self.assertEqual(sorted(in_palette), sorted(expected))

    def test_auditee_palette_never_lists_other_modules(self):
        palette = self.palette(self.html_for("client1"))
        for forbidden in ("/universe/", "/planning/", "/engagements/", "/audit-log/", "/admin/users/", "/settings/"):
            self.assertNotIn(forbidden, palette)

    def test_search_entry_only_for_users_who_can_search(self):
        self.assertIn('data-search-url="/search/"', self.palette(self.html_for("head1")))
        self.assertNotIn("data-search-url", self.palette(self.html_for("client1")))

    def test_palette_has_the_combobox_listbox_structure(self):
        palette = self.palette(self.html_for("aud1"))
        self.assertIn('role="combobox"', palette)
        self.assertIn('role="listbox"', palette)
        self.assertIn('role="option"', palette)
        self.assertIn('aria-controls="uas-palette-list"', palette)

    def test_shortcuts_help_dialog_lists_the_shortcuts(self):
        html = self.html_for("aud1")
        block = re.search(r'(?s)<dialog id="uas-shortcuts".*?</dialog>', html)
        self.assertTrue(block)
        for key in ("K", "/", "?", "Esc"):
            self.assertIn(f"<kbd", block.group(0))
            self.assertIn(key, block.group(0))
