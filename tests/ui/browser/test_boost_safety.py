"""ضوابط HTMX الأمنية (P3-ب، tasks/plan-ui-shell-interaction.md §3.2-2 وجولة J-K).

HTMX يحفظ لقطات الصفحات في localStorage عند كل `hx-push-url` (المرشحات تستعمله اليوم)؛ وهذا مرفوض لنظام «محدود التداول»:
لا لقطات صفحات في التخزين المحلي، ولا eval، ولا طلبات إلى أصل آخر.
"""
from django.conf import settings
from django.test import override_settings

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from tests.base import enable_mfa, make_user
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie

FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])


@FAST_HASHER
class HtmxHardeningTests(BrowserTestCase):
    def setUp(self):
        SeedRoles().handle()
        self.user = make_user("boostsafe1", "auditor")
        self.user.policy_notice_version = settings.POLICY_NOTICE_VERSION
        self.user.save()
        enable_mfa(self.user)
        self.cookie = session_cookie(self.user, self.live_server_url)

    def open(self, path="/tasks/"):
        page = self.new_context(width=1280, height=800, locale="ar", dark=False, cookies=[self.cookie]).new_page()
        page.goto(f"{self.live_server_url}{path}", wait_until="networkidle")
        return page

    def test_htmx_config_is_hardened(self):
        cfg = self.open().evaluate("({h: htmx.config.historyCacheSize, r: htmx.config.refreshOnHistoryMiss, e: htmx.config.allowEval, s: htmx.config.selfRequestsOnly})")
        self.assertEqual(cfg, {"h": 0, "r": True, "e": False, "s": True})

    def test_filter_navigation_leaves_no_page_snapshots_in_local_storage(self):
        page = self.open("/tasks/")
        page.select_option("select[name=status]", index=1)  # يطلق طلب التصفية مع hx-push-url
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(300)
        keys = page.evaluate("Object.keys(localStorage)")
        self.assertNotIn("htmx-history-cache", keys, f"لقطات صفحات في التخزين المحلي: {keys}")
        self.assertFalse([k for k in keys if k.startswith("htmx")], keys)

    def test_stale_snapshots_from_before_the_fix_are_purged_on_load(self):
        ctx = self.new_context(width=1280, height=800, locale="ar", dark=False, cookies=[self.cookie])
        ctx.add_init_script("try{localStorage.setItem('htmx-history-cache','[{\"url\":\"/old\",\"content\":\"<p>سري</p>\"}]')}catch(e){}")
        page = ctx.new_page()
        page.goto(f"{self.live_server_url}/tasks/", wait_until="networkidle")
        self.assertIsNone(page.evaluate("localStorage.getItem('htmx-history-cache')"), "لقطات صفحات قديمة بقيت في متصفح المستخدم")
