"""رحلة J-G (P3-أ): سلوك القائمة الجانبية في المتصفح الحقيقي — طي المجموعات واستمراره، وشريط الجوال «4 + المزيد».

القائمة تحسين تدريجي فوق روابط حقيقية؛ الصلاحيات تُفرض على الخادم وتحرسها اختبارات القائمة والعروض.
"""
from django.conf import settings
from django.test import override_settings

from apps.accounts.management.commands.seed_roles import Command as SeedRoles
from tests.base import enable_mfa, make_user
from tests.ui.browser.harness import BrowserTestCase
from tests.ui.browser.sessions import session_cookie

FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])


@FAST_HASHER
class NavShellTests(BrowserTestCase):
    def setUp(self):
        SeedRoles().handle()
        self.user = make_user("navshell1", "auditor")
        self.user.policy_notice_version = settings.POLICY_NOTICE_VERSION
        self.user.save()
        enable_mfa(self.user)
        self.cookie = session_cookie(self.user, self.live_server_url)

    def open(self, width, path="/tasks/"):
        ctx = self.new_context(width=width, height=800 if width > 700 else 760, locale="ar", dark=False, cookies=[self.cookie])
        page = ctx.new_page()
        page.goto(f"{self.live_server_url}{path}", wait_until="networkidle")
        return page

    # --- سطح المكتب: مجموعات قابلة للطي ---
    def test_collapsing_a_group_hides_its_items_and_survives_reload(self):
        page = self.open(1400)
        toggle = page.locator("[data-nav-group=followup] .uas-nav__section")
        self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
        self.assertTrue(page.locator("[data-nav-group=followup] .uas-nav__link").first.is_visible())
        toggle.click()
        self.assertEqual(toggle.get_attribute("aria-expanded"), "false")
        self.assertFalse(page.locator("[data-nav-group=followup] .uas-nav__link").first.is_visible())
        page.reload(wait_until="networkidle")
        self.assertEqual(page.locator("[data-nav-group=followup] .uas-nav__section").get_attribute("aria-expanded"), "false")

    def test_group_holding_the_current_page_is_never_left_collapsed(self):
        page = self.open(1400, "/tasks/")
        page.evaluate("localStorage.setItem('uas-nav-groups', JSON.stringify(['operations']))")
        page.reload(wait_until="networkidle")
        self.assertEqual(page.locator("[data-nav-group=operations] .uas-nav__section").get_attribute("aria-expanded"), "true")
        self.assertTrue(page.locator("[data-nav-group=operations] [aria-current=page]").is_visible())

    def test_collapsed_group_shows_its_item_count(self):
        page = self.open(1400)
        page.locator("[data-nav-group=followup] .uas-nav__section").click()
        content = page.evaluate("getComputedStyle(document.querySelector('[data-nav-group=followup] .uas-nav__section'), '::after').content")
        self.assertRegex(content, r"\d")

    def test_more_button_and_sheet_are_hidden_on_desktop(self):
        page = self.open(1400)
        self.assertFalse(page.locator("#nav-more").is_visible())
        self.assertFalse(page.locator("#uas-more").is_visible())

    # --- الجوال: أربعة عناصر + المزيد ---
    def test_phone_bar_has_four_items_plus_more_without_scrolling(self):
        page = self.open(390)
        visible = page.locator(".uas-nav .uas-nav__link:visible")
        self.assertEqual(visible.count(), 5)  # 4 أساسية + المزيد
        self.assertEqual(page.locator("#nav-more").is_visible(), True)
        overflow = page.evaluate("(() => { const n = document.querySelector('.uas-nav'); return n.scrollWidth - n.clientWidth; })()")
        self.assertLessEqual(overflow, 1, "الشريط يتمرّر أفقياً")
        for i in range(visible.count()):
            box = visible.nth(i).bounding_box()
            self.assertGreaterEqual(box["height"], 44, f"هدف لمس أقل من 44px في العنصر {i}")
            self.assertGreaterEqual(box["width"], 44, f"هدف لمس أضيق من 44px في العنصر {i}")
            label = visible.nth(i).locator(".uas-nav__label").bounding_box()
            self.assertGreater(label["width"], 10, f"تسمية العنصر {i} مخفية؛ الشريط يجب أن يعرض نصاً مع الأيقونة")

    def test_more_sheet_lists_overflow_items_profile_and_logout_and_closes_on_escape(self):
        page = self.open(390)
        page.click("#nav-more")
        sheet = page.locator("#uas-more")
        self.assertTrue(sheet.is_visible())
        texts = sheet.inner_text()
        self.assertIn("الملف الشخصي", texts)
        self.assertIn("خروج", texts)
        self.assertIn("عالم التدقيق", texts)  # عنصر فائض لدور المدقق
        for i in range(sheet.locator(".uas-sheet__link").count()):
            self.assertGreaterEqual(sheet.locator(".uas-sheet__link").nth(i).bounding_box()["height"], 44)
        page.keyboard.press("Escape")
        self.assertFalse(sheet.is_visible())

    def test_more_sheet_closes_on_backdrop_and_close_button(self):
        page = self.open(390)
        page.click("#nav-more")
        page.click("#uas-more [data-sheet-close]")
        self.assertFalse(page.locator("#uas-more").is_visible())
        page.click("#nav-more")
        page.mouse.click(195, 40)  # خارج الورقة السفلية
        self.assertFalse(page.locator("#uas-more").is_visible())

    def test_phone_footer_links_are_not_in_the_bar(self):
        page = self.open(390)
        bar = page.locator(".uas-nav").inner_text()
        self.assertNotIn("الملف الشخصي", bar)
        self.assertNotIn("خروج", bar)

    def test_more_button_is_marked_active_when_current_page_is_in_overflow(self):
        page = self.open(390, "/universe/")
        self.assertEqual(page.locator("#nav-more").get_attribute("data-active"), "true")

    # --- ملاحظات Codex على PR #121 ---
    def test_collapsed_group_items_stay_available_in_the_mini_rail(self):
        page = self.open(1400)
        page.locator("[data-nav-group=followup] .uas-nav__section").click()
        page.click("#nav-toggle")  # الشريط المصغّر يخفي رؤوس الأقسام فلا سبيل لإعادة فتح مجموعة مطوية
        self.assertTrue(page.locator("[data-nav-group=followup] .uas-nav__link").first.is_visible(),
                        "أيقونات المجموعة المطوية اختفت في الشريط المصغّر ولا زر لاستعادتها")

    def test_phone_bar_keeps_every_link_reachable_when_app_js_fails_to_load(self):
        ctx = self.new_context(width=390, height=760, locale="ar", dark=False, cookies=[self.cookie])
        page = ctx.new_page()
        page.route("**/js/app.js*", lambda route: route.abort())
        page.goto(f"{self.live_server_url}/tasks/", wait_until="networkidle")
        bar = page.locator(".uas-nav")
        for needle in ("universe", "profile", "planning"):
            link = bar.locator(f"a[href*='{needle}']")
            if link.count():
                self.assertTrue(link.first.is_visible(), f"رابط {needle} مخفي دون JavaScript")
        self.assertTrue(bar.locator("form button:visible").count() >= 1, "زر الخروج غير متاح دون JavaScript")
        self.assertFalse(page.locator("#nav-more").is_visible(), "زر المزيد ظاهر ولا يعمل دون JavaScript")
